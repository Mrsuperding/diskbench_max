# -*- coding: utf-8 -*-
"""
执行规划器模块

封装场景 ID 获取、设备拆分、执行行构造、场景展开、前置检查等逻辑。
从 orchestrator.py 拆出，TaskEngine 保留实例方法作为转发以保持向后兼容。
"""
import logging

from models.task import TaskModel
from models.task_scenario import TaskScenarioModel
from models.scenario import ScenarioModel
from services.analytics.scenario_expander import expand_scenario
from services.task_engine.ssh_factory import SSHFactory

logger = logging.getLogger(__name__)


class ExecutionPlanner:
    """执行规划器：负责子任务展开、前置检查"""

    def __init__(self, log_func=None, connect_func=None):
        """
        Args:
            log_func: 日志函数 log_func(task_id, message)
            connect_func: SSH 连接函数 connect_func(node_info, task_id=...) → SSHService
        """
        self._log_func = log_func
        self._connect_func = connect_func or SSHFactory.connect_with_retry

    def _log(self, task_id, message):
        if self._log_func:
            self._log_func(task_id, message)

    @staticmethod
    def _get_scenario_ids(task_id):
        """获取任务关联的场景 ID 列表（含 tasks.scenario_id fallback）"""
        task_scenario_list = TaskScenarioModel.get_by_task_id(task_id)
        scenario_ids = [ts['scenario_id'] for ts in task_scenario_list]
        if not scenario_ids:
            task = TaskModel.get_by_id(task_id)
            sid = task.get('scenario_id', 0) if task else 0
            if sid:
                scenario_ids = [sid]
        return scenario_ids

    @staticmethod
    def _split_devices(devices):
        """解析逗号分隔的设备列表"""
        return [d.strip() for d in (devices or '').split(',') if d.strip()]

    @staticmethod
    def _build_exec_row(task_id, sid, node_id, device, combo, scenario_obj, exec_order):
        """构造单条执行行 dict"""
        return {
            'task_id': task_id,
            'scenario_id': sid,
            'node_id': node_id,
            'device': device,
            'exec_order': exec_order,
            'runtime': scenario_obj.get('runtime', 60) or 60,
            'fio_bs': combo['bs'],
            'fio_rw': combo['rw'],
            'fio_iodepth': combo['iodepth'],
            'numjobs': scenario_obj.get('numjobs', 1) or 1,
            'rwmixread': scenario_obj.get('rwmixread', 70) or 70,
            'size': scenario_obj.get('size', ''),
            'offset': scenario_obj.get('offset', ''),
            'direct': scenario_obj.get('direct', 1),
            'time_based': scenario_obj.get('time_based', 1),
            'extra_opts': scenario_obj.get('extra_opts', ''),
            'start_delay': scenario_obj.get('ramp_time', 0) or 0,
        }

    def _expand_scenario_rows(self, task_id, reg_rows, scenario_ids, existing_keys=None,
                              exec_order_offset=0, cumulative=False, include_node_ids=None):
        """按 注册行 × 场景 × 设备 × IO组合 展开执行行，返回 bulk_rows 列表

        Args:
            existing_keys: 已有的 (node_id, scenario_id) 集合，跳过已存在组合
            exec_order_offset: exec_order 起始偏移
            cumulative: True 时跨场景累加 exec_order（保持场景添加顺序）
            include_node_ids: 只展开指定 node_id 集合（None 表示全部）
        """
        scenario_cache = {}
        bulk_rows = []
        order = exec_order_offset
        for sid in scenario_ids:
            if sid not in scenario_cache:
                scenario_cache[sid] = ScenarioModel.get_by_id(sid)
            scenario_obj = scenario_cache.get(sid)
            if not scenario_obj:
                continue
            combos = expand_scenario(scenario_obj)
            for tn in reg_rows:
                node_id = tn['node_id']
                if include_node_ids is not None and node_id not in include_node_ids:
                    continue
                if existing_keys is not None and (node_id, sid) in existing_keys:
                    continue
                for device in self._split_devices(tn.get('devices', '')):
                    for combo in combos:
                        bulk_rows.append(self._build_exec_row(
                            task_id, sid, node_id, device, combo, scenario_obj,
                            order + combo['exec_order']))
            if cumulative:
                order += len(combos)
        return bulk_rows

    def _pre_check_subtasks(self, sub_tasks, task_id, detect_fio_version_func=None):
        """前置检查所有子任务涉及的节点

        Args:
            sub_tasks: 子任务列表
            task_id: 任务 ID
            detect_fio_version_func: 可选的 FIO 版本检测函数 detect_fio_version(ssh, fio_path)
        """
        if detect_fio_version_func is None:
            detect_fio_version_func = SSHFactory.detect_fio_version

        # 阶段0：校验 runtime 合法性（按 FIO 版本区分）
        checked_node_ids = set()
        fio_version_map = {}

        for st in sub_tasks:
            if st['node_id'] in checked_node_ids:
                continue
            # 检查是否在预检查期间被暂停
            cur_status = TaskModel.get_status_by_id(task_id)
            if cur_status in ('pausing', 'paused'):
                self._log(task_id, f'预检查期间检测到暂停状态（{cur_status}），中止预检查')
                return
            checked_node_ids.add(st['node_id'])

            self._log(task_id, f'节点 {st["host"]}: 正在建立SSH连接...')
            ssh = self._connect_func(st, task_id=task_id)

            self._log(task_id, f'节点 {st["host"]}: SSH连接成功')

            # 使用 FioDeployer 自动部署 FIO
            from services.fio.deployer import FioDeployer
            try:
                fio_path = FioDeployer.ensure_fio(ssh, task_id, self._log_func)
            except Exception as e:
                ssh.close()
                raise Exception(f"节点 {st['host']} FIO 不可用: {e}")

            # 保存 fio_path 供后续 runner.sh 使用
            for s in sub_tasks:
                if s['node_id'] == st['node_id']:
                    s['fio_path'] = fio_path

            # 探测最佳 ioengine
            best_engine = FioDeployer.detect_ioengine(ssh, fio_path)
            self._log(task_id, f'节点 {st["host"]}: ioengine={best_engine}')
            for s in sub_tasks:
                if s['node_id'] == st['node_id']:
                    s['ioengine'] = best_engine

            fio_version = detect_fio_version_func(ssh, fio_path)
            fio_version_map[st['node_id']] = fio_version
            _, fio_ver_str = ssh.exec_command(f'{fio_path} --version')
            self._log(task_id, f'节点 {st["host"]}: FIO 版本 {fio_ver_str.strip()} ({fio_version[0]}.{fio_version[1]})')

            ssh.close()

        # 根据 FIO 版本校验 runtime
        checked_runtimes = set()
        for st in sub_tasks:
            runtime = int(st.get('runtime', 0) or 0)
            scenario_runtime = int(st.get('scenario_runtime', 0) or 0)
            fio_major, fio_minor = fio_version_map.get(st['node_id'], (2, 0))
            runtime_key = (runtime, scenario_runtime, st['node_id'], st['device'], fio_major)
            if runtime_key in checked_runtimes:
                continue
            checked_runtimes.add(runtime_key)

            is_fio_v3_or_later = fio_major >= 3

            if is_fio_v3_or_later:
                min_runtime = 5
                version_label = 'FIO 3.x'
            else:
                min_runtime = 60
                version_label = 'FIO 2.x'

            if runtime > 0 and runtime < min_runtime:
                raise ValueError(f'子任务 runtime={runtime}s 过短（{st["scenario_name"]}@{st["device"]}），{version_label} 最小 runtime 为 {min_runtime} 秒。')

            if runtime == 0 and scenario_runtime > 0 and scenario_runtime < min_runtime:
                raise ValueError(f'场景 {st["scenario_name"]} 的 runtime={scenario_runtime}s 过短，{version_label} 最小 {min_runtime} 秒。')

        # 阶段1：设备存在性检查
        checked_node_ids_dev = set()
        for st in sub_tasks:
            if st['node_id'] in checked_node_ids_dev:
                continue
            checked_node_ids_dev.add(st['node_id'])

            ssh = SSHFactory.build_ssh(st)

            node_devices = set()
            for s in sub_tasks:
                if s['node_id'] == st['node_id']:
                    for dev in s['device'].split(','):
                        dev = dev.strip()
                        if dev:
                            node_devices.add(dev)

            for dev in sorted(node_devices):
                self._log(task_id, f'节点 {st["host"]}: 检查设备 {dev}...')
                rc_e, out_e = ssh.run_command(f'ls -la {dev}', timeout=10)
                if rc_e != 0:
                    ssh.close()
                    raise Exception(f"节点 {st['host']} 设备 {dev} 不存在")
                rc_b, out_b = ssh.run_command(f'test -b {dev}', timeout=10)
                if rc_b != 0:
                    self._log(task_id, f'节点 {st["host"]}: 警告 - 设备 {dev} 存在但不是块设备(可能是软链接/LVM)，继续执行')

            self._log(task_id, f'节点 {st["host"]} 前置检查通过')
            ssh.close()