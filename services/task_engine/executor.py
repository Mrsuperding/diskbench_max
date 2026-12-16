"""FioExecutor — FIO 执行器模块

从 orchestrator.py 拆出的核心执行逻辑：
- _run_subtask_group → run_subtask_group
- _poll_until_done → poll_until_done
- _run_precondition → run_precondition
- _run_warmup → run_warmup
- _collect_stopped_data → collect_stopped_data
"""
import base64
import re
import time
import json
import threading
from collections import defaultdict
from datetime import datetime, timedelta

from services.task_engine.ssh_factory import SSHFactory
from services.task_engine.fio_command import generate_jobfile, format_fio_command, build_runner_script
from services.task_engine.incremental_collector import IncrementalCollector
from services.task_engine.fio_log_collector import FioLogCollector
from services.task_engine.data_persistence import save_v3_samples_to_db, dual_write_clickhouse
from services.task_engine.quality_gate import run_quality_gates
from services.task_engine.result_aggregator import append_result
from services.task_engine.cleanup_service import release_locks_and_cleanup
from services.task_engine.utils import _save_fio_output, build_model_label
from services.task_engine.thread_registry import _register_thread, _unregister_thread, kill_task_threads
from services.task_engine.cancellation import get_token, clear_token

from models.task import TaskModel
from models.task_node import TaskNodeModel
from models.scenario import ScenarioModel
from models.task_scenario import TaskScenarioModel
import config
import logging
from models.database import get_db_connection

logger = logging.getLogger(__name__)

# Constants (from TaskEngine class)
COLLECT_RETRY_COUNT = 5
SSH_RETRY_DELAYS = [10, 20, 40, 60, 60]
MAX_POLL_WAIT_BASE = 600
MAX_POLL_WAIT_MARGIN = 600  # 多设备合并采集需要足够时间（5设备×~20s采集+SSH延迟）
INCREMENTAL_INTERVAL = 30
POLL_INTERVAL = 10
TASK_STOPPING_STATES = ('cancelling', 'stopping', 'force_stopping')
TASK_CANCEL_STATES = ('cancelling', 'cancelled', 'force_stopping', 'force_stopped')


