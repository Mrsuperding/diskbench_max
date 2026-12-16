"""LegacyRunner — Legacy v2 路径模块

从 orchestrator.py 拆出的 legacy 执行逻辑：
- _run_legacy → run_legacy
- _pre_check → pre_check
- _run_fio → run_fio
"""
import base64
import re
import time
import threading
from datetime import datetime, timedelta

from services.task_engine.ssh_factory import SSHFactory
from services.task_engine.fio_command import generate_jobfile, format_fio_command, build_runner_script
from services.task_engine.data_persistence import save_v3_samples_to_db, dual_write_clickhouse
from services.task_engine.cleanup_service import release_locks_and_cleanup, cleanup_remote_files, safe_rm_dir
from services.task_engine.utils import _save_fio_output, build_model_label
from services.task_engine.thread_registry import _register_thread, _unregister_thread
from services.task_engine.cancellation import get_token, clear_token

from models.task import TaskModel
from models.task_node import TaskNodeModel
from models.scenario import ScenarioModel
from models.task_scenario import TaskScenarioModel
import config
import logging
from models.database import get_db_connection

logger = logging.getLogger(__name__)


class LegacyRunner:
    """Legacy v2 执行器。"""

    # 轮询常量（executor.py 同名常量对齐；防止子类/调用方未注入时报 AttributeError）
    MAX_POLL_WAIT_BASE = 600
    MAX_POLL_WAIT_MARGIN = 300
    POLL_INTERVAL = 10

    def __init__(self, log_func=None, lock=None):
        self._log = log_func or (lambda task_id, msg: None)
        self._lock = lock or threading.Lock()

    def _connect_with_retry(self, st, task_id=None, label=''):
        return SSHFactory.connect_with_retry(st, max_attempts=5, task_id=task_id, label=label, log_func=self._log)

    @staticmethod
    def _build_ssh(st):
        return SSHFactory.build_ssh(st)

    @staticmethod
    def detect_fio_version(ssh, fio_path='fio'):
        return SSHFactory.detect_fio_version(ssh, fio_path)

    def _run_legacy(self, task_id, conn, cursor):
        """旧模式执行（兼容老任务）"""

        # 加载任务信息
        cursor.execute('''
            SELECT t.*, s.name as scenario_name, s.description as scenario_description,
                   s.bs, s.rw, s.iodepth, s.numjobs, s.runtime,
                   s.extra_opts, s.test_model
            FROM tasks t
            LEFT JOIN scenarios s ON t.scenario_id = s.id
            WHERE t.id = ?
        ''', (task_id,))
        task = dict(cursor.fetchone())

        # 获取任务关联的节点
        cursor.execute('''
            SELECT tn.*, n.name as node_name, n.host, n.port, n.username, n.password,
                   n.auth_type, n.key_file_path, n.key_passphrase,
                   n.need_ssh2nano, n.root_method, n.root_password
            FROM task_nodes tn
            LEFT JOIN nodes n ON tn.node_id = n.id
            WHERE tn.task_id = ?
        ''', (task_id,))
        task_nodes = [dict(row) for row in cursor.fetchall()]

        # 阶段1：前置检查
        TaskModel.update_status(task_id, 'checking')
        self._log(task_id, '开始前置检查')
        self._pre_check(task_nodes, cursor, task_id)

        TaskModel.update_status(task_id, 'running')
        self._log(task_id, '前置检查通过，开始下发 FIO')
        raw_results = self._run_fio(task, task_nodes, task_id)

        # 阶段3：结果入库
        self._log(task_id, f'FIO 执行完成，入库 {len(raw_results)} 条结果')
        for node_id, device, result in raw_results:
            cursor.execute('''
                INSERT INTO results (task_id, node_id, device, sub_task_id, iops, bw, lat_avg, lat_99, lat_999, lat_9999, lat_max, fio_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (task_id, node_id, device, None, result['iops'], result['bw'],
                  result['lat_avg'], result['lat_99'],
                  result.get('lat_999', 0), result.get('lat_9999', 0), result.get('lat_max', 0),
                  result.get('fio_json', '')))
        conn.commit()

        # 阶段4：清理决策与执行（唯一收口在 task 级 orchestrator）
        self._finalize_task_cleanup_legacy(task_id, task_nodes, [], raw_results)

        # 阶段5：汇总
        summary = self._aggregate(raw_results, task['test_model'])
        self._log(task_id, f'汇总完成: IOPS={summary["total_iops"]} BW={summary["total_bw"]} Lat={summary["avg_lat"]}')
        cursor.execute('''
            UPDATE tasks SET total_iops = ?, total_bw = ?, avg_lat = ?, avg_lat_99 = ?,
                             avg_lat_999 = ?, avg_lat_9999 = ?, avg_lat_max = ?
            WHERE id = ?
        ''', (summary['total_iops'], summary['total_bw'],
              summary['avg_lat'], summary['avg_lat_99'],
              summary['avg_lat_999'], summary['avg_lat_9999'], summary['avg_lat_max'], task_id))
        conn.commit()

        # 阶段6：完成
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        TaskModel.update_status(task_id, 'completed')
        self._log(task_id, '任务执行完成')


    def _pre_check(self, task_nodes, cursor, task_id=None):
        """
        前置检查：SSH 连通性、FIO 安装、设备存在

        Args:
            task_nodes: 任务节点列表
            cursor: 数据库游标
            task_id: 任务ID（用于日志记录）

        Raises:
            Exception: 检查失败时抛出异常
        """
        for tn in task_nodes:
            if task_id:
                self._log(task_id, f'节点 {tn["host"]}: 正在建立SSH连接...')
            ssh = self._connect_with_retry(tn, task_id=task_id)

            if task_id:
                self._log(task_id, f'节点 {tn["host"]}: SSH连接成功')

            # test_connection already done in the retry loop above

            if task_id:
                self._log(task_id, f'节点 {tn["host"]}: 检查FIO安装...')
            from services.fio.deployer import FioDeployer
            try:
                fio_path = FioDeployer.ensure_fio(ssh, task_id, self._log)
            except Exception as e:
                ssh.close()
                if task_id:
                    self._log(task_id, f'节点 {tn["host"]} FIO 不可用: {e}')
                raise Exception(f"节点 {tn['host']} FIO 不可用: {e}")

            # 保存 fio_path 供后续 runner.sh 使用
            tn['fio_path'] = fio_path

            _, fio_ver = ssh.exec_command(f'{fio_path} --version')
            if task_id:
                self._log(task_id, f'节点 {tn["host"]}: FIO 版本 {fio_ver.strip()}')

            devices = tn['devices'].split(',')
            for dev in devices:
                dev = dev.strip()
                if not dev:
                    continue
                if task_id:
                    self._log(task_id, f'节点 {tn["host"]}: 检查设备 {dev}...')
                # 用 run_command（独立 channel）检查设备存在性，避免交互式 shell 回显解析问题
                rc_e, out_e = ssh.run_command(f'ls -la {dev}', timeout=10)
                if rc_e != 0:
                    ssh.close()
                    if task_id:
                        self._log(task_id, f'节点 {tn["host"]} 设备 {dev} 不存在')
                    raise Exception(f"节点 {tn['host']} 设备 {dev} 不存在")
                rc_b, out_b = ssh.run_command(f'test -b {dev}', timeout=10)
                if rc_b != 0 and task_id:
                    # 文件存在但不是块设备，仅警告不阻断
                    self._log(task_id, f'节点 {tn["host"]}: 警告 - 设备 {dev} 存在但不是块设备(可能是软链接/LVM)，继续执行')

            if task_id:
                self._log(task_id, f'节点 {tn["host"]} 前置检查通过')

            ssh.close()


    def _run_fio(self, task, task_nodes, task_id=None):
        """
        在各节点并行下发 FIO，等待完成，采集结果

        Args:
            task: 任务信息
            task_nodes: 任务节点列表
            task_id: 任务ID（用于日志记录）

        Returns:
            [(node_id, device, result_dict), ...]

        Raises:
            Exception: FIO 执行错误时抛出异常
        """
        threads = []
        results = []
        errors = []

        scenario = {
            'name': task['scenario_name'],
            'bs': task['bs'],
            'rw': task['rw'],
            'iodepth': task['iodepth'],
            'numjobs': task['numjobs'],
            'runtime': task['runtime'],
            'extra_opts': task.get('extra_opts', ''),
            # IO 模型参数：从 task/sub_tasks 读取
            'time_based': task.get('time_based') if task.get('time_based') is not None else 1,
            'direct': task.get('direct') if task.get('direct') is not None else 1,
            'size': task.get('size') or '',
            'offset': task.get('offset') or '',
        }

        def run_on_node(tn):
            try:
                # SSH 连接重试（5 次指数退避）
                ssh = self._connect_with_retry(tn, task_id=task_id, label='[预热]')

                # 创建任务目录
                task_dir = f'/tmp/fio_platform/task_{task["id"]}'
                node_dir = f'{task_dir}/node_{tn["node_id"]}'
                ssh.run_command(f'mkdir -p {node_dir}', timeout=10)

                # 文件路径前缀（用于精准清理和文件命名）
                task_prefix = f'fio_task_{task["id"]}_node_{tn["node_id"]}'

                # 只清理当前任务自己的残留进程
                ssh.exec_command(f'pkill -9 -f "{node_dir}" || true', timeout=10)
                time.sleep(2)

                if task_id:
                    self._log(task_id, f'节点 {tn["host"]}: 开始执行 FIO，设备={",".join(devices)}')

                # 注入 ioengine（从子任务前置检查结果）
                scenario['ioengine'] = tn.get('ioengine', 'libaio')

                jobfile_content = self._generate_jobfile(scenario, devices)
                jobfile_path = f'{node_dir}/job.fio'

                # 打印可读的 FIO 命令
                _fio_path = tn.get('fio_path') or 'fio'
                _fio_cmd = self._format_fio_command(jobfile_content, _fio_path, '--status-interval=1 --percentile_list=99:99.9:99.99')
                self._log(task_id, f'节点 {tn["host"]}: FIO 命令:\n{_fio_cmd}')

                encoded = base64.b64encode(jobfile_content.encode()).decode()
                rc, out = ssh.exec_command(f'echo {encoded} | base64 -d > {jobfile_path}')
                if rc != 0:
                    raise Exception(f'写入 jobfile 失败: {out}')

                rc, verify_content = ssh.exec_command(f'cat {jobfile_path}')
                if task_id:
                    self._log(task_id, f'节点 {tn["host"]}: jobfile 内容:\n{verify_content}')

                runner_path = f'{node_dir}/runner.sh'
                done_file = f'{node_dir}/done'
                rc_file = f'{node_dir}/rc'
                log_file = f'{node_dir}/stdout.log'
                interval_file = f'{node_dir}/interval.txt'

                pid_file = f'{node_dir}/pid'
                fio_path = tn.get('fio_path') or 'fio'
                runner_content = f'''#!/bin/bash
rm -f "{done_file}" "{done_file}.tmp" "{rc_file}" "{log_file}" "{interval_file}"
echo "$(date '+%F %T') runner start, pid=$$" > "{log_file}"
{fio_path} "{jobfile_path}" --status-interval=1 --percentile_list=99:99.9:99.99 > "{interval_file}" 2>"{node_dir}/stderr.log" &
fio_pid=$!
echo "$(date '+%F %T') fio started, pid=$fio_pid" >> "{log_file}"
echo "$fio_pid" > "{pid_file}"
wait "$fio_pid" 2>/dev/null
rc=$?
echo "$rc" > "{rc_file}"
echo "$(date '+%F %T') fio done, rc=$rc" >> "{log_file}"
sync
touch "{done_file}.tmp"
mv "{done_file}.tmp" "{done_file}"
exit "$rc"
'''
                encoded_runner = base64.b64encode(runner_content.encode()).decode()
                ssh.exec_command(f'echo {encoded_runner} | base64 -d > {runner_path} && chmod +x {runner_path}', timeout=10)

                self._log(task_id, f'节点 {tn["host"]}: 启动 FIO 执行脚本')
                ssh.send_command_no_wait(f'nohup setsid bash {runner_path} > /dev/null 2>&1 &')
                time.sleep(3)
                ssh.read_available()
                time.sleep(2)
                ssh.read_available()

                _, ps_out = ssh.exec_command(f'ps -ef | grep "fio {jobfile_path}" | grep -v grep | wc -l', timeout=10)
                fio_count_match = re.search(r'(\d+)', ps_out)
                fio_count = int(fio_count_match.group(1)) if fio_count_match else 0

                if fio_count == 0:
                    try:
                        runner_log = ssh.read_file(log_file, max_size=1*1024*1024)
                    except Exception as e:
                        logger.warning(f'[orchestrator] runner log read (precondition): {str(e)[:80]}')
                        runner_log = 'no log'
                    _, done_check = ssh.exec_command(f'test -f {done_file} && echo DONE || echo WAIT', timeout=10)
                    if 'DONE' in done_check:
                        self._log(task_id, f'节点 {tn["host"]}: FIO 已瞬间完成/失败，检查结果...')
                    else:
                        self._log(task_id, f'节点 {tn["host"]}: FIO 未启动! runner日志: {runner_log[:300]}')
                        self._log(task_id, f'节点 {tn["host"]}: 尝试前台直接执行 runner 脚本...')
                        ssh.send_command_no_wait(f'bash {runner_path}')
                        time.sleep(5)
                        ssh.read_available()
                else:
                    self._log(task_id, f'节点 {tn["host"]}: FIO 进程已启动 (进程数={fio_count})')

                # 短任务至少等待 MAX_POLL_WAIT_BASE
                if task['runtime'] <= 300:
                    max_wait = self.MAX_POLL_WAIT_BASE
                else:
                    max_wait = task['runtime'] + self.MAX_POLL_WAIT_MARGIN
                poll_interval = self.POLL_INTERVAL
                waited = 0

                while waited < max_wait:
                    time.sleep(poll_interval)
                    waited += poll_interval
                    # 每 60 秒输出等待日志
                    if waited > 0 and waited % 60 == 0:
                        self._log(task_id, f'节点 {tn["host"]} 运行中... {waited}秒 (max_wait={max_wait}s)')
                    try:
                        _ts = TaskModel.get_status_by_id(task_id)
                        if _ts in TASK_STOPPING_STATES:
                            self._log(task_id, f'节点 {tn["host"]}: 检测到任务状态 {_ts}，终止轮询')
                            ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
                            time.sleep(5)
                            raise Exception(f'任务被用户停止（状态: {_ts}）')
                    except Exception as _e:
                        if '任务被用户停止' in str(_e):
                            raise
                        self._log(task_id, f'检查任务状态异常（继续轮询）: {_e}')

                    _, out = ssh.run_command(f'test -f {done_file} && echo DONE || echo WAIT', timeout=10)

                    if 'DONE' in out:
                        try:
                            rc_text = ssh.read_file(rc_file, max_size=1024).strip()
                        except Exception as e:
                            logger.warning(f'[orchestrator] rc file read (precondition): {str(e)[:80]}')
                            rc_text = ''

                        if rc_text and re.fullmatch(r'-?\d+', rc_text):
                            fio_rc = int(rc_text)
                            if fio_rc < -1 or fio_rc > 255:
                                fio_rc = -1
                        else:
                            fio_rc = -1

                        if fio_rc != 0:
                            try:
                                fio_log = ssh.read_file(log_file, max_size=1*1024*1024)
                            except Exception as e:
                                logger.warning(f'[orchestrator] fio log read (precondition): {str(e)[:80]}')
                                fio_log = ''
                            self._log(task_id, f'节点 {tn["host"]}: FIO 失败(rc={fio_rc}), 日志: {fio_log[:500]}')
                            raise Exception(f'FIO 执行失败(rc={fio_rc})')

                        self._log(task_id, f'节点 {tn["host"]}: FIO 执行完成 (耗时约 {waited} 秒)')
                        break
                    else:
                        if waited % 30 == 0:
                            self._log(task_id, f'节点 {tn["host"]}: FIO 运行中... 已等待 {waited} 秒')
                else:
                    ssh.run_command(f'pkill -15 -f "fio {jobfile_path}" || true', timeout=10)
                    time.sleep(5)
                    runtime = task.get('runtime', 60) or 60
                    raise Exception(f'FIO 执行超时 (已等待{max_wait}秒, runtime={runtime}秒)')

                try:
                    interval_text = ssh.read_file(interval_file)
                except FileNotFoundError:
                    self._log(task_id, f'节点 {tn["host"]}: interval 文件不存在: {interval_file}')
                    raise Exception(f'采集失败：interval 文件不存在')
                parsed = LatencyParser.parse_interval_file(interval_text, bs_hint=scenario['bs'])

                # Try to read and merge clat.log for precise per-second latencies (legacy mode)
                from services.fio.log_parser import FioLogParser
                clat_log_path = f'{node_dir}/fio_log_clat.log'
                try:
                    clat_text = ssh.read_file(clat_log_path)
                    clat_samples = FioLogParser.parse_clat_log(clat_text, effective_runtime=task.get('runtime', 60))

                    merged = FioLogParser.merge_with_iops(
                        clat_samples, parsed['samples'], rwmixread=scenario.get('rwmixread', 70))

                    lat_by_second = {s['second']: s for s in merged['samples']}
                    for s in parsed['samples']:
                        sec = s.get('second', 0)
                        if sec in lat_by_second and lat_by_second[sec]['lat_avg'] is not None:
                            s['lat_avg'] = lat_by_second[sec]['lat_avg']
                except FileNotFoundError:
                    pass

                # 注意：旧模式（_run_legacy）不使用子任务，因此不插入 latency_samples
                # 如果需要秒级数据，应使用新模式（_run_with_subtasks）
                # if parsed['samples']:
                #     with self._lock:
                #         conn = get_db_connection()
                #         try:
                #             for sample in parsed['samples']:
                #                 conn.execute('''
                #                     INSERT INTO latency_samples
                #                     (task_id, node_id, second, timestamp, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max, iops, bw)
                #                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                #                 ''', (task['id'], tn['node_id'], sample.get('second', 0),
                #                       sample.get('timestamp', ''),
                #                       sample.get('lat_avg', 0), sample.get('lat_p99', 0),
                #                       sample.get('lat_p999', 0), sample.get('lat_p9999', 0),
                #                       sample.get('lat_max', 0),
                #                       sample.get('iops', 0), sample.get('bw', 0)))
                #             conn.commit()
                #         finally:
                #             conn.close()

                self._log(task_id, f'节点 {tn["host"]}: 采集 {len(parsed["samples"])} 个秒级数据点（旧模式不存储）')

                summary = parsed['summary']
                for device in devices:
                    result = {
                        'iops': summary.get('iops', 0),
                        'bw': summary.get('bw', 0),
                        'lat_avg': summary.get('lat_avg', 0),
                        'lat_99': summary.get('lat_p99', 0),
                        'lat_999': summary.get('lat_p999', 0),
                        'lat_9999': summary.get('lat_p9999', 0),
                        'lat_max': summary.get('lat_max', 0),
                        'fio_json': '',
                    }
                    with self._lock:
                        results.append((tn['node_id'], device, result))

                self._log(task_id, f'节点 {tn["host"]}: {len(devices)} 个设备结果已采集')

                # 子任务线程不再执行清理，清理由 orchestrator 统一处理
                ssh.close()
            except Exception as e:
                with self._lock:
                    errors.append(f"节点 {tn['host']}: {str(e)}")

        # Calculate max wait time（短任务至少等待 600s）
        runtime = task.get('runtime', 60) or 60
        if runtime <= 300:
            max_wait = self.MAX_POLL_WAIT_BASE
        else:
            max_wait = runtime + len(task_nodes) * 30 + 120  # base + per-node buffer + safety margin

        for tn in task_nodes:
            t = threading.Thread(target=run_on_node, args=(tn,),
                                 name=f'task-{task_id}-legacy-{tn.get("host","?")}')
            threads.append(t)
            _register_thread(task_id, t)
            t.start()

        # Join with timeout to prevent indefinite blocking
        for t in threads:
            t.join(timeout=max_wait)

        # Check for timed out threads
        for i, t in enumerate(threads):
            _unregister_thread(task_id, t)
            if t.is_alive():
                node_host = task_nodes[i].get('host', 'unknown')
                errors.append(f'节点 {node_host}: 线程超时 ({max_wait}s)')
                # 强制杀死超时线程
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

        # 旧模式清理由 _finalize_task_cleanup_legacy 统一处理
        # 此处不再执行任何 rm -rf task_dir

        if errors:
            raise Exception(f'FIO 执行错误: {"; ".join(errors)}')

        return results


    def _generate_jobfile(self, scenario, devices, per_job_reporting=False):
        return generate_jobfile(scenario, devices, per_job_reporting)

    def _format_fio_command(self, jobfile_content, fio_path='fio', extra_flags=''):
        return format_fio_command(jobfile_content, fio_path, extra_flags)

    def _build_runner_script(self, fio_path, jobfile_path, subtask_dir, is_v3,
                             done_file=None, rc_file=None, log_file=None,
                             interval_file=None, json_file=None,
                             stderr_file=None, status_file=None, pid_file=None):
        return build_runner_script(fio_path, jobfile_path, subtask_dir, is_v3,
                                   done_file, rc_file, log_file,
                                   interval_file, json_file,
                                   stderr_file, status_file, pid_file)

    def _save_v3_samples_to_db(self, task_id, st, parsed_samples, start_ts, device):
        return save_v3_samples_to_db(task_id, st, parsed_samples, start_ts, device, log_func=self._log)

    def _dual_write_clickhouse(self, task_id, st, ch_rows, sample_conn, label=''):
        return dual_write_clickhouse(task_id, st, ch_rows, sample_conn, label, log_func=self._log)

    def _release_locks_and_cleanup(self, task_id, dlm, node_id, devices,
                                   ssh, st_or_sts, status='completed',
                                   cleanup=True, close_ssh=True):
        return release_locks_and_cleanup(task_id, dlm, node_id, devices,
                                         ssh, st_or_sts, status, cleanup, close_ssh,
                                         log_func=self._log)

    def _cleanup_remote_files(self, ssh, st, status='completed'):
        return cleanup_remote_files(ssh, st, status, log_func=self._log)

    def _safe_rm_dir(self, ssh, dir_path):
        return safe_rm_dir(ssh, dir_path, log_func=self._log)