class FioExecutor:
    """FIO 执行器：负责子任务的并行执行、轮询、预热、预处理。"""

    def __init__(self, log_func=None, lock=None, iostat_collectors=None,
                 incremental_collector=None):
        self._log = log_func or (lambda task_id, msg: None)
        self._lock = lock or threading.Lock()
        self._iostat_collectors = iostat_collectors or {}
        self._incremental_collector = incremental_collector or IncrementalCollector(log_func=self._log)
        self._fio_log_collector = FioLogCollector(log_func=self._log)
        # 任务级 SSH 连接池（跳板机握手 ~2.6s/次；子任务间复用连接）
        self._ssh_pools = {}
        self._ssh_pools_lock = threading.Lock()
        # Constants
        self.COLLECT_RETRY_COUNT = COLLECT_RETRY_COUNT
        self.SSH_RETRY_DELAYS = SSH_RETRY_DELAYS
        self.MAX_POLL_WAIT_BASE = MAX_POLL_WAIT_BASE
        self.MAX_POLL_WAIT_MARGIN = MAX_POLL_WAIT_MARGIN
        self.INCREMENTAL_INTERVAL = INCREMENTAL_INTERVAL
        self.POLL_INTERVAL = POLL_INTERVAL

    # ===== 任务级 SSH 连接池（2026-11-24 性能优化） =====
    # 背景：每子任务新建 SSH（跳板机隧道握手实测 2.6s）+ 采集前强制重连，
    # 多子任务任务纯握手开销巨大。池按 node_id 复用空闲连接，checkout 时
    # test_connection 验证存活（教训 #33 的精神：拿到的连接必须新鲜可用）。

    def _ssh_pool_for(self, task_id):
        with self._ssh_pools_lock:
            pool = self._ssh_pools.get(task_id)
            if pool is None:
                from services.task_engine.ssh_pool import TaskSSHPool
                pool = TaskSSHPool(task_id)
                self._ssh_pools[task_id] = pool
            return pool

    def _ssh_pool_checkout(self, task_id, st, label=''):
        """从任务连接池取该节点的可用连接（优先复用空闲连接并验证存活）"""
        return self._ssh_pool_for(task_id).checkout(st, label=label)

    def _ssh_pool_checkin(self, task_id, node_id, ssh):
        """归还连接到任务连接池"""
        if ssh is None:
            return
        self._ssh_pool_for(task_id).checkin(node_id, ssh)

    def _ssh_pool_close(self, task_id):
        """关闭任务的全部池化连接（任务收口时调用）"""
        with self._ssh_pools_lock:
            pool = self._ssh_pools.pop(task_id, None)
        if pool is not None:
            stats = pool.stats()
            pool.close_all()
            if stats['created'] > 0:
                self._log(task_id, f'[SSH池] 已关闭 {stats["created"]} 个连接')

    def _connect_with_retry(self, st, task_id=None, label=''):
        return SSHFactory.connect_with_retry(st, max_attempts=5, task_id=task_id, label=label, log_func=self._log)

    @staticmethod
    def _build_ssh(st):
        return SSHFactory.build_ssh(st)

    @staticmethod
    def detect_fio_version(ssh, fio_path='fio'):
        return SSHFactory.detect_fio_version(ssh, fio_path)

    def _run_subtask_group(self, task_id, group):
        """并行执行一组子任务"""
        threads = []
        results = []
        errors = []

        def run_single_subtask(st):
            try:
                # 构建子任务标识（矩阵场景使用标签）
                if st.get('fio_bs'):
                    iodepth_label = st.get('fio_iodepth', 0) or st.get('iodepth', 1)
                    sub_task_label = f"{st['scenario_name']}_{build_model_label([st], st['fio_bs'], st['fio_rw'], str(iodepth_label))}"
                else:
                    sub_task_label = st['scenario_name']

                started_at_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                TaskNodeModel.update_status(st['id'], 'running', started_at=started_at_str)
                st['started_at'] = started_at_str  # 同步更新内存中的 dict

                # 解析设备字符串（支持逗号分隔的多设备）- 必须在设备锁获取之前解析
                device_str = st.get('device', '')
                devices = [d.strip() for d in device_str.split(',') if d.strip()]
                device = devices[0] if devices else ''

                # ===== 设备锁：acquire =====
                from services.monitoring.device_lock import get_device_lock_manager
                dlm = get_device_lock_manager()

                # 为每个设备分别获取锁
                acquired_locks = []
                for single_device in devices:
                    success, msg = dlm.acquire(st['node_id'], single_device, task_id, ttl_sec=3600)
                    self._log(task_id, f'设备锁: {msg}')
                    if not success:
                        # 如果获取失败，需要释放之前已获取的锁
                        for prev_device in acquired_locks:
                            try:
                                dlm.release(st['node_id'], prev_device, task_id)
                            except Exception as e:
                                logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                        raise Exception(msg)
                    acquired_locks.append(single_device)

                # SSH 连接（任务级连接池：跳板机握手 ~2.6s/次，子任务间复用）
                try:
                    ssh = self._ssh_pool_checkout(task_id, st, label='[子任务]')
                except Exception:
                    # 取消或连接失败时释放已获取的设备锁
                    for prev_device in acquired_locks:
                        try:
                            dlm.release(st['node_id'], prev_device, task_id)
                        except Exception as e:
                            logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                    raise

                # 解析设备字符串（支持逗号分隔的多设备）- 必须在这里解析，因为后面需要用到
                device_str = st.get('device', '')
                devices = [d.strip() for d in device_str.split(',') if d.strip()]

                # 文件路径前缀（用于精准清理和文件命名）
                device = devices[0] if devices else ''  # 保留设备引用用于其他用途

                # 更新 iostat 设备→子任务映射 - 对于多设备，需要更新所有设备的映射
                # 注意：iostat 返回的 device 名不带 /dev/ 前缀（如 'sdb'），映射 key 也不带
                if hasattr(self, '_iostat_collectors') and self._iostat_collectors:
                    ic = self._iostat_collectors.get(st['node_id'])
                    if ic:
                        for single_device in devices:
                            dev_name = single_device.replace('/dev/', '').strip()
                            ic.update_device_mapping(dev_name, st['id'])

                # 创建任务/子任务独立目录 + 清理残留进程（合并为单次往返，原为 3 次命令+固定 sleep(2)≈9s）
                # pkill -9 由内核即时完成，且子任务目录前缀唯一（残留仅可能来自同 id 重跑），无需固定等待
                task_dir = f'/tmp/fio_platform/task_{task_id}'
                subtask_dir = f'{task_dir}/subtask_{st["id"]}'
                prefix = f'{subtask_dir}/fio'
                ssh.run_command(
                    f'mkdir -p {subtask_dir}; '
                    f'pkill -9 -f "{prefix}" 2>/dev/null; '
                    f'pkill -9 -f "{prefix}_runner" 2>/dev/null; true',
                    timeout=15)

                # runtime 优先级：子任务自定义 > 场景默认值
                effective_runtime = int(st.get('runtime', 0) or st.get('scenario_runtime', 0) or 60)

                # 写入 effective_runtime 到数据库
                TaskNodeModel.update_effective_runtime(st['id'], effective_runtime)

                # 优先使用 scenario 参数（方案B：IO 参数归 scenarios 表管）
                # 仅当 task_nodes 上有覆盖值（fio_bs 非空）时才用覆盖值
                bs = st.get('fio_bs') or st.get('scenario_bs', '')
                rw = st.get('fio_rw') or st.get('scenario_rw', '')
                raw_iodepth = st.get('fio_iodepth', 0) or 0
                fio_iodepth = int(raw_iodepth) if raw_iodepth else 0
                iodepth = fio_iodepth if fio_iodepth > 0 else (int(st['scenario_iodepth']) if st.get('scenario_iodepth') else 1)

                scenario = {
                    'name': st['scenario_name'],
                    'bs': bs,
                    'rw': rw,
                    'iodepth': iodepth,
                    'numjobs': st.get('scenario_numjobs') or 1,
                    'runtime': effective_runtime,
                    'extra_opts': st.get('scenario_extra_opts') or '',
                    'rwmixread': st.get('scenario_rwmixread') or 70,
                    'precondition': st.get('scenario_precondition') or 0,
                    'precondition_bs': st.get('scenario_precondition_bs') or '1M',
                    'precondition_passes': st.get('scenario_precondition_passes') or 1,
                    'warmup_rounds': st.get('scenario_warmup_rounds') or 0,
                    'data_consistency_check': st.get('scenario_data_consistency_check') or 0,
                    'time_based': st.get('time_based') if st.get('time_based') is not None else (st.get('scenario_time_based') if st.get('scenario_time_based') is not None else 1),
                    'direct': st.get('direct') if st.get('direct') is not None else (st.get('scenario_direct') if st.get('scenario_direct') is not None else 1),
                    'size': st.get('size') or st.get('scenario_size', ''),
                    'offset': st.get('offset') or st.get('scenario_offset', ''),
                }

                # ===== T1: 预写满盘阶段 =====
                self._run_precondition(task_id, device, scenario, ssh, subtask_dir)

                # ===== T1: 预热阶段 =====
                self._run_warmup(task_id, device, scenario, ssh, sub_task_label, subtask_dir)

                # ===== 错峰并行：start_delay =====
                start_delay = int(st.get('start_delay', 0) or 0)
                if start_delay > 0:
                    self._log(task_id, f'子任务 [{sub_task_label}] 延迟 {start_delay}s 后启动')
                    time.sleep(start_delay)

                # ===== 正式测试阶段 =====
                # 修改日志显示，支持多设备场景
                device_display = ','.join(devices) if len(devices) > 1 else device
                self._log(task_id, f'子任务 [{sub_task_label}] @ {st["host"]}:{device_display} 开始执行')

                # 注入 ioengine（从子任务前置检查结果）
                scenario['ioengine'] = st.get('ioengine', 'libaio')

                # 生成 jobfile（支持多设备）
                jobfile_content = self._generate_jobfile(scenario, devices)

                # 检测 FIO 版本（使用前置检查阶段保存的 fio_path）
                fio_path_for_detect = st.get('fio_path') or 'fio'
                fio_version = self.detect_fio_version(ssh, fio_path_for_detect)

                # 防御：如果检测到 2.x 但远端有 v3 log 文件，强制纠正
                if fio_version < (3, 0):
                    _, check_v3 = ssh.run_command(
                        f'test -f {subtask_dir}/manifest.json && echo V3 || echo V2', timeout=10)
                    if 'V3' in check_v3:
                        self._log(task_id, f'[警告] 版本检测为 {fio_version} 但发现 v3 manifest，强制纠正为 3.x')
                        fio_version = (3, 0)

                self._log(task_id, f'节点 {st["host"]}: FIO 版本 {fio_version[0]}.{fio_version[1]}')

                # 打印可读的 FIO 命令
                fio_path = st.get('fio_path') or 'fio'
                if fio_version >= (3, 0):
                    _extra = '--output-format=json --status-interval=1 --write_iops_log=... --write_lat_log=... --write_bw_log=... --write_hist_log=... --log_hist_msec=1000 --log_avg_msec=1000 --log_window_value=both'
                else:
                    _extra = '--status-interval=1 --percentile_list=99:99.9:99.99 --write_lat_log=... --log_avg_msec=1000'
                _fio_cmd = self._format_fio_command(jobfile_content, fio_path, _extra)
                self._log(task_id, f'[FIO命令] {st["host"]}: {_fio_cmd}')

                # 文件路径用新目录结构
                jobfile_path = f'{subtask_dir}/job.fio'
                runner_path = f'{subtask_dir}/runner.sh'
                done_file = f'{subtask_dir}/done'
                rc_file = f'{subtask_dir}/rc'
                log_file = f'{subtask_dir}/stdout.log'
                interval_file = f'{subtask_dir}/interval.txt'
                json_file = f'{subtask_dir}/fio_json.txt'
                stderr_file = f'{subtask_dir}/stderr.log'
                status_file = f'{subtask_dir}/status_interval.log'

                # 上传 jobfile（用 SFTP 替代 base64 echo，更快更可靠）
                try:
                    _sftp = ssh.client.open_sftp()
                    with _sftp.file(jobfile_path, 'wb') as _f:
                        _f.write(jobfile_content.encode('utf-8'))
                    _sftp.close()
                except Exception:
                    encoded = base64.b64encode(jobfile_content.encode()).decode()
                    ssh.exec_command(f'echo {encoded} | base64 -d > {jobfile_path}', timeout=10)

                # 获取 FIO 路径（从前置检查阶段保存）
                fio_path = st.get('fio_path') or 'fio'

                # 生成并上传 runner 脚本（v3 模式使用不同的命令）
                pid_file = f'{subtask_dir}/pid'
                runner_content = self._build_runner_script(
                    fio_path, jobfile_path, subtask_dir,
                    is_v3=(fio_version >= (3, 0)),
                    done_file=done_file, rc_file=rc_file, log_file=log_file,
                    interval_file=interval_file, json_file=json_file,
                    stderr_file=stderr_file, status_file=status_file,
                    pid_file=pid_file)
                # 用 SFTP 上传 runner.sh（与合并模式一致，更快更可靠）
                try:
                    _sftp = ssh.client.open_sftp()
                    with _sftp.file(runner_path, 'wb') as _f:
                        _f.write(runner_content.encode('utf-8'))
                    _sftp.close()
                    ssh.exec_command(f'chmod +x {runner_path}', timeout=10)
                except Exception:
                    encoded_runner = base64.b64encode(runner_content.encode()).decode()
                    ssh.exec_command(f'echo {encoded_runner} | base64 -d > {runner_path} && chmod +x {runner_path}', timeout=10)

                # 启动
                _ch = ssh.run_command_async(f'nohup setsid bash {runner_path} > /dev/null 2>&1 &')
                if _ch is not None:
                    try:
                        _ch.close()
                    except Exception as e:
                        logger.warning(f'[orchestrator] ClickHouse close: {str(e)[:80]}')

                # 验证 FIO 进程已启动：远端循环等 pid 文件后再 ps 确认
                # （单次往返，替代固定 sleep(2)+sleep(1)+read_available+ps 的 ~5-7s）
                _, ps_out = ssh.run_command(
                    f'for i in $(seq 1 20); do test -s {pid_file} && break; sleep 0.3; done; '
                    f'ps -ef | grep "fio {jobfile_path}" | grep -v grep | wc -l',
                    timeout=20)
                fio_count_match = re.search(r'(\d+)', ps_out)
                fio_count = int(fio_count_match.group(1)) if fio_count_match else 0

                if fio_count == 0:
                    # FIO 没启动，检查 runner 脚本的日志
                    try:
                        runner_log = ssh.read_file(log_file, max_size=1*1024*1024)
                    except Exception as e:
                        logger.warning(f'[orchestrator] runner log read: {str(e)[:80]}')
                        runner_log = 'no log'
                    # 检查 done 文件是否已存在（可能瞬间就完成了或失败了）
                    _, done_check = ssh.run_command(f'test -f {done_file} && echo DONE || echo WAIT', timeout=10)
                    if 'DONE' in done_check:
                        self._log(task_id, f'子任务 [{st["scenario_name"]}] @ {device_display}: FIO 已瞬间完成/失败，检查结果...')
                    else:
                        self._log(task_id, f'子任务 [{sub_task_label}] @ {device_display}: FIO 未启动! runner日志: {runner_log[:300]}')
                        # 尝试直接前台执行（兜底方案）
                        self._log(task_id, f'子任务 [{sub_task_label}] @ {device_display}: 尝试前台直接执行 runner 脚本...')
                        _ch = ssh.run_command_async(f'bash {runner_path}')
                        if _ch is not None:
                            try:
                                _ch.close()
                            except Exception as e:
                                logger.warning(f'[orchestrator] ClickHouse close: {str(e)[:80]}')
                        time.sleep(5)
                        ssh.read_available()
                else:
                    self._log(task_id, f'子任务 [{sub_task_label}] @ {device_display}: FIO 进程已启动 (进程数={fio_count})')
                    st['fio_started_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

                # 轮询等待完成（统一调用 _poll_until_done）
                job_subtask_map = [{
                    'sub_task_id': st['id'],
                    'node_id': st['node_id'],
                    'prev_elapsed': 0,
                    'prev_total_ios_read': 0,
                    'prev_total_ios_write': 0,
                    'prev_io_bytes_read': 0,
                    'prev_io_bytes_write': 0,
                    'prev_lat_mean_read': 0,
                    'prev_lat_mean_write': 0,
                    'subtask_start_time': None,
                }]
                result = self._poll_until_done(
                    ssh, task_id, sub_task_label, device_display,
                    done_file, rc_file, log_file, stderr_file, status_file,
                    jobfile_path, fio_version, effective_runtime,
                    job_subtask_map, is_merged=False, st=st,
                    devices=devices, dlm=dlm, subtask_dir=subtask_dir)
                if result is None:
                    return  # 暂停/取消已处理
                fio_rc, waited, job_subtask_map, last_status_offset = result

                # 读取秒级数据（v3 模式使用 FioV3Parser）
                if fio_version >= (3, 0):
                    self._log(task_id, f'子任务 [{sub_task_label}]: 使用 FIO v3 Collector（tar 单次拉取）')
                    from services.fio.v3_collector import FioV3Collector
                    import tarfile, io as _io

                    # 带重试的采集（5 次，与 SSH 重试策略一致）
                    v3_result = None
                    collect_error = None
                    _file_cache = {}
                    for attempt in range(self.COLLECT_RETRY_COUNT):
                        try:
                            # runner.sh 已预打包 _collect.tar.gz：单次 SFTP 拉取 + 本地解压，
                            # 再以 preloaded_files 走纯本地解析（替代逐文件 ls+6×read_file ≈7s）
                            tar_remote = f'{subtask_dir}/_collect.tar.gz'
                            _tar_data = ssh.read_file(tar_remote, return_bytes=True)
                            with tarfile.open(fileobj=_io.BytesIO(_tar_data), mode='r:gz') as _tar:
                                for _member in _tar.getmembers():
                                    if _member.isfile():
                                        _f = _tar.extractfile(_member)
                                        if _f:
                                            _file_cache[_member.name] = _f.read().decode('utf-8', errors='replace')
                            _preloaded = dict(_file_cache)
                            _preloaded['_ls_output'] = '\n'.join(sorted(_file_cache.keys()))
                            _preloaded['_fio_version'] = f'{fio_version[0]}.{fio_version[1]}'
                            v3_result = FioV3Collector().collect(
                                ssh, subtask_dir, effective_runtime, preloaded_files=_preloaded)
                            break
                        except FileNotFoundError:
                            # tar 包不存在（旧 runner/远端被清理）：回退直读模式
                            try:
                                v3_result = FioV3Collector().collect(ssh, subtask_dir, effective_runtime)
                                break
                            except Exception as e2:
                                collect_error = str(e2)
                                self._log(task_id, f'[采集重试] 第 {attempt+1}/{self.COLLECT_RETRY_COUNT} 次失败(直读): {collect_error[:100]}')
                                if attempt < self.COLLECT_RETRY_COUNT - 1:
                                    delay = self.SSH_RETRY_DELAYS[min(attempt, len(self.SSH_RETRY_DELAYS) - 1)]
                                    time.sleep(delay)
                                    try:
                                        ssh.close()
                                    except Exception as e:
                                        logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')
                                    ssh = self._build_ssh(st)
                        except Exception as e:
                            collect_error = str(e)
                            self._log(task_id, f'[采集重试] 第 {attempt+1}/{self.COLLECT_RETRY_COUNT} 次失败: {collect_error[:100]}')
                            if attempt < self.COLLECT_RETRY_COUNT - 1:
                                delay = self.SSH_RETRY_DELAYS[min(attempt, len(self.SSH_RETRY_DELAYS) - 1)]
                                time.sleep(delay)
                                try:
                                    ssh.close()
                                except Exception as e:
                                    logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')
                                ssh = self._build_ssh(st)

                    if v3_result is None:
                        # 5 次都失败：标记为 collect_failed，不标记为普通 failed
                        self._log(task_id, f'[采集失败] 5 次重试均失败: {collect_error}')
                        TaskNodeModel.update_status(st['id'], 'failed',
                            error_msg=f'collect_failed: {collect_error}')
                        # 保留远端文件供手动补采
                        raise Exception(f'Collector failed after 5 retries: {collect_error}')
                    parsed_samples = v3_result['samples']
                    summary = v3_result['summary']
                    parser_version = v3_result['parser_version']
                    log_files = v3_result['log_files']
                    quality_info = v3_result['quality']

                    self._log(task_id, f'v3 collector: {len(parsed_samples)} samples, parser={parser_version}')
                    hist_status = 'ok' if quality_info.get('histogram_available') else 'N/A'
                    if quality_info.get('histogram_parse_error'):
                        hist_status = f'FAIL: {quality_info["histogram_parse_error"]}'
                    self._log(task_id, f'Quality: coverage={quality_info["intersection_coverage"]:.1f}%, has_all_logs={quality_info["has_all_logs"]}, histogram={hist_status}')

                    # fidelity 自校验结果
                    fidelity = v3_result.get('fidelity', {})
                    if fidelity.get('status') == 'fail':
                        self._log(task_id, f'[fidelity FAIL] {fidelity["details"][:3]}')
                    else:
                        self._log(task_id, f'[fidelity PASS] {fidelity["checked_points"]} points, '
                            f'max_dev: iops={fidelity["max_iops_deviation"]}% lat={fidelity["max_lat_deviation"]}% bw={fidelity["max_bw_deviation"]}%')

                    # Get JSON text for saving（优先用 tar 解压缓存，免一次 SFTP 读）
                    json_file_path = f'{subtask_dir}/fio_json.txt'
                    json_text_for_save = _file_cache.get('fio_json.txt')
                    if json_text_for_save is None:
                        try:
                            json_text_for_save = ssh.read_file(json_file_path)
                        except FileNotFoundError:
                            json_text_for_save = ''

                    # Parse FIO JSON summary for sub_tasks (第一原则：汇总层直读 JSON，不从 samples 反推)
                    json_summary = {}
                    per_device_summaries = {}
                    if json_text_for_save:
                        try:
                            from services.fio.v3_parser import FioV3Parser
                            # 多设备场景：使用多设备解析方法
                            if len(devices) > 1:
                                per_device_summaries = FioV3Parser.parse_multi_device_results(json_text_for_save, devices)
                                # 计算聚合结果（向后兼容）
                                json_summary = FioV3Parser.parse_json_summary(json_text_for_save)
                            else:
                                json_summary = FioV3Parser.parse_json_summary(json_text_for_save)
                        except Exception as e:
                            self._log(task_id, f'[WARNING] JSON summary parse failed: {e}')

                    # Save FIO output (JSON text for quality check)
                    fio_output_path = _save_fio_output(st['id'], json_text_for_save)

                    # v3 分支：用子任务实际启动时间 + second 偏移计算真实 timestamp
                    # 优先使用 FIO 实际启动时间（最精确），其次子任务启动时间，兜底当前时间
                    if st.get('fio_started_at'):
                        try:
                            start_ts = datetime.strptime(st['fio_started_at'], '%Y-%m-%d %H:%M:%S')
                        except (ValueError, TypeError):
                            start_ts = datetime.now()
                    elif st.get('started_at'):
                        try:
                            start_ts = datetime.strptime(st['started_at'], '%Y-%m-%d %H:%M:%S')
                        except (ValueError, TypeError):
                            start_ts = datetime.now()
                    else:
                        start_ts = datetime.now()

                    # 秒级数据入库（v3 统一方法：DB 写入 + ClickHouse 双写）
                    self._save_v3_samples_to_db(
                        task_id, st, parsed_samples, start_ts,
                        st.get('device', ''))

                    # Update sub-task status with v3 fields (汇总层字段全部来自 FIO JSON，fallback 到 collector summary)
                    sub_summary = json_summary if json_summary else summary
                    fio_version_str = f'{fio_version[0]}.{fio_version[1]}'
                    TaskNodeModel.update_status(st['id'], 'completed',
                        iops=sub_summary.get('iops', 0),
                        bw=sub_summary.get('bw', 0),
                        lat_avg=sub_summary.get('lat_avg', 0),
                        lat_99=sub_summary.get('lat_p99', 0),
                        lat_999=sub_summary.get('lat_p999', 0),
                        lat_9999=sub_summary.get('lat_p9999', 0),
                        lat_max=sub_summary.get('lat_max', 0),
                        iops_read=sub_summary.get('iops_read', 0),
                        iops_write=sub_summary.get('iops_write', 0),
                        bw_read=sub_summary.get('bw_read', 0),
                        bw_write=sub_summary.get('bw_write', 0),
                        read_lat=sub_summary.get('lat_avg_read', 0),
                        write_lat=sub_summary.get('lat_avg_write', 0),
                        fio_version=fio_version_str,
                        fio_output=f'file://{fio_output_path}',
                        finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))

                    # v3 quality: fidelity + 数据合理性门禁
                    self._run_quality_gates(
                        task_id, st, sub_summary, fidelity,
                        parser_version, fio_version)

                    # v3 结果写入内存列表（供 _aggregate_subtasks 汇总到 task 表）
                    # 多设备场景：为每个设备创建独立的结果记录
                    if len(devices) > 1 and per_device_summaries:
                        for dev in devices:
                            if dev in per_device_summaries:
                                self._append_result(
                                    results, st, dev,
                                    per_device_summaries[dev])
                    else:
                        self._append_result(results, st, device, sub_summary)

                    # === v3 路径：释放设备锁 + 清理（连接归还连接池复用） ===
                    self._release_locks_and_cleanup(
                        task_id, dlm, st['node_id'], devices,
                        ssh, st, 'completed', close_ssh=False)
                    self._ssh_pool_checkin(task_id, st['node_id'], ssh)

                else:
                    # FIO 2.x legacy mode (existing code path)
                    try:
                        interval_text = ssh.read_file(interval_file)
                    except FileNotFoundError:
                        self._log(task_id, f'interval 文件不存在: {interval_file}')
                        TaskNodeModel.update_status(st['id'], 'failed')
                        raise Exception(f'采集失败：interval 文件不存在')
                    parsed = LatencyParser.parse_interval_file(interval_text, bs_hint=bs)

                    # Try to read and merge clat.log for precise per-second latencies
                    from services.fio.log_parser import FioLogParser
                    clat_log_path = f'{subtask_dir}/fio_log_clat.log'
                    lat_source = 'interval_delta_fallback'
                    clat_precise_weight = True
                    try:
                        clat_text = ssh.read_file(clat_log_path)
                        clat_samples = FioLogParser.parse_clat_log(clat_text, effective_runtime=effective_runtime)

                        merged = FioLogParser.merge_with_iops(
                            clat_samples, parsed['samples'], rwmixread=scenario.get('rwmixread', 70))

                        # Replace lat_avg in interval samples with clat-based values
                        lat_by_second = {s['second']: s for s in merged['samples']}
                        for s in parsed['samples']:
                            sec = s.get('second', 0)
                            if sec in lat_by_second and lat_by_second[sec]['lat_avg'] is not None:
                                s['lat_avg'] = lat_by_second[sec]['lat_avg']

                        lat_source = 'clat_log'
                        clat_precise_weight = merged['used_precise_weight']
                    except FileNotFoundError:
                        # clat.log not found, fallback to interval delta
                        pass

                    # 秒级数据入库（v2 12-column format, 独立于 v3 方法）
                    if parsed['samples']:
                        if not st['id'] or st['id'] <= 0:
                            self._log(task_id, f'[错误] sub_task_id 无效: {st["id"]}，跳过采样存储')
                        else:
                            with self._lock:
                                sample_conn = get_db_connection()
                                try:
                                    ch_rows_2 = []
                                    for sample in parsed['samples']:
                                        sample_conn.execute('''
                                            INSERT OR REPLACE INTO latency_samples
                                            (task_id, task_node_id, node_id, second, timestamp,
                                             lat_avg, lat_p99, lat_p999, lat_p9999, lat_max, iops, bw)
                                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                        ''', (task_id, st['id'], st['node_id'], sample.get('second', 0),
                                              sample.get('timestamp', ''),
                                              sample.get('lat_avg', 0), sample.get('lat_p99', 0),
                                              sample.get('lat_p999', 0), sample.get('lat_p9999', 0),
                                              sample.get('lat_max', 0),
                                              sample.get('iops', 0), sample.get('bw', 0)))
                                        ch_rows_2.append({
                                            'second': sample.get('second', 0),
                                            'timestamp': sample.get('timestamp', ''),
                                            'lat_avg': sample.get('lat_avg', 0),
                                            'lat_p99': sample.get('lat_p99', 0),
                                            'lat_p999': sample.get('lat_p999', 0),
                                            'lat_p9999': sample.get('lat_p9999', 0),
                                            'lat_max': sample.get('lat_max', 0),
                                            'iops': sample.get('iops', 0),
                                            'bw': sample.get('bw', 0),
                                            'node_id': st['node_id']
                                        })
                                    sample_conn.commit()
                                    # ClickHouse Dual-Write
                                    self._dual_write_clickhouse(
                                        task_id, st, ch_rows_2, sample_conn, 'point 2')
                                finally:
                                    sample_conn.close()

                    # 汇总结果
                    summary = parsed['summary']

                    # Save FIO output first (needed for quality checker)
                    fio_output_path = _save_fio_output(st['id'], interval_text)

                    # ===== Step 7: Data Quality Check =====
                    from services.analytics.data_quality_checker import DataQualityChecker

                    quality = DataQualityChecker.check_subtask(
                        sub_task_id=st['id'],
                        raw_file_path=fio_output_path,
                        samples=parsed['samples'],
                        summary=summary,
                        iodepth=iodepth,
                        bs_kb=int(bs.replace('k', '').replace('K', '')) if 'k' in bs.lower() else 4,
                        parser_version='clat_log_v1' if lat_source == 'clat_log' else 'latency_delta_v2',
                        clat_log_path=f'{subtask_dir}/fio_log_clat.log',
                        subtask_dir=subtask_dir
                    )

                    # Write quality result to DB
                    parser_ver = 'clat_log_v1' if lat_source == 'clat_log' else 'latency_delta_v2'
                    TaskNodeModel.update_quality_result(st['id'], quality['status'], quality['message'], parser_ver)

                    # Log quality result
                    if quality['status'] == 'pass':
                        self._log(task_id, f'[数据质量] ST{st["id"]} {device} 通过')
                    elif quality['status'] == 'warn':
                        self._log(task_id, f'[数据质量告警] ST{st["id"]} {device}: {quality["message"]}')
                    else:
                        self._log(task_id, f'[数据质量失败] ST{st["id"]} {device}: {quality["message"]}')

                    # v2 数据合理性门禁
                    self._run_quality_gates(
                        task_id, st, summary, None,
                        parser_ver, None)

                    # Update sub-task status - FIO output saved to file (already saved above for quality check)
                    TaskNodeModel.update_status(st['id'], 'completed',
                        iops=summary.get('iops', 0), bw=summary.get('bw', 0),
                        lat_avg=summary.get('lat_avg', 0), lat_99=summary.get('lat_p99', 0),
                        lat_999=summary.get('lat_p999', 0), lat_9999=summary.get('lat_p9999', 0),
                        lat_max=summary.get('lat_max', 0),
                        fio_output=f'file://{fio_output_path}',
                        finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))

                    # ===== 完成前数据完整性校验 =====
                    integrity_issues = []
                    if not interval_text or len(interval_text.strip()) < 10:
                        integrity_issues.append('FIO输出为空')
                    if fio_rc is None or fio_rc == -1:
                        integrity_issues.append('退出码未捕获')

                    # 检查数据点数量
                    eff_rt = st.get('runtime') or scenario.get('runtime', 0)
                    eff_rt = int(eff_rt) if eff_rt else 0
                    if eff_rt > 0:
                        conn_check = get_db_connection()
                        c_check = conn_check.cursor()
                        c_check.execute('SELECT COUNT(*) as cnt FROM latency_samples WHERE task_node_id=?',
                                        (st['id'],))
                        sample_count = c_check.fetchone()['cnt']
                        conn_check.close()
                        expected_min = max(1, int(eff_rt * 0.5))
                        if sample_count < expected_min:
                            integrity_issues.append(f'数据点{sample_count}条<预期{expected_min}条')

                    if integrity_issues:
                        self._log(task_id, f'[警告] 子任务数据完整性问题: {"; ".join(integrity_issues)}')
                        final_status = 'failed'
                        error_msg = '数据完整性校验失败: ' + '; '.join(integrity_issues)
                    else:
                        final_status = 'completed'

                    # Update sub-task status based on integrity check
                    if final_status == 'completed':
                        TaskNodeModel.update_status(st['id'], 'completed',
                            iops=summary.get('iops', 0), bw=summary.get('bw', 0),
                            lat_avg=summary.get('lat_avg', 0), lat_99=summary.get('lat_p99', 0),
                            lat_999=summary.get('lat_p999', 0), lat_9999=summary.get('lat_p9999', 0),
                            lat_max=summary.get('lat_max', 0),
                            fio_output=f'file://{fio_output_path}',
                            finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                    else:
                        TaskNodeModel.update_status(st['id'], 'failed', error_msg=error_msg)

                    # v2 结果写入内存列表
                    self._append_result(results, st, device, summary)

                    # ===== 数据一致性校验（场景勾选时执行）=====
                    if int(scenario.get('data_consistency_check', 0) or 0):
                        self._log(task_id, f'[数据一致性校验] ST{st["id"]} {device}: 开始校验...')
                        try:
                            consistency_issues = self._check_data_consistency(st['id'], task_id)
                            if consistency_issues:
                                self._log(task_id, f'[数据一致性校验] ST{st["id"]} {device}: 发现问题: {"; ".join(consistency_issues)}')
                            else:
                                self._log(task_id, f'[数据一致性校验] ST{st["id"]} {device}: 通过')
                        except Exception as cons_err:
                            self._log(task_id, f'[数据一致性校验] ST{st["id"]} {device}: 校验异常: {str(cons_err)[:120]}')

                    # === v2 路径：释放设备锁 + 清理 ===
                    self._release_locks_and_cleanup(
                        task_id, dlm, st['node_id'], devices,
                        ssh, st, final_status if 'final_status' in locals() else 'completed')

            except Exception as e:
                self._log(task_id, f'[错误] 子任务 ST{st["id"]} {st.get("scenario_name","?")}@{st.get("device","?")} 崩溃: {str(e)[:500]}')
                # 尝试读取并记录退出码（如果有的话）
                try:
                    if 'rc_file' in locals() and 'ssh' in locals():
                        try:
                            rc_text = ssh.read_file(rc_file, max_size=1024).strip()
                        except Exception as e:
                            logger.warning(f'[orchestrator] rc file read (single): {str(e)[:80]}')
                            rc_text = ''

                        if rc_text and re.fullmatch(r'-?\d+', rc_text):
                            fio_rc = int(rc_text)
                            if fio_rc < -1 or fio_rc > 255:
                                fio_rc = -1
                        else:
                            fio_rc = -1
                        TaskNodeModel.update_exit_code(st['id'], fio_rc)
                except Exception as e:
                    logger.warning(f'[orchestrator] run_single_subtask: status update: {str(e)[:80]}')

                TaskNodeModel.update_status(st['id'], 'failed')

                # 释放设备锁
                try:
                    # 释放所有设备的锁
                    for single_device in devices:
                        try:
                            dlm.release(st['node_id'], single_device, task_id)
                            self._log(task_id, f'设备锁释放(异常): {single_device}@node_{st["node_id"]}')
                        except Exception as e:
                            logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                except Exception as e:
                    logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')

                # === 远端文件清理策略 ===
                # 失败任务：保留7天供排查（由 StartupRecovery 定期清理）
                try:
                    if 'ssh' in locals():
                        self._cleanup_remote_files(ssh, st, 'failed')
                        self._ssh_pool_checkin(task_id, st['node_id'], ssh)
                except Exception as cleanup_err:
                    self._log(task_id, f'[清理] subtask {st["id"]}: 归还SSH连接失败 - {cleanup_err}')

                with self._lock:
                    errors.append(f'{st["scenario_name"]}@{st["device"]}: {str(e)}')

        # ===== 按 node_id 分组执行 =====
        # 同一节点、同一IO模型的多个设备子任务合并为一个 FIO 进程
        node_groups = {}
        for st in group:
            nid = st['node_id']
            if nid not in node_groups:
                node_groups[nid] = []
            node_groups[nid].append(st)

        def run_merged_node_subtasks(node_subtasks):
            """同一节点多个设备合并为一个 FIO 进程执行"""
            # 单设备场景：直接走 run_single_subtask（完全向后兼容）
            if len(node_subtasks) == 1:
                return run_single_subtask(node_subtasks[0])

            # 多设备合并场景
            first_st = node_subtasks[0]
            node_id = first_st['node_id']
            host = first_st['host']
            devices = [st.get('device', '').strip() for st in node_subtasks]
            device_display = ','.join(devices)

            # 构建合并标签
            if first_st.get('fio_bs'):
                iodepth_label = first_st.get('fio_iodepth', 0) or first_st.get('iodepth', 1)
                merged_label = f"{first_st['scenario_name']}_{build_model_label(node_subtasks, first_st['fio_bs'], first_st['fio_rw'], str(iodepth_label))}_merged"
            else:
                merged_label = f"{first_st['scenario_name']}_merged"

            try:
                # 1. 标记所有子任务为 running
                started_at_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                for st in node_subtasks:
                    TaskNodeModel.update_status(st['id'], 'running', started_at=started_at_str)
                    st['started_at'] = started_at_str

                # 2. 获取所有设备的锁
                from services.monitoring.device_lock import get_device_lock_manager
                dlm = get_device_lock_manager()
                acquired_locks = []
                for st in node_subtasks:
                    single_device = st.get('device', '').strip()
                    success, msg = dlm.acquire(st['node_id'], single_device, task_id, ttl_sec=3600)
                    self._log(task_id, f'设备锁(合并): {msg}')
                    if not success:
                        for prev_dev in acquired_locks:
                            try:
                                dlm.release(st['node_id'], prev_dev, task_id)
                            except Exception as e:
                                logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                        raise Exception(msg)
                    acquired_locks.append(single_device)

                # 3. SSH 连接（任务级连接池：跨 IO 模型组复用，省跳板机握手 ~2.6s/组）
                try:
                    ssh = self._ssh_pool_checkout(task_id, first_st, label='[合并组]')
                except Exception:
                    for prev_dev in acquired_locks:
                        try:
                            dlm.release(st['node_id'], prev_dev, task_id)
                        except Exception as e:
                            logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                    raise

                # 4. 更新 iostat 映射
                # 注意：iostat 返回的 device 名不带 /dev/ 前缀（如 'sdb'），映射 key 也不带
                if hasattr(self, '_iostat_collectors') and self._iostat_collectors:
                    ic = self._iostat_collectors.get(node_id)
                    if ic:
                        for st in node_subtasks:
                            single_device = st.get('device', '').strip().replace('/dev/', '')
                            ic.update_device_mapping(single_device, st['id'])

                # 4b. 用当前 SSH 连接启动 iostat 后台进程（复用 SSH，避免独立连接的 MaxSessions 限制）
                if hasattr(self, '_iostat_collectors') and self._iostat_collectors:
                    ic = self._iostat_collectors.get(node_id)
                    if ic:
                        ic.start_remote_with_ssh(ssh, task_id)

                # 5. 创建远程目录 + 清理残留进程（合并为单次往返；原为
                # N 次 mkdir + 2 次 pkill + 固定 sleep(2)，多设备组 ~12s+）
                task_dir = f'/tmp/fio_platform/task_{task_id}'
                # 使用第一个子任务的目录作为 FIO 工作目录
                primary_subtask_dir = f'{task_dir}/subtask_{node_subtasks[0]["id"]}'
                prefix = f'{primary_subtask_dir}/fio'
                _mkdirs = ' '.join(f'{task_dir}/subtask_{_st["id"]}' for _st in node_subtasks)
                ssh.run_command(
                    f'mkdir -p {_mkdirs}; '
                    f'pkill -9 -f "{prefix}" 2>/dev/null; '
                    f'pkill -9 -f "{prefix}_runner" 2>/dev/null; true',
                    timeout=15)

                # 6. 构建 scenario 和 jobfile（多设备合并，per_job_reporting=True）
                effective_runtime = int(first_st.get('runtime', 0) or first_st.get('scenario_runtime', 0) or 60)
                for st in node_subtasks:
                    TaskNodeModel.update_effective_runtime(st['id'], effective_runtime)

                bs = first_st.get('fio_bs') or first_st.get('scenario_bs', '')
                rw = first_st.get('fio_rw') or first_st.get('scenario_rw', '')
                raw_iodepth = first_st.get('fio_iodepth', 0) or 0
                fio_iodepth = int(raw_iodepth) if raw_iodepth else 0
                iodepth = fio_iodepth if fio_iodepth > 0 else (int(first_st['scenario_iodepth']) if first_st.get('scenario_iodepth') else 1)

                scenario = {
                    'name': first_st['scenario_name'],
                    'bs': bs,
                    'rw': rw,
                    'iodepth': iodepth,
                    'numjobs': first_st.get('scenario_numjobs') or 1,
                    'runtime': effective_runtime,
                    'extra_opts': first_st.get('scenario_extra_opts') or '',
                    'rwmixread': first_st.get('scenario_rwmixread') or 70,
                    'precondition': first_st.get('scenario_precondition') or 0,
                    'precondition_bs': first_st.get('scenario_precondition_bs') or '1M',
                    'precondition_passes': first_st.get('scenario_precondition_passes') or 1,
                    'warmup_rounds': first_st.get('scenario_warmup_rounds') or 0,
                    'data_consistency_check': first_st.get('scenario_data_consistency_check') or 0,
                    'time_based': first_st.get('time_based') if first_st.get('time_based') is not None else (first_st.get('scenario_time_based') if first_st.get('scenario_time_based') is not None else 1),
                    'direct': first_st.get('direct') if first_st.get('direct') is not None else (first_st.get('scenario_direct') if first_st.get('scenario_direct') is not None else 1),
                    'size': first_st.get('size') or first_st.get('scenario_size', ''),
                    'offset': first_st.get('offset') or first_st.get('scenario_offset', ''),
                }

                # 注入 ioengine
                scenario['ioengine'] = first_st.get('ioengine', 'libaio')

                # 生成 jobfile（多设备，per_job_reporting 去掉 group_reporting）
                jobfile_content = self._generate_jobfile(scenario, devices, per_job_reporting=True)

                # 7. 检测 FIO 版本
                fio_path_for_detect = first_st.get('fio_path') or 'fio'
                fio_version = self.detect_fio_version(ssh, fio_path_for_detect)

                # 防御：如果检测到 2.x 但远端有 v3 log 文件，强制纠正
                if fio_version < (3, 0):
                    _, check_v3 = ssh.run_command(
                        f'test -f {primary_subtask_dir}/manifest.json && echo V3 || echo V2', timeout=10)
                    if 'V3' in check_v3:
                        self._log(task_id, f'[警告] 版本检测为 {fio_version} 但发现 v3 manifest，强制纠正为 3.x')
                        fio_version = (3, 0)

                self._log(task_id, f'合并组 [{merged_label}] @ {host}:{device_display}: FIO 版本 {fio_version[0]}.{fio_version[1]}')

                # 打印可读的 FIO 命令
                fio_path = first_st.get('fio_path') or 'fio'
                if fio_version >= (3, 0):
                    _extra = '--output-format=json --status-interval=1 --write_iops_log=... --write_lat_log=... --write_bw_log=... --write_hist_log=... --log_hist_msec=1000 --log_avg_msec=1000 --log_window_value=both'
                else:
                    _extra = '--status-interval=1 --percentile_list=99:99.9:99.99 --write_lat_log=... --log_avg_msec=1000'
                _fio_cmd = self._format_fio_command(jobfile_content, fio_path, _extra)
                self._log(task_id, f'[FIO命令] {host} [{merged_label}]: {_fio_cmd}')

                # 8. 预写满盘和预热（每个设备独立执行，使用第一个子任务的目录）
                for st in node_subtasks:
                    single_device = st.get('device', '').strip()
                    self._run_precondition(task_id, single_device, scenario, ssh, primary_subtask_dir)
                    self._run_warmup(task_id, single_device, scenario, ssh, merged_label, primary_subtask_dir)

# 9. 一次 SFTP 上传 jobfile + runner.sh（2 个文件 1 次连接）
                jobfile_path = f'{primary_subtask_dir}/job.fio'
                fio_path = first_st.get('fio_path') or 'fio'

                # 10. 生成 runner 脚本（iostat 已内嵌，平台无需单独启动）
                pid_file = f'{primary_subtask_dir}/pid'
                runner_path = f'{primary_subtask_dir}/runner.sh'
                done_file = f'{primary_subtask_dir}/done'
                started_file = f'{primary_subtask_dir}/started'
                rc_file = f'{primary_subtask_dir}/rc'
                log_file = f'{primary_subtask_dir}/stdout.log'
                interval_file = f'{primary_subtask_dir}/interval.txt'
                json_file = f'{primary_subtask_dir}/fio_json.txt'
                stderr_file = f'{primary_subtask_dir}/stderr.log'
                status_file = f'{primary_subtask_dir}/status_interval.log'

                # iostat 设备列表和日志路径（由 runner.sh 内嵌启动/停止）
                _iostat_devs = [d.replace('/dev/', '') for d in devices] if devices else None
                _iostat_log = f'{task_dir}/iostat.log' if _iostat_devs else None
                runner_content = self._build_runner_script(
                    fio_path, jobfile_path, primary_subtask_dir,
                    is_v3=(fio_version >= (3, 0)),
                    done_file=done_file, rc_file=rc_file, log_file=log_file,
                    interval_file=interval_file, json_file=json_file,
                    stderr_file=stderr_file, status_file=status_file,
                    pid_file=pid_file,
                    iostat_devices=_iostat_devs, iostat_log=_iostat_log)

                # 一次 SFTP 上传 jobfile + runner.sh
                try:
                    _sftp = ssh.client.open_sftp()
                    with _sftp.file(jobfile_path, 'wb') as _f:
                        _f.write(jobfile_content.encode('utf-8'))
                    with _sftp.file(runner_path, 'wb') as _f:
                        _f.write(runner_content.encode('utf-8'))
                    _sftp.close()
                except Exception:
                    encoded = base64.b64encode(jobfile_content.encode()).decode()
                    ssh.exec_command(f'echo {encoded} | base64 -d > {jobfile_path}', timeout=10)
                    encoded_runner = base64.b64encode(runner_content.encode()).decode()
                    ssh.exec_command(f'echo {encoded_runner} | base64 -d > {runner_path}', timeout=10)

                # 11. FIO 完全脱离连接启动：setsid + nohup + </dev/null
                _start_cmd = f"chmod +x {runner_path} && rm -f {started_file} {done_file} && setsid bash -c 'nohup bash {runner_path} >/dev/null 2>&1 </dev/null &' && echo START_OK"
                try:
                    _rc, _out = ssh.exec_command(_start_cmd, timeout=10)
                    _start_ok = 'START_OK' in (_out or '')
                except Exception:
                    _start_ok = False

                if not _start_ok:
                    try:
                        ssh.run_command(
                            f'chmod +x {runner_path} && rm -f {started_file} {done_file} && '
                            f'nohup setsid bash {runner_path} > /dev/null 2>&1 &',
                            timeout=10)
                    except Exception:
                        pass

                # 等待 started 标记文件（替代固定 sleep），最多等 10 秒
                _started_ok = False
                for _ in range(20):
                    time.sleep(0.5)
                    try:
                        _, _started_out = ssh.run_command(f'test -f {started_file} && echo OK || echo WAIT', timeout=5)
                        if 'OK' in _started_out:
                            _started_ok = True
                            break
                    except Exception:
                        pass

                if _started_ok:
                    self._log(task_id, f'合并组 [{merged_label}] @ {device_display}: FIO 进程已启动 (started 标记检测)')
                    fio_started_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    for st in node_subtasks:
                        st['fio_started_at'] = fio_started_at
                else:
                    # 检查是否已瞬间完成
                    _, done_check = ssh.run_command(f'test -f {done_file} && echo DONE || echo WAIT', timeout=10)
                    if 'DONE' in done_check:
                        self._log(task_id, f'合并组 [{merged_label}] @ {device_display}: FIO 已瞬间完成/失败')
                    else:
                        try:
                            runner_log = ssh.read_file(log_file, max_size=1*1024*1024)
                        except Exception as e:
                            logger.warning(f'[orchestrator] runner log read (merged): {str(e)[:80]}')
                            runner_log = 'no log'
                        self._log(task_id, f'合并组 [{merged_label}] @ {device_display}: FIO 未启动! 日志: {runner_log[:300]}')
                        # 兜底：直接前台执行
                        _ch = ssh.run_command_async(f'bash {runner_path}')
                        if _ch is not None:
                            try:
                                _ch.close()
                            except Exception as e:
                                logger.warning(f'[orchestrator] ClickHouse close: {str(e)[:80]}')
                        time.sleep(3)

                # 12. 轮询等待完成（统一调用 _poll_until_done）
                job_subtask_map = [{
                    'sub_task_id': _st['id'],
                    'node_id': _st['node_id'],
                    'prev_elapsed': 0,
                    'prev_total_ios_read': 0,
                    'prev_total_ios_write': 0,
                    'prev_io_bytes_read': 0,
                    'prev_io_bytes_write': 0,
                    'prev_lat_mean_read': 0,
                    'prev_lat_mean_write': 0,
                    'subtask_start_time': None,
                } for _st in node_subtasks]
                result = self._poll_until_done(
                    ssh, task_id, merged_label, device_display,
                    done_file, rc_file, log_file, stderr_file, status_file,
                    jobfile_path, fio_version, effective_runtime,
                    job_subtask_map, is_merged=True, node_subtasks=node_subtasks,
                    primary_subtask_dir=primary_subtask_dir, dlm=dlm,
                    task_dir=task_dir, st=node_subtasks[0], devices=devices)
                if result is None:
                    return  # 暂停/取消已处理
                fio_rc, waited, job_subtask_map, _last_status_offset = result

                # 13. 采集和解析（v3 模式）— runner.sh 已预打包 tar，只需一次 SFTP 拉取
                if fio_version >= (3, 0):
                    self._log(task_id, f'合并组 [{merged_label}]: 使用 FIO v3 Collector（按 job 分拆结果）')

                    # 采集前重取验证过的连接（连接池：优先复用空闲连接并验证存活，
                    # 替代固定 close+新建的跳板机握手 ~2.6s；教训 #33 由 checkout
                    # 内的 test_connection 保证）
                    self._ssh_pool_checkin(task_id, node_id, ssh)
                    ssh = self._ssh_pool_checkout(task_id, first_st, label='[采集重连]')

                    # runner.sh 已预打包 _collect.tar.gz，只需一次 SFTP 拉取
                    import tarfile, io as _io
                    tar_remote = f'{primary_subtask_dir}/_collect.tar.gz'
                    _tar_data = None
                    try:
                        _tar_data = ssh.read_file(tar_remote, return_bytes=True)
                        self._log(task_id, f'[采集] tar 包拉回成功: {len(_tar_data)} bytes')
                    except Exception as e:
                        _tar_data = None
                        self._log(task_id, f'[WARNING] SFTP 拉回 tar 包失败: {e}，回退到远端 tar')
                        # fallback: 远端 tar
                        tar_files = ['fio_log_iops.1.log', 'fio_log_clat.1.log',
                                     'fio_log_bw.1.log', 'fio_log_clat_hist.1.log',
                                     'fio_json.txt', 'manifest.json']
                        tar_cmd = f'tar czf {tar_remote} -C {primary_subtask_dir} {" ".join(tar_files)} 2>&1'
                        try:
                            ssh.run_command(tar_cmd, timeout=15)
                            _tar_data = ssh.read_file(tar_remote, return_bytes=True)
                            self._log(task_id, f'[采集] fallback tar 包拉回成功: {len(_tar_data)} bytes')
                        except Exception as e2:
                            self._log(task_id, f'[WARNING] fallback tar 也失败: {e2}')
                    # 清理远端 tar 包
                    try:
                        ssh.run_command(f'rm -f {tar_remote}', timeout=5)
                    except Exception:
                        pass

                    # 解压 tar 到内存字典
                    _file_cache = {}
                    if _tar_data:
                        try:
                            raw_bytes = _tar_data if isinstance(_tar_data, bytes) else _tar_data.encode('utf-8')
                            buf = _io.BytesIO(raw_bytes)
                            with tarfile.open(fileobj=buf, mode='r:gz') as tar:
                                for member in tar.getmembers():
                                    if member.isfile():
                                        f = tar.extractfile(member)
                                        if f:
                                            _file_cache[member.name] = f.read().decode('utf-8', errors='replace')
                        except Exception as e:
                            self._log(task_id, f'[WARNING] tar 解压失败: {e}')

                    # 读取时间戳（runner.sh 记录的精确时间）
                    try:
                        _, _fio_start_ts = ssh.run_command(f'cat {primary_subtask_dir}/fio_start_ts 2>/dev/null', timeout=5)
                        _, _fio_end_ts = ssh.run_command(f'cat {primary_subtask_dir}/fio_end_ts 2>/dev/null', timeout=5)
                        _, _done_ts = ssh.run_command(f'cat {primary_subtask_dir}/done_ts 2>/dev/null', timeout=5)
                        if _fio_start_ts.strip() and _fio_end_ts.strip():
                            self._log(task_id, f'[时间戳] fio_start={_fio_start_ts.strip()} fio_end={_fio_end_ts.strip()} done={_done_ts.strip()}')
                    except Exception:
                        pass

                    # 释放所有设备锁（采集解析移入后台线程，不阻塞下一组启动）
                    for _st in node_subtasks:
                        self._release_locks_and_cleanup(
                            task_id, dlm, _st['node_id'],
                            [_st.get('device', '').strip()],
                            None, _st, 'completed', cleanup=False, close_ssh=False)

                    # 后台线程做采集+解析+入库（不阻塞主流程启动下一组）
                    def _background_collect(node_subtasks_local, ssh_conn, file_cache, fio_ver, merged_label_local,
                                           task_id_local, task_dir_local, effective_runtime_local, devices_local,
                                           first_st_local, log_func_local):
                        """后台采集+解析+入库线程"""
                        import threading as _threading
                        json_text = file_cache.get('fio_json.txt', '')
                        if not json_text:
                            try:
                                json_text = ssh_conn.read_file(f'{primary_subtask_dir}/fio_json.txt')
                            except FileNotFoundError:
                                json_text = ''

                        per_device_summaries = {}
                        if json_text:
                            try:
                                from services.fio.v3_parser import FioV3Parser
                                per_device_summaries = FioV3Parser.parse_multi_device_results(json_text, devices_local)
                            except Exception as e:
                                log_func_local(task_id_local, f'[WARNING] 合并组 JSON 按设备分拆失败: {e}')

                        collect_errors = []
                        for job_idx, st in enumerate(node_subtasks_local):
                            log_func_local(task_id_local, f'[采集] 开始采集 job{job_idx+1} ST{st["id"]}')
                            try:
                                self._collect_and_save_merged(job_idx, st, ssh_conn, file_cache, fio_ver,
                                    json_text, per_device_summaries, task_id_local, task_dir_local,
                                    effective_runtime_local, devices_local, log_func_local)
                            except Exception as thread_e:
                                err_msg = str(thread_e)[:200]
                                collect_errors.append(f'job{job_idx+1} ST{st["id"]}: {err_msg}')
                                log_func_local(task_id_local, f'[采集错误] job{job_idx+1} ST{st["id"]}: {err_msg}')

                        if collect_errors:
                            log_func_local(task_id_local, f'[WARNING] 采集部分失败: {collect_errors}')

                        # 清理远端文件
                        try:
                            for st in node_subtasks_local:
                                self._cleanup_remote_files(ssh_conn, st, 'completed')
                        except Exception:
                            pass
                        # 连接归还连接池（供后续 IO 模型组复用）
                        try:
                            self._ssh_pool_checkin(
                                task_id_local,
                                first_st_local.get('node_id') if first_st_local else None,
                                ssh_conn)
                        except Exception:
                            try:
                                ssh_conn.close()
                            except Exception:
                                pass

                    # 启动后台采集线程
                    _collect_thread = threading.Thread(
                        target=_background_collect,
                        args=(node_subtasks, ssh, _file_cache, fio_version, merged_label,
                              task_id, task_dir, effective_runtime, devices, first_st, self._log),
                        name=f'collect_{task_id}_{merged_label}',
                        daemon=True)
                    _collect_thread.start()
                    self._log(task_id, f'[采集] 后台采集线程已启动（不阻塞下一组）')

                else:
                    # FIO 2.x legacy mode（多设备合并场景不支持 2.x，回退到逐个执行）
                    self._log(task_id, f'[WARNING] 合并组 [{merged_label}]: FIO 2.x 不支持多设备合并，回退逐个执行')
                    self._ssh_pool_checkin(task_id, node_id, ssh)
                    for st in node_subtasks:
                        run_single_subtask(st)

            except Exception as e:
                self._log(task_id, f'[错误] 合并组 [{merged_label}] @ {device_display} 崩溃: {str(e)[:500]}')

                # 标记所有子任务为 failed
                for st in node_subtasks:
                    TaskNodeModel.update_status(st['id'], 'failed')

                # 释放所有设备锁 + 清理
                _err_ssh = ssh if 'ssh' in locals() else None
                for _st in node_subtasks:
                    self._release_locks_and_cleanup(
                        task_id, dlm, _st['node_id'],
                        [_st.get('device', '').strip()],
                        _err_ssh, _st, 'failed', cleanup=False, close_ssh=False)

                # 崩溃前先尝试采集已有数据（远端文件还在）
                if _err_ssh:
                    try:
                        for _st in node_subtasks:
                            _subtask_id = _st['id']
                            _task_dir = f'/tmp/fio_platform/task_{task_id}'
                            _subtask_dir = f'{_task_dir}/subtask_{_subtask_id}'
                            self._log(task_id, f'[{label}] 崩溃采集: subtask {_subtask_id}')
                            try:
                                collected, sample_count, status = self._collect_stopped_data(
                                    task_id, _st, _subtask_id, _subtask_dir,
                                    None, None,
                                    reason_label=f'{label}崩溃采集',
                                    reason_text='crashed',
                                    mark_no_data_cancelled=False)
                                self._log(task_id, f'[{label}] 崩溃采集完成: {sample_count} samples, status={status}')
                            except Exception as ce:
                                self._log(task_id, f'[{label}] 崩溃采集失败: {str(ce)[:200]}')
                    except Exception as e:
                        logger.warning(f'[orchestrator] crash collect: {str(e)[:80]}')

                # 清理远端文件（统一用同一个 ssh）
                if _err_ssh:
                    try:
                        for _st in node_subtasks:
                            self._cleanup_remote_files(_err_ssh, _st, 'failed')
                    except Exception as e:
                        logger.warning(f'[orchestrator] remote file cleanup: {str(e)[:80]}')
                    try:
                        self._ssh_pool_checkin(task_id, node_id, _err_ssh)
                    except Exception as e:
                        logger.warning(f'[orchestrator] SSH checkin: {str(e)[:80]}')

                with self._lock:
                    errors.append(f'{merged_label}@{device_display}: {str(e)}')

        # 按 node_id 分组启动线程
        node_group_list = list(node_groups.values())
        for i, ng in enumerate(node_group_list):
            t = threading.Thread(target=run_merged_node_subtasks, args=(ng,),
                                 name=f'task-{task_id}-node-{ng[0]["node_id"]}')
            threads.append(t)
            _register_thread(task_id, t)
            t.start()
            if i < len(node_group_list) - 1:
                time.sleep(3)

        # Join with timeout — 方案A：动态 max_wait，按 numjobs × device_count 增加 flush 余量
        base_max = max(st.get('runtime', 0) or st.get('scenario_runtime', 0) or 60 for st in group)
        _device_count = len(group) if group else 1
        _numjobs = max((st.get('numjobs', 1) or 1) for st in group) if group else 1
        _flush_overhead = _device_count * _numjobs * 10  # 每个 job flush 约 10s
        if base_max <= 300:
            max_wait = self.MAX_POLL_WAIT_BASE + _flush_overhead
        else:
            max_wait = base_max + self.MAX_POLL_WAIT_MARGIN + _flush_overhead
        for t in threads:
            t.join(timeout=max_wait)

        # Check if any threads are still alive (timed out)
        for i, t in enumerate(threads):
            _unregister_thread(task_id, t)
            if t.is_alive():
                ng = node_group_list[i]
                ng_label = f'node_{ng[0]["node_id"]}'
                errors.append(f'{ng_label}: 线程超时 ({max_wait}s)')
                # 强制杀死超时线程，防止僵尸线程继续打印日志
                import ctypes
                tid = t.ident
                if tid:
                    try:
                        res = ctypes.pythonapi.PyThreadState_SetAsyncExc(
                            ctypes.c_long(tid), ctypes.py_object(SystemExit))
                        if res > 1:
                            ctypes.pythonapi.PyThreadState_SetAsyncExc(
                                ctypes.c_long(tid), ctypes.c_long(0))
                    except Exception as e:
                        logger.warning(f'[orchestrator] kill_task_threads: {str(e)[:80]}')

        # 超时线程可能持有 self._lock，释放锁防止死锁
        if self._lock.locked():
            try:
                self._lock.release()
            except RuntimeError:
                pass  # 锁不属于当前线程，忽略

        if errors:
            raise Exception(f'子任务执行错误: {"; ".join(errors)}')

        return results


    def _collect_and_save_merged(self, job_idx, st, ssh_conn, file_cache, fio_version,
                                  json_text, per_device_summaries, task_id, task_dir,
                                  effective_runtime, devices, log_func):
        """单个子任务的采集+解析+入库（合并模式，从 tar 缓存读取，0 次 SSH）"""
        from services.fio.v3_parser import FioV3Parser
        from services.fio.v3_collector import FioV3Collector
        job_num = job_idx + 1
        single_device = devices[job_idx]
        st_subtask_dir = f'{task_dir}/subtask_{st["id"]}'

        # 从 tar 缓存读取 log 文件
        iops_content = file_cache.get('fio_log_iops.1.log')
        clat_content = file_cache.get('fio_log_clat.1.log')
        bw_content = file_cache.get('fio_log_bw.1.log')
        hist_content = file_cache.get('fio_log_clat_hist.1.log')

        if iops_content and clat_content and bw_content:
            parser = FioV3Parser()
            iops_data = parser.parse_iops_log(iops_content)
            clat_data = parser.parse_clat_log(clat_content)
            bw_data = parser.parse_bw_log(bw_content)
            hist_data = parser.parse_hist_log(hist_content) if hist_content else {}

            merged = parser.merge_logs(iops_data, clat_data, bw_data, hist_data)
            summary = FioV3Parser.parse_json_summary(
                json_text, single_device, per_device_summaries) if json_text else {}
            quality_info = {
                'intersection_coverage': 100.0 if merged else 0.0,
                'has_all_logs': True,
                'histogram_available': bool(hist_data),
                'histogram_parse_error': None,
            }
            parser_version = 'fio_v3_log'
            fidelity = {'status': 'skip', 'checked_points': 0}
            v3_result = {
                'samples': merged,
                'summary': summary,
                'parser_version': parser_version,
                'quality': quality_info,
                'fidelity': fidelity,
            }
        else:
            # fallback：tar 缓存缺失，走原有 SSH 采集路径
            preloaded = {
                '_fio_version': f'{fio_version[0]}.{fio_version[1]}',
                '_ls_output': '\n'.join(sorted(file_cache.keys())),
            }
            if 'fio_json.txt' in file_cache:
                preloaded['fio_json.txt'] = file_cache['fio_json.txt']
            if 'manifest.json' in file_cache:
                preloaded['manifest.json'] = file_cache['manifest.json']

            v3_result = None
            collect_error = None
            for attempt in range(self.COLLECT_RETRY_COUNT):
                try:
                    v3_result = FioV3Collector().collect(
                        ssh_conn, st_subtask_dir, effective_runtime,
                        preloaded_files=preloaded if preloaded else None)
                    break
                except Exception as e:
                    collect_error = str(e)
                    log_func(task_id, f'[采集重试] 合并组 job{job_num} ST{st["id"]} 第 {attempt+1}/{self.COLLECT_RETRY_COUNT} 次失败: {collect_error[:100]}')
                    if attempt < self.COLLECT_RETRY_COUNT - 1:
                        delay = self.SSH_RETRY_DELAYS[min(attempt, len(self.SSH_RETRY_DELAYS) - 1)]
                        time.sleep(delay)
            if v3_result is None:
                raise Exception(f'5 次重试均失败: {collect_error}')

        parsed_samples = v3_result['samples']
        summary = v3_result['summary']
        parser_version = v3_result['parser_version']
        quality_info = v3_result['quality']
        fidelity = v3_result.get('fidelity', {})

        log_func(task_id, f'合并组 job{job_num} ST{st["id"]}: {len(parsed_samples)} samples, parser={parser_version}')
        hist_status = 'ok' if quality_info.get('histogram_available') else 'N/A'
        if quality_info.get('histogram_parse_error'):
            hist_status = f'FAIL: {quality_info["histogram_parse_error"]}'
        log_func(task_id, f'Quality: coverage={quality_info["intersection_coverage"]:.1f}%, has_all_logs={quality_info["has_all_logs"]}, histogram={hist_status}')

        if fidelity.get('status') == 'fail':
            log_func(task_id, f'[fidelity FAIL] ST{st["id"]}: {fidelity["details"][:3]}')
        else:
            log_func(task_id, f'[fidelity PASS] ST{st["id"]}: {fidelity["checked_points"]} points checked')

        # Save FIO output
        fio_output_path = _save_fio_output(st['id'], json_text)

        # 使用 per_device_summaries（如果可用）
        if single_device in per_device_summaries:
            sub_summary = per_device_summaries[single_device]
        else:
            sub_summary = summary

        # v3 timestamp 计算
        if st.get('fio_started_at'):
            try:
                start_ts = datetime.strptime(st['fio_started_at'], '%Y-%m-%d %H:%M:%S')
            except (ValueError, TypeError):
                start_ts = datetime.now()
        elif st.get('started_at'):
            try:
                start_ts = datetime.strptime(st['started_at'], '%Y-%m-%d %H:%M:%S')
            except (ValueError, TypeError):
                start_ts = datetime.now()
        else:
            start_ts = datetime.now()

        # 秒级数据入库
        if parsed_samples:
            if not st['id'] or st['id'] <= 0:
                log_func(task_id, f'[错误] sub_task_id 无效: {st["id"]}，跳过采样存储')
            else:
                self._save_v3_samples_to_db(
                    task_id, st, parsed_samples,
                    start_ts, single_device)

        # Update sub-task status
        fio_version_str = f'{fio_version[0]}.{fio_version[1]}'
        TaskNodeModel.update_status(st['id'], 'completed',
            iops=sub_summary.get('iops', 0),
            bw=sub_summary.get('bw', 0),
            lat_avg=sub_summary.get('lat_avg', 0),
            lat_99=sub_summary.get('lat_p99', 0),
            lat_999=sub_summary.get('lat_p999', 0),
            lat_9999=sub_summary.get('lat_p9999', 0),
            lat_max=sub_summary.get('lat_max', 0),
            iops_read=sub_summary.get('iops_read', 0),
            iops_write=sub_summary.get('iops_write', 0),
            bw_read=sub_summary.get('bw_read', 0),
            bw_write=sub_summary.get('bw_write', 0),
            read_lat=sub_summary.get('lat_avg_read', 0),
            write_lat=sub_summary.get('lat_avg_write', 0),
            fio_version=fio_version_str,
            fio_output=f'file://{fio_output_path}',
            finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))

        # Quality check
        self._run_quality_gates(
            task_id, st, sub_summary, fidelity,
            parser_version, fio_version)

        # 写入 results 列表（后台线程中 results 为 None，跳过即可）
        # results 聚合由主线程在所有组完成后统一从 DB 读取


    def _poll_until_done(self, ssh, task_id, subtask_label, device_display,
                         done_file, rc_file, log_file, stderr_file, status_file,
                         jobfile_path, fio_version, effective_runtime,
                         job_subtask_map, is_merged=False, node_subtasks=None,
                         primary_subtask_dir=None, subtask_dir=None,
                         devices=None, dlm=None, st=None, task_dir=None):
        """轮询等待 FIO 完成（统一单设备/合并设备轮询逻辑）

        Returns:
            tuple: (fio_rc, waited, job_subtask_map, last_status_offset)
            或在暂停/取消时直接 return None（调用方应直接 return）

        Raises:
            Exception: FIO 失败或超时
        """
        self._log(task_id, f'[iostat] _poll_until_done called: st={st is not None}, hasattr={hasattr(self, "_iostat_collectors")}, collectors={getattr(self, "_iostat_collectors", "N/A")}')
        # max_wait 计算 — 方案A：动态 max_wait，按 numjobs × device_count 增加 flush 余量
        _device_count = len(devices) if devices else 1
        _numjobs = (st.get('numjobs', 1) or 1) if st else 1
        _flush_overhead = _device_count * _numjobs * 10
        if effective_runtime <= 300:
            max_wait = self.MAX_POLL_WAIT_BASE + _flush_overhead
        else:
            max_wait = effective_runtime + self.MAX_POLL_WAIT_MARGIN + _flush_overhead
        # 短任务（≤120s）使用更快的轮询间隔，增加增量采集次数
        # poll_interval 5→2（2026-11-24 性能取证：完成检测延迟是子任务开销大头之一，
        # done check 已是轻量单命令，2s 间隔实测单次 ~0.3s）
        if effective_runtime <= 120:
            poll_interval = 2
            incremental_interval = 10
            done_poll_interval = 2  # done 检查用更快的轻量轮询
        elif effective_runtime <= 3600:
            poll_interval = self.POLL_INTERVAL  # 30s
            incremental_interval = self.INCREMENTAL_INTERVAL  # 30s
            done_poll_interval = 3
        else:
            # 长任务（>1h）降低轮询频率到 60s
            poll_interval = 60
            incremental_interval = 60
            done_poll_interval = 5
        waited = 0

        last_status_offset = 0
        last_incremental = 0
        last_done_check = 0  # 上次 done 检查的 waited 值

        # FIO log 增量采集的 offset（按 job_num 分组）
        fio_log_offsets = {}  # {job_num: {iops: 0, bw: 0, clat: 0}}

        # 无数据超时检测：连续 N 次增量采集无新数据，判定 FIO 可能 hang
        no_data_count = 0
        NO_DATA_THRESHOLD = 6  # 6 次 × 30s = 180 秒无新数据

        # 设备锁续租参数
        # TTL 动态计算：max(300, runtime + 600)，确保 TTL > runtime + 采集开销
        last_renew = 0
        RENEW_INTERVAL = 30
        LOCK_TTL = max(300, effective_runtime + 600)  # 至少 300s，长任务 = runtime + 600s

        # 前缀标签：单设备用 '子任务'，合并用 '合并组'
        prefix = '合并组' if is_merged else '子任务'
        # 单设备日志中用 device 变量，合并用 device_display
        device_for_log = device_display if is_merged else (devices[0] if devices else device_display)

        # iostat 已由 runner.sh 内嵌启动，平台只需初始化 collector 的读取状态
        _iostat_initialized = False

        # 轮询防重叠锁：上一轮 SSH 命令未完成时跳过本轮
        _poll_lock = threading.Lock()
        _polling = False

        while waited < max_wait:
            # 进程内 Event 替代 time.sleep：暂停/取消信号毫秒级响应
            # pause_event.wait(timeout) 在被 set 时立即返回 True，否则等超时后返回 False

            # 防重叠：上一轮 poll 未完成则跳过，不允许叠加
            if not _poll_lock.acquire(blocking=False):
                logger.debug(f'[poll] {prefix} [{subtask_label}] 上一轮未完成，跳过本轮')
                token = get_token(task_id)
                token.pause_event.wait(timeout=poll_interval)
                waited += poll_interval
                continue
            _polling = True

            # 初始化 iostat collector 读取状态（runner.sh 已启动 iostat，无需单独启动）
            if not _iostat_initialized and hasattr(self, '_iostat_collectors') and self._iostat_collectors and st:
                _iostat_initialized = True
                _ic = self._iostat_collectors.get(st.get('node_id'))
                if _ic:
                    _iostat_dir = task_dir or (subtask_dir.rsplit('/', 1)[0] if subtask_dir else f'/tmp/fio_platform/task_{task_id}')
                    _iostat_log = f'{_iostat_dir}/iostat.log'
                    _ic._iostat_log_path = _iostat_log
                    _ic._iostat_read_offset = 0
                    _ic._iostat_buf = ''
                    _ic._iostat_second = 0
                    _ic._task_start_ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    _ic._start_time = datetime.now()
                    self._log(task_id, f'[iostat] collector 已初始化（runner.sh 内嵌 iostat），log={_iostat_log}')

            token = get_token(task_id)
            if token.pause_event.wait(timeout=poll_interval):
                # pause_event 被 set —— 用户请求暂停
                # 先 SIGTERM FIO，然后立即 kill 当前线程（不等 SSH 采集）
                # 因为 SSH 命令可能卡死，等采集完成会导致线程泄漏
                self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: 检测到暂停信号，SIGTERM FIO 并终止线程')
                try:
                    ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
                except Exception:
                    pass
                # 释放设备锁
                if dlm is not None:
                    if is_merged and node_subtasks:
                        for _st in node_subtasks:
                            d = _st.get('device', '').strip()
                            if d:
                                try:
                                    dlm.release(_st['node_id'], d, task_id)
                                except Exception:
                                    pass
                    elif not is_merged and devices:
                        for d in devices:
                            try:
                                dlm.release(st['node_id'], d, task_id)
                            except Exception:
                                pass
                try:
                    ssh.close()
                except Exception:
                    pass
                # 采集交由 pause 方法的 fallback 采集处理，线程直接退出
                return None
            token.cancel_event.wait(timeout=0)  # 非阻塞检查 cancel（清除内部标志）
            waited += poll_interval

            # === 设备锁续租（放在 SSH 命令之前，确保不受 SSH 卡死影响）===
            if waited - last_renew >= RENEW_INTERVAL:
                last_renew = waited
                if dlm is not None:
                    renew_devices = []
                    if is_merged and node_subtasks:
                        for _st in node_subtasks:
                            d = _st.get('device', '').strip()
                            if d:
                                renew_devices.append((_st['node_id'], d))
                    elif not is_merged:
                        for jsm in job_subtask_map:
                            renew_devices.append((jsm.get('node_id', 0), device_display))

                    for rn_node_id, rn_device in renew_devices:
                        if not dlm.renew(rn_node_id, rn_device, task_id, ttl_sec=LOCK_TTL):
                            # 续租失败时重试 3 次，每次间隔 5 秒（覆盖 SSH 断连恢复窗口）
                            _renew_ok = False
                            for _retry in range(3):
                                import time as _time
                                _time.sleep(5)
                                if dlm.renew(rn_node_id, rn_device, task_id, ttl_sec=LOCK_TTL):
                                    _renew_ok = True
                                    self._log(task_id, f'[设备锁] 续租重试第{_retry+1}次成功: {rn_device}@node_{rn_node_id}')
                                    break
                            if not _renew_ok:
                                self._log(task_id, f'[设备锁] 续租失败(重试3次)，锁可能已被抢占: {rn_device}@node_{rn_node_id}')
                                try:
                                    ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
                                except Exception:
                                    pass
                                raise Exception(f'设备锁续租失败（{rn_device}@node_{rn_node_id}），任务主动中止以避免数据竞争')
            # === 设备锁续租结束 ===
            if waited > 0 and waited % 60 == 0:
                self._log(task_id, f'{prefix} [{subtask_label}] @ {device_for_log} 运行中... {waited}秒 (max_wait={max_wait}s)' if not is_merged else f'{prefix} [{subtask_label}] @ {device_display} 运行中... {waited}秒')
            try:
                _ts = TaskModel.get_status_by_id(task_id)
                if _ts in TASK_CANCEL_STATES:
                    self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: 检测到任务状态 {_ts}，终止轮询')
                    ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
                    time.sleep(5)
                    raise Exception(f'任务被用户停止（状态: {_ts}）')
                elif _ts in ('pausing', 'paused'):
                    self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: 检测到任务暂停（{_ts}），SIGTERM FIO 并采集数据')
                    try:
                        ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
                    except Exception as kill_err:
                        self._log(task_id, f'{prefix} [{subtask_label}]: SIGTERM FIO 失败: {kill_err}')
                    self._log(task_id, f'[暂停] 等待 5 秒让 FIO flush 日志...')
                    time.sleep(5)

                    if is_merged:
                        # 合并设备：为每个子任务创建 symlink + 采集
                        for _st in node_subtasks:
                            st_subtask_dir = f'{task_dir}/subtask_{_st["id"]}'
                            job_idx = node_subtasks.index(_st)
                            job_num = job_idx + 1
                            symlink_cmds = [
                                f'ln -sf {primary_subtask_dir}/fio_log_iops.{job_num}.log {st_subtask_dir}/fio_log_iops.1.log 2>/dev/null || true',
                                f'ln -sf {primary_subtask_dir}/fio_log_clat.{job_num}.log {st_subtask_dir}/fio_log_clat.1.log 2>/dev/null || true',
                                f'ln -sf {primary_subtask_dir}/fio_log_bw.{job_num}.log {st_subtask_dir}/fio_log_bw.1.log 2>/dev/null || true',
                                f'ln -sf {primary_subtask_dir}/fio_log_clat_hist.{job_num}.log {st_subtask_dir}/fio_log_clat_hist.1.log 2>/dev/null || true',
                                f'ln -sf {primary_subtask_dir}/manifest.json {st_subtask_dir}/manifest.json 2>/dev/null || true',
                                f'cp -f {primary_subtask_dir}/fio_json.txt {st_subtask_dir}/fio_json.txt 2>/dev/null || true',
                            ]
                            for cmd in symlink_cmds:
                                try:
                                    ssh.run_command(cmd, timeout=10)
                                except Exception as e:
                                    logger.warning(f'[orchestrator] _poll_until_done: {str(e)[:80]}')
                            ok, cnt, msg = self._collect_paused_data(task_id, ssh, _st['id'], st_subtask_dir)
                            self._log(task_id, f'[暂停采集] subtask {_st["id"]}: {msg}')
                        for _st in node_subtasks:
                            single_device = _st.get('device', '').strip()
                            try:
                                dlm.release(_st['node_id'], single_device, task_id)
                            except Exception as e:
                                logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                    else:
                        # 单设备：直接采集 1 个 subtask
                        ok, cnt, msg = self._collect_paused_data(task_id, ssh, st['id'], subtask_dir)
                        self._log(task_id, f'[暂停采集] subtask {st["id"]}: {msg}')
                        for single_device in devices:
                            try:
                                dlm.release(st['node_id'], single_device, task_id)
                            except Exception as e:
                                logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                    try:
                        ssh.close()
                    except Exception as e:
                        logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')
                    return None
            except Exception as _e:
                if '任务被用户停止' in str(_e):
                    raise
                self._log(task_id, f'检查任务状态异常（继续轮询）: {_e}')
            try:
                # done 检查用 exec_command（复用 shell channel，不打开新 session）
                if waited - last_done_check >= done_poll_interval:
                    last_done_check = waited
                    _combined_cmd = f'test -f {done_file} && echo DONE || echo WAIT'
                    try:
                        _, out = ssh.exec_command(_combined_cmd, timeout=5)
                    except Exception:
                        # fallback: run_command
                        try:
                            _, out = ssh.run_command(_combined_cmd, timeout=5)
                        except Exception:
                            out = 'WAIT'
                else:
                    out = 'WAIT'
            except Exception as _poll_err:
                _poll_fail_count = getattr(self, '_poll_fail_count', 0) + 1
                self._poll_fail_count = _poll_fail_count
                _backoff = min(60, 5 * (2 ** min(_poll_fail_count - 1, 4)))  # 5,10,20,40,60s
                # 记录异常原文和通道数
                _channel_count = 0
                try:
                    _transport = ssh.client.get_transport() if hasattr(ssh, 'client') and ssh.client else None
                    if _transport:
                        _channel_count = len(_transport.channels) if hasattr(_transport, 'channels') else -1
                except Exception:
                    _channel_count = -2
                self._log(task_id, f'{prefix} [{subtask_label}] 轮询失败({_poll_fail_count}次, 退避{_backoff}s, channels={_channel_count}): {repr(_poll_err)[:200]}')
                out = 'WAIT'
                # SSH 断连时尝试重建连接（指数退避）
                token = get_token(task_id)
                token.pause_event.wait(timeout=_backoff)
                waited += _backoff
                try:
                    ssh.close()
                except Exception:
                    pass
                try:
                    ssh = self._connect_with_retry(st, task_id=task_id, label='[SSH重连]')
                    if ssh and ssh.test_connection():
                        self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: SSH 重连成功，继续轮询')
                        self._poll_fail_count = 0
                except Exception as reconnect_err:
                    self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: SSH 重连失败: {str(reconnect_err)[:80]}')
                # 持续失败 10 次才告警（约 5+10+20+40+60+60+60+60+60+60 = 435s ≈ 7 分钟）
                if _poll_fail_count >= 10:
                    self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: SSH 持续失败 {_poll_fail_count} 次（~7分钟），告警但不终止任务')
                    # 不 raise，继续重试

            # === 增量采集（status_interval.log JSON 解析模式）===
            if fio_version >= (3, 0) and job_subtask_map and waited - last_incremental >= incremental_interval:
                last_incremental = waited
                try:
                    prev_offset = last_status_offset
                    last_status_offset, job_subtask_map = self._collect_incremental_status_interval(
                        task_id=task_id, ssh=ssh,
                        status_interval_log_path=status_file,
                        last_status_offset=last_status_offset,
                        job_subtask_map=job_subtask_map
                    )
                    # 无数据检测：offset 没变说明没读到新数据
                    if last_status_offset == prev_offset:
                        no_data_count += 1
                    else:
                        no_data_count = 0
                    if no_data_count >= NO_DATA_THRESHOLD:
                        # 无数据可能是 SSH 断连导致，先尝试重建 SSH 连接
                        self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: 连续 {no_data_count} 次无新数据，尝试重建 SSH 连接...')
                        try:
                            ssh.close()
                        except Exception:
                            pass
                        try:
                            ssh = self._connect_with_retry(st, task_id=task_id, label='[SSH重连]')
                            if ssh and ssh.test_connection():
                                self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: SSH 重连成功，继续轮询')
                                no_data_count = 0
                                if _polling:
                                    _poll_lock.release()
                                    _polling = False
                                continue
                        except Exception as reconnect_err:
                            self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: SSH 重连失败: {str(reconnect_err)[:80]}')
                        # SSH 重连也失败，判定 FIO 可能 hang
                        self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: 连续 {no_data_count} 次无新数据（{no_data_count * incremental_interval}秒），SSH 重连失败，判定 FIO 可能 hang，主动终止')
                        try:
                            ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
                        except Exception:
                            pass
                        time.sleep(5)
                        raise Exception(f'FIO 可能 hang（连续 {no_data_count * incremental_interval} 秒无新数据），已主动终止')
                except Exception as _e:
                    if 'FIO 可能 hang' in str(_e):
                        raise
                    self._log(task_id, f'[增量采集] {prefix} [{subtask_label}] 失败(不影响执行): {str(_e)[:80]}')

            # === iostat 日志增量读取（复用 FIO 的 SSH 连接）===
            if hasattr(self, '_iostat_collectors') and self._iostat_collectors and st:
                _iostat_node_id = st.get('node_id')
                ic = self._iostat_collectors.get(_iostat_node_id)
                if _iostat_node_id and ic and ic._iostat_log_path:
                    try:
                        ic.read_and_parse_incremental(ssh)
                    except Exception as _e:
                        self._log(task_id, f'[iostat] 增量读取失败: {str(_e)[:80]}')
                elif _iostat_node_id and ic:
                    self._log(task_id, f'[iostat] skip read: node_id={_iostat_node_id}, ic_id={id(ic)}, log_path={ic._iostat_log_path}, _iostat_started={_iostat_started}')
                else:
                    self._log(task_id, f'[iostat] skip read: node_id={_iostat_node_id}, ic={ic is not None}')
            # === iostat 增量读取结束 ===

            if 'DONE' in out:
                try:
                    rc_text = ssh.read_file(rc_file, max_size=1024).strip()
                except Exception:
                    rc_text = ''
                if rc_text and re.fullmatch(r'-?\d+', rc_text):
                    fio_rc = int(rc_text)
                    if fio_rc < -1 or fio_rc > 255:
                        fio_rc = -1
                else:
                    fio_rc = -1
                # 保存退出码到数据库
                if is_merged:
                    for _st in node_subtasks:
                        TaskNodeModel.update_exit_code(_st['id'], fio_rc)
                else:
                    TaskNodeModel.update_exit_code(st['id'], fio_rc)
                if fio_rc != 0:
                    # 检查是否为暂停导致
                    _current_status = TaskModel.get_status_by_id(task_id)
                    if _current_status in ('pausing', 'paused'):
                        self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display}: FIO 退出(rc={fio_rc})，任务正在暂停，采集数据')
                        if is_merged:
                            for _st in node_subtasks:
                                st_subtask_dir = f'{task_dir}/subtask_{_st["id"]}'
                                job_idx = node_subtasks.index(_st)
                                job_num = job_idx + 1
                                symlink_cmds = [
                                    f'ln -sf {primary_subtask_dir}/fio_log_iops.{job_num}.log {st_subtask_dir}/fio_log_iops.1.log 2>/dev/null || true',
                                    f'ln -sf {primary_subtask_dir}/fio_log_clat.{job_num}.log {st_subtask_dir}/fio_log_clat.1.log 2>/dev/null || true',
                                    f'ln -sf {primary_subtask_dir}/fio_log_bw.{job_num}.log {st_subtask_dir}/fio_log_bw.1.log 2>/dev/null || true',
                                    f'ln -sf {primary_subtask_dir}/fio_log_clat_hist.{job_num}.log {st_subtask_dir}/fio_log_clat_hist.1.log 2>/dev/null || true',
                                    f'ln -sf {primary_subtask_dir}/manifest.json {st_subtask_dir}/manifest.json 2>/dev/null || true',
                                    f'cp -f {primary_subtask_dir}/fio_json.txt {st_subtask_dir}/fio_json.txt 2>/dev/null || true',
                                ]
                                for cmd in symlink_cmds:
                                    try:
                                        ssh.run_command(cmd, timeout=10)
                                    except Exception as e:
                                        logger.warning(f'[orchestrator] _poll_until_done: {str(e)[:80]}')
                                ok, cnt, msg = self._collect_paused_data(task_id, ssh, _st['id'], st_subtask_dir)
                                self._log(task_id, f'[暂停采集] subtask {_st["id"]}: {msg}')
                            for _st in node_subtasks:
                                single_device = _st.get('device', '').strip()
                                try:
                                    dlm.release(_st['node_id'], single_device, task_id)
                                except Exception as e:
                                    logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                        else:
                            ok, cnt, msg = self._collect_paused_data(task_id, ssh, st['id'], subtask_dir)
                            self._log(task_id, f'[暂停采集] subtask {st["id"]}: {msg}')
                            for single_device in devices:
                                try:
                                    dlm.release(st['node_id'], single_device, task_id)
                                except Exception as e:
                                    logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')
                        try:
                            ssh.close()
                        except Exception as e:
                            logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')
                        return None
                    try:
                        fio_log = ssh.read_file(log_file, max_size=1*1024*1024)
                    except Exception:
                        fio_log = ''
                    try:
                        fio_stderr = ssh.read_file(stderr_file, max_size=1*1024*1024)
                    except Exception:
                        fio_stderr = ''
                    raise Exception(f'FIO 失败(rc={fio_rc}): {fio_log[:300]} | stderr: {fio_stderr[:500]}')
                self._log(task_id, f'{prefix} [{subtask_label}] @ {device_display} 执行完成 (耗时约 {waited} 秒)')
                break
            else:
                if waited % 30 == 0:
                    self._log(task_id, f'{prefix} [{subtask_label}] @ {device_for_log} 运行中... {waited}秒')
            # 释放轮询锁，允许下一轮进入
            if _polling:
                _poll_lock.release()
                _polling = False
        else:
            ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
            time.sleep(5)
            if is_merged:
                raise Exception(f'FIO 执行超时 (已等待{max_wait}秒)')
            else:
                runtime = effective_runtime
                raise Exception(f'FIO 执行超时 (已等待{max_wait}秒, runtime={runtime}秒)')

        return (fio_rc, waited, job_subtask_map, last_status_offset)


    def _run_precondition(self, task_id, device, scenario, ssh, subtask_dir=None):
        """
        预写满盘阶段

        继承 scenario 的 IO 参数（iodepth/numjobs/size/direct/ioengine/offset/extra_opts），
        同时支持 time_based + runtime 限制，避免无限写满整盘。

        - precondition_bs 优先于 scenario bs（预写通常用大块）
        - precondition_passes 控制预写轮数
        - precondition 控制预写模式（1=write, 2=randwrite）
        - time_based=1 + runtime>0 时，precondition 也会按 runtime 停止
        - time_based=0 时，保持 size 驱动行为（写满 size 为止）

        Args:
            task_id: 任务ID
            device: 设备路径
            scenario: 场景配置（含 precondition, precondition_bs, precondition_passes,
                     以及 iodepth/numjobs/size/direct/ioengine/offset/runtime/time_based/extra_opts）
            ssh: SSH连接实例
            subtask_dir: 子任务目录路径（新模式下使用）
        """
        precondition = int(scenario.get('precondition', 0) or 0)
        if precondition == 0:
            return

        # 每个场景+设备只预写一次（避免同一场景的多个 IO 模型重复预写）
        scenario_id = scenario.get('scenario_id', 0) or 0
        precond_key = (task_id, scenario_id, device)
        if not hasattr(self, '_precondition_done'):
            self._precondition_done = set()
        if precond_key in self._precondition_done:
            return
        self._precondition_done.add(precond_key)

        pc_rw = 'write' if precondition == 1 else 'randwrite'
        pc_passes = int(scenario.get('precondition_passes', 1) or 1)

        # 预写使用固定参数：32k 块、128 队列深度、写满整盘、不设 runtime 限制
        # 不从 scenario 继承 bs/iodepth/runtime/time_based（这些是矩阵展开后的单值，不适合预写）
        pc_bs = '32k'
        pc_iodepth = 128
        pc_numjobs = 1
        pc_size = '100%'
        pc_direct = 1
        pc_ioengine = scenario.get('ioengine', 'libaio') or 'libaio'
        pc_offset = scenario.get('offset') or ''
        pc_extra_opts = scenario.get('extra_opts') or ''

        # 预写不设 runtime 限制，写满整盘为止
        pc_time_based = 0
        pc_runtime = 0

        # rwmixread（仅 randrw/rw/readwrite 生效）
        pc_rwmixread = None
        if pc_rw in ('randrw', 'rw', 'readwrite'):
            pc_rwmixread = scenario.get('rwmixread', 70) or 70

        self._log(task_id, f'[预写] {device}: {pc_rw} bs={pc_bs} iodepth={pc_iodepth} '
                           f'numjobs={pc_numjobs} size={pc_size} direct={pc_direct} '
                           f'ioengine={pc_ioengine} passes={pc_passes} 开始...')

        # 预写写满整盘，SSH 超时设为 7200 秒（2 小时）
        ssh_timeout = 7200

        for p in range(pc_passes):
            if pc_passes > 1:
                self._log(task_id, f'[预写] {device}: 第 {p+1}/{pc_passes} 轮')

            # 构建 precondition jobfile（继承 scenario 参数）
            jobfile_lines = [
                '[precondition]',
                f'filename={device}',
                f'rw={pc_rw}',
                f'bs={pc_bs}',
                f'iodepth={pc_iodepth}',
                f'numjobs={pc_numjobs}',
                f'direct={pc_direct}',
                f'size={pc_size}',
                f'ioengine={pc_ioengine}',
            ]

            # offset（如果 scenario 配置了）
            if pc_offset:
                jobfile_lines.append(f'offset={pc_offset}')

            # rwmixread（仅 randrw/rw/readwrite 生效）
            if pc_rwmixread is not None:
                jobfile_lines.append(f'rwmixread={pc_rwmixread}')

            # time_based + runtime（如果 scenario 启用了）
            if pc_time_based and pc_runtime > 0:
                jobfile_lines.append(f'runtime={pc_runtime}')
                jobfile_lines.append('time_based=1')

            # extra_opts
            if pc_extra_opts:
                for opt in pc_extra_opts.split():
                    clean_opt = opt.lstrip('-')
                    if clean_opt:
                        jobfile_lines.append(clean_opt)

            pc_jobfile = '\n'.join(jobfile_lines) + '\n'

            # 上传并执行预写
            if subtask_dir:
                pc_path = f'{subtask_dir}/precond_p{p}.job'
            else:
                pc_path = f'/tmp/fio_platform/task_{task_id}/precond_p{p}.job'
            encoded = base64.b64encode(pc_jobfile.encode()).decode()
            ssh.run_command(f'echo {encoded} | base64 -d > {pc_path}', timeout=10)

            # 执行预写（使用 run_command 独立 channel，避免 invoke_shell 阻塞）
            fio_bin = scenario.get('fio_path') or '/tmp/fio_platform/fio'
            rc, output = ssh.run_command(f'{fio_bin} {pc_path}', timeout=ssh_timeout)

            if rc == 0:
                self._log(task_id, f'[预写] {device}: 第 {p+1}/{pc_passes} 轮完成')
            else:
                self._log(task_id, f'[预写] {device}: 第 {p+1}/{pc_passes} 轮异常 (rc={rc}), output: {output[:200]}')

            # 清理临时文件
            ssh.run_command(f'rm -f {pc_path}', timeout=10)

        self._log(task_id, f'[预写] {device}: 全部预写完成')


    def _run_warmup(self, task_id, device, scenario, ssh, sub_task_label, subtask_dir=None):
        """
        预热阶段

        Args:
            task_id: 任务ID
            device: 设备路径
            scenario: 场景配置
            ssh: SSH连接实例
            sub_task_label: 子任务标签（用于日志）
            subtask_dir: 子任务目录路径（新模式下使用）
        """
        warmup_rounds = int(scenario.get('warmup_rounds', 0) or 0)
        if warmup_rounds == 0:
            return

        self._log(task_id, f'[预热] {device}: 共 {warmup_rounds} 轮，数据不入库')

        # 生成与正式测试相同的 jobfile
        # NOTE: ioengine is already set by the caller (run_single_subtask/run_merged_node_subtasks)
        jobfile_content = self._generate_jobfile(scenario, [device])

        for w in range(warmup_rounds):
            self._log(task_id, f'[预热] {device}: 第 {w+1}/{warmup_rounds} 轮')

            # 上传 jobfile
            if subtask_dir:
                warmup_path = f'{subtask_dir}/warmup_{w}.job'
            else:
                warmup_path = f'/tmp/fio_platform/task_{task_id}/warmup_{w}.job'
            encoded = base64.b64encode(jobfile_content.encode()).decode()
            ssh.exec_command(f'echo {encoded} | base64 -d > {warmup_path}', timeout=10)

            # 执行预热（不解析结果）
            rc, output = ssh.exec_command(f'fio {warmup_path} && echo WARMUP_DONE', timeout=7200)

            if 'WARMUP_DONE' in output:
                self._log(task_id, f'[预热] {device}: 第 {w+1}/{warmup_rounds} 轮完成')
            else:
                self._log(task_id, f'[预热] {device}: 第 {w+1}/{warmup_rounds} 轮异常 (rc={rc})')

            # 清理临时文件
            ssh.exec_command(f'rm -f {warmup_path}', timeout=10)

        self._log(task_id, f'[预热] {device}: 预热完成，开始正式测试')


    def _collect_stopped_data(self, task_id, st, subtask_id, subtask_dir, conn, cursor,
                              reason_label='采集', reason_text='stopped by user',
                              mark_no_data_cancelled=False):
        """采集已停止子任务的数据（cancel 和 stop_task 共用）。

        Args:
            task_id: 任务 ID
            st: 子任务执行行字典（含 SSH 凭证）
            subtask_id: 子任务 ID
            subtask_dir: 子任务远端目录
            conn: DB 连接
            cursor: DB 游标
            reason_label: 日志标签（如 '取消采集' / '停止采集'）
            reason_text: data_quality_msg 中的原因文本
            mark_no_data_cancelled: True=无数据时标记 cancelled（stop 模式），
                                     False=无数据时不更新状态（cancel 模式）

        Returns:
            (collected: bool, sample_count: int, status: str)
            status: 'stopped' / 'cancelled' / 'no_data' / 'error'
        """
        from services.fio.v3_collector import FioV3Collector
        try:
            collect_ssh = self._build_ssh(st)
            v3_result = FioV3Collector().collect(collect_ssh, subtask_dir, 0)
            if v3_result and v3_result.get('samples') and len(v3_result['samples']) > 0:
                sample_count = len(v3_result['samples'])
                summary = v3_result.get('summary', {})
                parsed_samples = v3_result['samples']
                parser_version = v3_result.get('parser_version', 'fio_v3_log')

                # 写入每秒精确数据到 latency_samples（与正常完成流程一致）
                # 优先使用 started_at 计算时间戳，兜底当前时间
                start_ts = datetime.now()
                if st.get('started_at'):
                    try:
                        start_ts = datetime.strptime(st['started_at'], '%Y-%m-%d %H:%M:%S')
                    except (ValueError, TypeError):
                        pass
                self._save_v3_samples_to_db(
                    task_id, st, parsed_samples, start_ts,
                    st.get('device', ''))

                TaskNodeModel.update_status(subtask_id, 'stopped',
                    iops=summary.get('iops', 0),
                    bw=summary.get('bw', 0),
                    lat_avg=summary.get('lat_avg', 0),
                    lat_99=summary.get('lat_p99', 0),
                    lat_999=summary.get('lat_p999', 0) if 'lat_p999' in summary else (summary.get('lat_999', 0) or 0),
                    lat_9999=summary.get('lat_p9999', 0) if 'lat_p9999' in summary else (summary.get('lat_9999', 0) or 0),
                    lat_max=summary.get('lat_max', 0),
                    iops_read=summary.get('iops_read', 0),
                    iops_write=summary.get('iops_write', 0),
                    bw_read=summary.get('bw_read', 0),
                    bw_write=summary.get('bw_write', 0),
                    read_lat=summary.get('lat_avg_read', 0),
                    write_lat=summary.get('lat_avg_write', 0),
                    fio_version=v3_result.get('fio_version', ''),
                    finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                # parser_version 不在 update_status 的 kwargs 白名单里，单独更新
                TaskNodeModel.update_quality_result(
                    subtask_id, 'partial',
                    f'collected {sample_count} seconds ({reason_text})',
                    parser_version=parser_version)
                suffix = '，标记 stopped' if mark_no_data_cancelled else ''
                self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 采集到 {sample_count} 条样本{suffix}')
                collect_ssh.close()
                return (True, sample_count, 'stopped')
            else:
                if mark_no_data_cancelled:
                    cursor.execute(
                        "UPDATE task_nodes SET status = 'cancelled', data_quality_status = 'fail', "
                        "data_quality_msg = 'collect_failed: no samples', "
                        "finished_at = NOW() WHERE id = ?",
                        (subtask_id,))
                    conn.commit()
                    self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 无样本数据，标记 cancelled')
                collect_ssh.close()
                return (False, 0, 'cancelled' if mark_no_data_cancelled else 'no_data')
        except Exception as e:
            if mark_no_data_cancelled:
                cursor.execute(
                    "UPDATE task_nodes SET status = 'cancelled', data_quality_status = 'fail', "
                    "data_quality_msg = ?, finished_at = NOW() WHERE id = ?",
                    (f'collect_failed: {str(e)[:80]}', subtask_id))
                conn.commit()
                self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 采集异常 {str(e)[:80]}')
            else:
                self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 采集失败 {str(e)[:80]}')
            return (False, 0, 'cancelled' if mark_no_data_cancelled else 'error')


    def _collect_paused_data(self, task_id, ssh, subtask_id, subtask_dir):
        """暂停时采集已运行子任务的数据。

        Args:
            task_id: 任务 ID
            ssh: SSHService 实例（已连接）
            subtask_id: 子任务 ID
            subtask_dir: 子任务远端目录

        Returns:
            (collected: bool, sample_count: int, msg: str)
        """
        from services.fio.v3_collector import FioV3Collector
        try:
            v3_result = FioV3Collector().collect(ssh, subtask_dir, 0)
            if v3_result and v3_result.get('samples') and len(v3_result['samples']) > 0:
                sample_count = len(v3_result['samples'])
                summary = v3_result.get('summary', {})
                parsed_samples = v3_result['samples']
                parser_version = v3_result.get('parser_version', 'fio_v3_log')

                start_ts = datetime.now()
                st = TaskNodeModel.get_by_id(subtask_id) or {}
                if st.get('started_at'):
                    try:
                        start_ts = datetime.strptime(st['started_at'], '%Y-%m-%d %H:%M:%S')
                    except (ValueError, TypeError):
                        pass
                self._save_v3_samples_to_db(
                    task_id, st, parsed_samples, start_ts,
                    st.get('device', ''))

                TaskNodeModel.update_status(subtask_id, 'paused',
                    iops=summary.get('iops', 0),
                    bw=summary.get('bw', 0),
                    lat_avg=summary.get('lat_avg', 0),
                    lat_99=summary.get('lat_p99', 0),
                    lat_999=summary.get('lat_p999', 0) if 'lat_p999' in summary else (summary.get('lat_999', 0) or 0),
                    lat_9999=summary.get('lat_p9999', 0) if 'lat_p9999' in summary else (summary.get('lat_9999', 0) or 0),
                    lat_max=summary.get('lat_max', 0),
                    iops_read=summary.get('iops_read', 0),
                    iops_write=summary.get('iops_write', 0),
                    bw_read=summary.get('bw_read', 0),
                    bw_write=summary.get('bw_write', 0),
                    read_lat=summary.get('lat_avg_read', 0),
                    write_lat=summary.get('lat_avg_write', 0),
                    fio_version=v3_result.get('fio_version', ''),
                    finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                TaskNodeModel.update_quality_result(
                    subtask_id, 'partial',
                    f'collected {sample_count} seconds (paused)',
                    parser_version=parser_version)
                return (True, sample_count, f'采集到 {sample_count} 条样本')
            else:
                TaskNodeModel.update_status(subtask_id, 'paused',
                    finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                return (False, 0, '无样本数据')
        except Exception as e:
            self._log(task_id, f'[暂停采集] subtask {subtask_id}: 采集失败 {str(e)[:80]}')
            TaskNodeModel.update_status(subtask_id, 'paused',
                finished_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            return (False, 0, f'采集失败: {str(e)[:80]}')


    def _generate_jobfile(self, scenario, devices, per_job_reporting=False):
        return generate_jobfile(scenario, devices, per_job_reporting)

    def _format_fio_command(self, jobfile_content, fio_path='fio', extra_flags=''):
        return format_fio_command(jobfile_content, fio_path, extra_flags)

    def _build_runner_script(self, fio_path, jobfile_path, subtask_dir, is_v3,
                             done_file=None, rc_file=None, log_file=None,
                             interval_file=None, json_file=None,
                             stderr_file=None, status_file=None, pid_file=None,
                             iostat_devices=None, iostat_log=None):
        return build_runner_script(fio_path, jobfile_path, subtask_dir, is_v3,
                                   done_file, rc_file, log_file,
                                   interval_file, json_file,
                                   stderr_file, status_file, pid_file,
                                   iostat_devices=iostat_devices, iostat_log=iostat_log)

    def _save_v3_samples_to_db(self, task_id, st, parsed_samples, start_ts, device):
        return save_v3_samples_to_db(task_id, st, parsed_samples, start_ts, device, log_func=self._log)

    def _dual_write_clickhouse(self, task_id, st, ch_rows, sample_conn, label=''):
        return dual_write_clickhouse(task_id, st, ch_rows, sample_conn, label, log_func=self._log)

    def _run_quality_gates(self, task_id, st, sub_summary, fidelity, parser_version, fio_version):
        return run_quality_gates(task_id, st, sub_summary, fidelity, parser_version, fio_version, log_func=self._log)

    def _append_result(self, results, st, device, summary):
        return append_result(results, st, device, summary, lock=self._lock)

    def _release_locks_and_cleanup(self, task_id, dlm, node_id, devices,
                                   ssh, st_or_sts, status='completed',
                                   cleanup=True, close_ssh=True):
        return release_locks_and_cleanup(task_id, dlm, node_id, devices,
                                         ssh, st_or_sts, status, cleanup, close_ssh,
                                         log_func=self._log)

    def _collect_incremental_status_interval(self, task_id, ssh, status_interval_log_path,
                                              last_status_offset, job_subtask_map):
        return self._incremental_collector.collect_incremental_status_interval(
            task_id, ssh, status_interval_log_path, last_status_offset, job_subtask_map)

    @staticmethod
    def _read_status_delta(ssh, log_path, last_offset):
        return IncrementalCollector.read_status_delta(ssh, log_path, last_offset)

    @staticmethod
    def _calc_instant_metrics(job, st_map):
        return IncrementalCollector.calc_instant_metrics(job, st_map)

    def _write_latency_samples(self, task_id, rows):
        return self._incremental_collector.write_latency_samples(task_id, rows)

    def _fill_zero_samples(self, task_id, job_subtask_map, no_data_count, incremental_interval):
        return self._incremental_collector.fill_zero_samples(task_id, job_subtask_map, no_data_count, incremental_interval)

    def _check_data_consistency(self, sub_task_id, task_id):
        from services.task_engine.quality_gate import check_data_consistency
        return check_data_consistency(sub_task_id, task_id, log_func=self._log)

    def _cleanup_remote_files(self, ssh, st, status='completed'):
        from services.task_engine.cleanup_service import cleanup_remote_files
        return cleanup_remote_files(ssh, st, status, log_func=self._log)
