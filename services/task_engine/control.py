"""TaskControlService — 任务控制模块

从 orchestrator.py 拆出的任务控制逻辑：
- _terminate_and_collect → terminate_and_collect
- cancel → cancel
- force_stop → force_stop
- stop_task → stop_task
- _collect_paused_data → collect_paused_data
- pause → pause
"""
import re
import time
import threading
from datetime import datetime, timedelta

from services.task_engine.ssh_factory import SSHFactory
from services.task_engine.fio_command import generate_jobfile, format_fio_command, build_runner_script
from services.task_engine.data_persistence import save_v3_samples_to_db
from services.task_engine.cleanup_service import release_locks_and_cleanup, cleanup_remote_files
from services.task_engine.utils import _save_fio_output, build_model_label
from services.task_engine.thread_registry import kill_task_threads, has_live_task_threads
from services.task_engine.cancellation import get_token, clear_token

from models.task import TaskModel
from models.task_node import TaskNodeModel
from models.scenario import ScenarioModel
from models.task_scenario import TaskScenarioModel
import config
import logging
from models.database import get_db_connection

logger = logging.getLogger(__name__)

TASK_STOPPING_STATES = ('cancelling', 'stopping', 'force_stopping')
TASK_CANCEL_STATES = ('cancelling', 'cancelled', 'force_stopping', 'force_stopped')


class TaskControlService:
    """任务控制服务：取消、停止、暂停。"""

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

    def _terminate_and_collect(self, task_id, mode='cancel'):
        """终止任务并采集数据的统一骨架方法。

        cancel / force_stop / stop_task 的公共逻辑：
        kill 线程 → 检查状态 → 查询节点 → SSH → SIGTERM → sleep →
        SIGKILL → sleep → (采集/删除远端) → 更新状态 → 释放设备锁

        Args:
            task_id: 任务 ID
            mode: 'cancel' | 'force_stop' | 'stop'
                - cancel: SIGTERM→5s→SIGKILL→采集数据→标记 cancelled
                - force_stop: SIGTERM→3s→SIGKILL→删除远端文件→标记 force_stopped
                - stop: SIGTERM→5s→SIGKILL→采集数据→标记 stopped/cancelled

        Returns:
            {'success': bool, 'message': str, 'details': [...]}
        """
        # 模式配置
        # sleep: SIGTERM 后等待秒数（runner.sh trap 需要 ≤30s 等 FIO 退出 + flush）
        # 非 force_stop 模式额外等 done 文件出现（最多 35s）
        mode_config = {
            'cancel':     {'label': '取消',     'sleep': 35, 'allowed': ('running', 'checking', 'pending', 'cancelling', 'pausing', 'force_stopping')},
            'force_stop': {'label': '强制停止', 'sleep': 3,  'allowed': ('running', 'checking', 'pending', 'stopping', 'cancelling', 'pausing', 'force_stopping')},
            'stop':       {'label': '停止',     'sleep': 35, 'allowed': ('running', 'checking', 'pending', 'stopping', 'cancelling', 'pausing', 'force_stopping')},
        }
        cfg = mode_config[mode]
        label = cfg['label']

        # 1. 前置校验与读取（状态门 + 节点/子任务查询）——必须在任何破坏性操作之前完成。
        # 【根因修复·任务2243】原顺序是先 kill_task_threads 再校验/查询：
        # 校验失败（状态门拒绝/查询异常）时静默返回，此时线程已被杀但任务状态
        # 仍是 running → 远端 FIO 继续跑、设备锁不释放（背景卷 TTL 最长 10h+）、
        # 任务永远卡 running，阻塞同设备所有后续任务。
        # 修复：所有读取和校验前置；任何失败直接返回，不动线程，任务不受影响。
        # （独立短事务，不在 SSH 操作期间持有锁——上一轮 1205 修复保持不变）
        try:
            _init_conn = get_db_connection()
            _init_cursor = _init_conn.cursor()
            try:
                _init_cursor.execute('SELECT status FROM tasks WHERE id = ?', (task_id,))
                task = _init_cursor.fetchone()
                if not task:
                    return {'success': False, 'message': '任务不存在', 'details': []}
                if task['status'] not in cfg['allowed']:
                    self._log(task_id, f'[{label}] 任务状态为 {task["status"]}，无法{label}')
                    return {'success': False, 'message': f'任务状态为 {task["status"]}，无法{label}', 'details': []}

                # 查询 task_nodes（LEFT JOIN nodes）
                # 必须包含 n.jump_host_id，否则需要跳板机的节点会直连 timeout
                # 只查注册行（scenario_id=0 AND fio_bs 为空），避免执行行导致重复遍历
                _init_cursor.execute('''
                    SELECT tn.*, n.host, n.port, n.username, n.password,
                           n.auth_type, n.key_file_path, n.key_passphrase,
                           n.need_ssh2nano, n.root_method, n.root_password,
                           n.jump_host_id
                    FROM task_nodes tn
                    LEFT JOIN nodes n ON tn.node_id = n.id
                    WHERE tn.task_id = ? AND tn.scenario_id = 0
                    AND (tn.fio_bs IS NULL OR tn.fio_bs = '')
                ''', (task_id,))
                task_nodes = [dict(row) for row in _init_cursor.fetchall()]
            finally:
                _init_cursor.close()
                _init_conn.close()
        except Exception as e:
            self._log(task_id, f'[{label}] 初始化查询失败: {str(e)[:200]}')
            return {'success': False, 'message': f'初始化查询失败: {e}', 'details': []}

        # 2. task_nodes 兜底 + 子任务读取（仍在 kill 之前：失败直接抛给调用方，线程未动）
        if not task_nodes:
            sub_tasks_init = TaskNodeModel.get_exec_rows_by_task_id(task_id)
            for st in sub_tasks_init:
                task_nodes.append({
                    'host': st['host'],
                    'port': st.get('port', 22),
                    'username': st['username'],
                    'password': st.get('password', ''),
                    'auth_type': st.get('auth_type', 'password'),
                    'key_file_path': st.get('key_file_path', ''),
                    'key_passphrase': st.get('key_passphrase', ''),
                    'need_ssh2nano': st.get('need_ssh2nano', 0),
                    'root_method': st.get('root_method', 'none'),
                    'root_password': st.get('root_password', ''),
                })

        sub_tasks = TaskNodeModel.get_exec_rows_by_task_id(task_id)
        details = []
        subtask_results = {}
        all_success = True

        # 3. 校验全部通过，开始终止执行线程：
        # 3a. 先置 stopping 状态——TestExecuteHandler 的组循环检测到后停止调度
        #     剩余 IO 模型组，避免优雅退出后误启下一组/误标 completed
        try:
            _pre_conn = get_db_connection()
            try:
                _pre_conn.execute("UPDATE tasks SET status = 'stopping' WHERE id = ?", (task_id,))
                _pre_conn.commit()
            finally:
                _pre_conn.close()
        except Exception as e:
            logger.warning(f'[{label}] task {task_id} 置 stopping 失败（继续终止）: {str(e)[:80]}')

        # 3b. 发进程内 Event 信号——执行线程的优雅路径（executor._poll_until_done
        #     的 pause_event 分支）会自行 SIGTERM FIO + 释放设备锁 + 退出；
        #     等最多 5 秒让优雅路径完成，再强杀残留线程。
        #     【根因修复·任务2243】直接 kill 不给优雅路径机会：设备锁无人释放。
        token = get_token(task_id)
        token.cancel_event.set()
        token.pause_event.set()  # 兼容：如果线程在等 pause_event 也能被唤醒
        for _ in range(5):
            if not has_live_task_threads(task_id):
                self._log(task_id, f'[{label}] 执行线程已自行退出（优雅终止）')
                break
            time.sleep(1)
        kill_task_threads(task_id)

        try:
            # 6. 遍历 task_nodes：SIGTERM → sleep → SIGKILL → 采集/清理
            for tn in task_nodes:
                node_result = {'node': tn['host'], 'success': False, 'message': ''}
                try:
                    ssh = self._connect_with_retry(tn, task_id=task_id, label=f'[{label}]')
                    task_dir = f'/tmp/fio_platform/task_{task_id}'

                    # SIGTERM 所有子任务的 runner.sh（trap 会 kill FIO + flush + 后处理）
                    for st in sub_tasks:
                        if st['host'] == tn['host']:
                            subtask_id = st['id']
                            ssh.exec_command(f'pkill -15 -f "{task_dir}/subtask_{subtask_id}" || true', timeout=10)

                    self._log(task_id, f'[{label}] 等待 {cfg["sleep"]} 秒（runner.sh trap kill FIO + flush）...')
                    time.sleep(cfg['sleep'])

                    # SIGKILL 兜底：只杀 FIO 进程（从 pid 文件读取），不杀 runner.sh
                    # runner.sh 的 trap 需要 30 秒等 FIO 退出，cfg["sleep"] 可能不够
                    for st in sub_tasks:
                        if st['host'] == tn['host']:
                            subtask_id = st['id']
                            subtask_dir = f'{task_dir}/subtask_{subtask_id}'
                            # 读 pid 文件，精确 kill FIO 进程
                            rc, pid_out = ssh.exec_command(f'cat {subtask_dir}/pid 2>/dev/null', timeout=5)
                            if rc == 0 and pid_out.strip():
                                fio_pid = pid_out.strip().split('\n')[0].strip()
                                ssh.exec_command(f'kill -9 {fio_pid} 2>/dev/null || true', timeout=5)
                            # 兜底：pkill 匹配 subtask 目录的 FIO 进程
                            ssh.exec_command(f'pkill -9 -f "{task_dir}/subtask_{subtask_id}" || true', timeout=10)
                    ssh.exec_command(f'pkill -9 -f "fio_task_{task_id}" || true', timeout=10)
                    time.sleep(2)

                    # 非 force_stop 模式：等 runner.sh 后处理完成（done 文件出现）
                    if mode != 'force_stop':
                        for st in sub_tasks:
                            if st['host'] == tn['host']:
                                subtask_id = st['id']
                                subtask_dir = f'{task_dir}/subtask_{subtask_id}'
                                done_file = f'{subtask_dir}/done'
                                # 最多等 35 秒（runner.sh trap 30s + 后处理 5s）
                                for _ in range(35):
                                    rc, _out = ssh.exec_command(f'test -f {done_file} && echo ok', timeout=5)
                                    if rc == 0 and 'ok' in _out:
                                        self._log(task_id, f'[{label}] subtask {subtask_id}: runner.sh 后处理完成')
                                        break
                                    time.sleep(1)
                                else:
                                    self._log(task_id, f'[{label}] subtask {subtask_id}: runner.sh 后处理超时，继续采集')

                    if mode == 'force_stop':
                        # 删除远端文件
                        ssh.exec_command(f'rm -rf {task_dir}', timeout=15)
                        ssh.exec_command('rm -f /tmp/fio_platform/fio', timeout=10)
                        rc, out = ssh.exec_command(f'ls -d {task_dir} 2>/dev/null', timeout=10)
                        dir_exists = rc == 0 and out.strip()
                        if dir_exists:
                            node_result['message'] = 'FIO 进程已终止，但任务目录删除失败'
                            self._log(task_id, f'[{label}] 节点 {tn["host"]}: 任务目录删除失败')
                        else:
                            node_result['success'] = True
                            node_result['message'] = '已强制停止并清理'
                            self._log(task_id, f'[{label}] 节点 {tn["host"]}: 完成')
                    else:
                        # 采集数据（cancel 和 stop 共用）
                        # 【根因修复】_collect_stopped_data 内部自建 SSH 连接和 DB 连接，
                        # 不依赖外部 conn/cursor（外部连接可能因 Lock wait timeout 损坏）
                        for st in sub_tasks:
                            if st['host'] == tn['host']:
                                subtask_id = st['id']
                                subtask_dir = f'{task_dir}/subtask_{subtask_id}'
                                reason_text = 'cancelled by user' if mode == 'cancel' else 'stopped by user'
                                collected, sample_count, status = self._collect_stopped_data(
                                    task_id, st, subtask_id, subtask_dir,
                                    conn=None, cursor=None,
                                    reason_label=f'{label}采集',
                                    reason_text=reason_text,
                                    mark_no_data_cancelled=(mode == 'stop'))
                                if mode == 'stop':
                                    subtask_results[subtask_id] = status

                        # stop 模式：未采集的 subtask 标记 cancelled
                        if mode == 'stop':
                            for st in sub_tasks:
                                if st['host'] == tn['host'] and st['id'] not in subtask_results:
                                    subtask_results[st['id']] = 'cancelled'
                                    _mark_conn = get_db_connection()
                                    try:
                                        _mark_conn.execute(
                                            "UPDATE task_nodes SET status = 'cancelled', "
                                            "finished_at = NOW() WHERE id = ?",
                                            (st['id'],))
                                        _mark_conn.commit()
                                    finally:
                                        _mark_conn.close()

                        # cancel 模式：验证进程清理
                        if mode == 'cancel':
                            rc, out = ssh.exec_command(f'pgrep -f "fio_task_{task_id}"', timeout=10)
                            task_running = rc == 0 and out.strip()
                            subtask_running = False
                            for st in sub_tasks:
                                if st['host'] == tn['host']:
                                    subtask_id = st['id']
                                    rc, out = ssh.exec_command(f'pgrep -f "{task_dir}/subtask_{subtask_id}"', timeout=10)
                                    if rc == 0 and out.strip():
                                        subtask_running = True
                                        break
                            if task_running or subtask_running:
                                node_result['message'] = 'FIO 进程无法杀掉'
                                all_success = False
                            else:
                                node_result['success'] = True
                                node_result['message'] = '已停止'
                        else:
                            node_result['success'] = True
                            node_result['message'] = '已停止并采集'
                            self._log(task_id, f'[{label}] 节点 {tn["host"]}: 完成')

                    ssh.close()
                except Exception as e:
                    node_result['message'] = f'操作失败: {str(e)}'
                    self._log(task_id, f'[{label}] 节点 {tn["host"]}: 失败 {str(e)[:80]}')
                    all_success = False

                details.append(node_result)

            # 7. 更新 task 状态（使用全新连接，不依赖 SSH 操作期间的连接）
            _final_conn = get_db_connection()
            _final_cursor = _final_conn.cursor()
            try:
                if mode == 'cancel':
                    if all_success:
                        _final_cursor.execute("UPDATE tasks SET status = 'cancelled', error_msg = '用户取消' WHERE id = ?", (task_id,))
                    else:
                        _final_cursor.execute("UPDATE tasks SET status = 'cancelled', error_msg = '用户取消（部分节点停止失败）' WHERE id = ?", (task_id,))
                    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    _final_cursor.execute(
                        "UPDATE task_nodes SET status = 'cancelled', finished_at = ? "
                        "WHERE task_id = ? AND status IN ('pending', 'checking', 'running')",
                        (now, task_id))
                elif mode == 'force_stop':
                    _final_cursor.execute(
                        "UPDATE task_nodes SET status = 'cancelled', finished_at = NOW() "
                        "WHERE task_id = ? AND status NOT IN ('completed', 'failed', 'cancelled', 'stopped')",
                        (task_id,))
                    _final_conn.commit()
                    _final_cursor.execute(
                        "UPDATE tasks SET status = 'force_stopped', error_msg = '用户强制停止', "
                        "finished_at = NOW() WHERE id = ?",
                        (task_id,))
                else:  # stop
                    stopped_count = sum(1 for v in subtask_results.values() if v == 'stopped')
                    cancelled_count = sum(1 for v in subtask_results.values() if v == 'cancelled')
                    total = len(subtask_results)
                    if stopped_count == total:
                        _final_cursor.execute("UPDATE tasks SET status = 'stopped', finished_at = NOW() WHERE id = ?", (task_id,))
                    elif stopped_count > 0:
                        _final_cursor.execute("UPDATE tasks SET status = 'partial_failed', error_msg = '部分子任务采集失败', finished_at = NOW() WHERE id = ?", (task_id,))
                    else:
                        _final_cursor.execute("UPDATE tasks SET status = 'cancelled', error_msg = '停止后无数据可采集', finished_at = NOW() WHERE id = ?", (task_id,))
                    self._log(task_id, f'[{label}] 完成: {stopped_count} stopped, {cancelled_count} cancelled')
                _final_conn.commit()
                self._log(task_id, f'[{label}] 完成')
            except Exception as e:
                self._log(task_id, f'[{label}] 状态更新失败: {str(e)[:200]}')
                # 状态更新失败不影响已采集的数据，但必须记录
                logger.error(f'[{label}] task {task_id} 状态更新失败: {str(e)[:200]}')
            finally:
                _final_cursor.close()
                _final_conn.close()

            # 7b. 【根因修复·任务2243】设备锁兜底释放：执行线程被强杀时无人走
            #     优雅路径释放锁（背景卷 TTL 最长 10h+），残留锁阻塞同设备
            #     所有后续任务。任务已进入终态，按 owner_task_id 释放全部锁。
            try:
                from services.monitoring.device_lock import get_device_lock_manager
                released = get_device_lock_manager().release_for_task(task_id)
                if released:
                    self._log(task_id, f'[{label}] 设备锁兜底释放: {released} 个')
            except Exception as e:
                logger.warning(f'[{label}] task {task_id} 设备锁兜底释放失败: {str(e)[:120]}')

            # 8. 构建返回值
            if mode == 'cancel':
                return {'success': True if all_success else False,
                        'message': '任务已取消' if all_success else '部分节点停止失败',
                        'details': details}
            elif mode == 'force_stop':
                return {'success': True, 'message': '任务已强制停止，远端资源已清理', 'details': details}
            else:  # stop
                stopped_count = sum(1 for v in subtask_results.values() if v == 'stopped')
                cancelled_count = sum(1 for v in subtask_results.values() if v == 'cancelled')
                return {'success': True,
                        'message': f'任务已停止 ({stopped_count} 个子任务有数据, {cancelled_count} 个无数据)',
                        'details': details}

        except Exception as e:
            # SSH 失败等异常不应跳过任务状态更新，否则任务永远卡在 running/stopping
            self._log(task_id, f'[{label}] 异常: {str(e)[:200]}')
            # 【根因修复】使用全新连接做 fallback 状态更新，不依赖可能已损坏的连接
            _fallback_conn = None
            try:
                _fallback_conn = get_db_connection()
                _fallback_cursor = _fallback_conn.cursor()
                fallback_status = 'cancelled'
                _fallback_cursor.execute("UPDATE tasks SET status = %s, error_msg = %s WHERE id = %s",
                               (fallback_status, f'{label}失败: {str(e)[:200]}', task_id))
                now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                _fallback_cursor.execute(
                    "UPDATE task_nodes SET status = 'cancelled', finished_at = %s "
                    "WHERE task_id = %s AND status IN ('pending', 'checking', 'running')",
                    (now_str, task_id))
                _fallback_conn.commit()
                _fallback_cursor.close()
                self._log(task_id, f'[{label}] SSH 失败，任务已标记为 {fallback_status}')
            except Exception as fallback_err:
                # 【根因修复】不再 except: pass 吞掉错误，必须记录日志
                logger.error(f'[{label}] task {task_id} fallback 状态更新也失败: {str(fallback_err)[:200]}')
                if _fallback_conn:
                    try:
                        _fallback_conn.close()
                    except Exception:
                        pass
            return {'success': False, 'message': str(e), 'details': []}


    def cancel(self, task_id):
        """
        取消运行中的任务

        Returns:
            {'success': bool, 'message': str, 'details': [{'node': host, 'success': bool, 'message': str}]}
        """
        return self._terminate_and_collect(task_id, mode='cancel')


    def force_stop(self, task_id):
        """
        强制停止任务：杀掉远端 FIO 进程并删除所有远端文件（任务目录 + FIO 二进制）
        不采集已产生的数据。
        """
        return self._terminate_and_collect(task_id, mode='force_stop')


    def stop_task(self, task_id):
        """
        停止任务并采集已产生的数据

        与 cancel 的区别：cancel 统一标记 cancelled；
        stop_task 根据采集结果区分 stopped（有数据）和 cancelled（无数据）
        """
        return self._terminate_and_collect(task_id, mode='stop')


    def _collect_paused_data(self, task_id, ssh, subtask_id, subtask_dir):
        """暂停时用执行线程已有的 SSH 连接采集数据（不新建连接）。

        在执行线程检测到 pausing 状态后调用：
        1. SIGTERM FIO → 等 5s flush
        2. 用当前 SSH 连接调用 FioV3Collector 采集
        3. 更新 sub_task 状态为 stopped + 性能指标

        Returns:
            (success: bool, sample_count: int, message: str)
        """
        from services.fio.v3_collector import FioV3Collector

        try:
            v3_result = FioV3Collector().collect(ssh, subtask_dir, 0)
            if v3_result and v3_result.get('samples') and len(v3_result['samples']) > 0:
                sample_count = len(v3_result['samples'])
                summary = v3_result.get('summary', {})
                parsed_samples = v3_result['samples']
                parser_version = v3_result.get('parser_version', 'fio_v3_log')

                # 写入每秒精确数据到 latency_samples（与正常完成流程一致）
                # _collect_paused_data 没有 st 参数，用 subtask_id 查
                st_obj = TaskNodeModel.get_by_id(subtask_id)
                if st_obj:
                    start_ts = datetime.now()
                    if st_obj.get('started_at'):
                        try:
                            start_ts = datetime.strptime(st_obj['started_at'], '%Y-%m-%d %H:%M:%S')
                        except (ValueError, TypeError):
                            pass
                    self._save_v3_samples_to_db(
                        task_id, st_obj, parsed_samples, start_ts,
                        st_obj.get('device', ''))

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
                TaskNodeModel.update_quality_result(
                    subtask_id, 'partial',
                    f'collected {sample_count} seconds (paused by user)',
                    parser_version=parser_version)
                return (True, sample_count, f'采集到 {sample_count} 条样本，标记 stopped')
            else:
                TaskNodeModel.update_status(subtask_id, 'pending')
                return (False, 0, '无样本数据，标记 pending')
        except Exception as e:
            TaskNodeModel.update_status(subtask_id, 'pending')
            return (False, 0, f'采集异常: {str(e)[:80]}，标记 pending')


    def pause(self, task_id):
        """
        暂停运行中的任务（SIGTERM 停 FIO，采集已产生数据，running 子任务恢复为 pending 可继续执行）

        新流程（修复"先杀线程再建连接"问题）：
        1. 设置 task 状态为 pausing，让执行线程自行检测并 SIGTERM FIO + 采集数据
        2. 等待执行线程退出（最多 120 秒），不杀线程
        3. 超时才 kill 线程 + fallback 采集（并行，不串行）
        4. 清理残留的 running/checking 子任务

        Returns:
            {'success': bool, 'message': str, 'details': [...]}
        """
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            cursor.execute('SELECT status FROM tasks WHERE id = ?', (task_id,))
            task = cursor.fetchone()
            if not task:
                return {'success': False, 'message': '任务不存在', 'details': []}
            if task['status'] not in ('running', 'checking', 'pausing'):
                return {'success': False, 'message': f'任务状态为 {task["status"]}，无法暂停', 'details': []}

            # 1. 设置 pausing 状态（执行线程会检测到并自行 SIGTERM + 采集）
            if task['status'] != 'pausing':
                cursor.execute("UPDATE tasks SET status = 'pausing' WHERE id = ?", (task_id,))
                conn.commit()
                # 进程内 Event 信号：让执行线程毫秒级感知暂停（不再等 DB 轮询）
                get_token(task_id).pause_event.set()
                self._log(task_id, '暂停任务 - 已设置 pausing 状态，等待执行线程自行 SIGTERM FIO 并采集数据...')

            # 2. 等待执行线程自行处理（最多 120 秒）
            #    执行线程检测到 pausing 后会：SIGTERM FIO → sleep 5s → 采集数据 → 释放锁 → 退出
            #    注意：预检查阶段（checking）没有 running 子任务，不能仅靠 running_count==0 判断完成
            #
            #    【连接池占用修复】原实现在 while 循环中持有同一个 DB 连接长达 120 秒，
            #    期间 time.sleep(5) 不释放连接，导致连接池（maxconnections=10）被耗尽，
            #    所有 API 阻塞 → 页面卡死。改为每次循环查询后释放连接，sleep 期间不占用。
            max_wait = 120
            waited = 0
            while waited < max_wait:
                # 每次循环独立获取连接，查询完立即释放
                poll_conn = get_db_connection()
                poll_cursor = poll_conn.cursor()
                try:
                    poll_cursor.execute('SELECT status FROM tasks WHERE id = ?', (task_id,))
                    t_row = poll_cursor.fetchone()
                    cur_status = t_row['status'] if t_row else None
                    if cur_status == 'paused':
                        self._log(task_id, f'暂停任务 - 执行线程已处理完成（等待 {waited}s）')
                        break
                    poll_cursor.execute(
                        "SELECT COUNT(*) as cnt FROM task_nodes WHERE task_id = ? AND status = 'running'",
                        (task_id,)
                    )
                    row = poll_cursor.fetchone()
                    running_count = row['cnt'] if row else 0
                    if running_count == 0 and cur_status != 'checking':
                        if not has_live_task_threads(task_id):
                            self._log(task_id, f'暂停任务 - 执行线程已退出/无执行线程，无 running 子任务（等待 {waited}s）')
                            break
                finally:
                    poll_cursor.close()
                    poll_conn.close()
                time.sleep(5)
                waited += 5
            else:
                self._log(task_id, f'暂停任务 - 等待 {max_wait}s 后仍未完成，强制终止并 fallback 采集')

            # 3. 无论是否超时，都 kill 残留线程并释放设备锁
            #    paused 任务的线程必须全部终止，否则会持有 SSH 连接和设备锁
            kill_task_threads(task_id)

            # 释放所有设备锁（paused 任务不再需要锁）
            try:
                from services.monitoring.device_lock import get_device_lock_manager
                dlm = get_device_lock_manager()
                sub_tasks_all = TaskNodeModel.get_exec_rows_by_task_id(task_id)
                for st in sub_tasks_all:
                    device_str = st.get('device', '') or st.get('devices', '') or ''
                    if device_str:
                        for dev in device_str.split(','):
                            dev = dev.strip()
                            if dev:
                                try:
                                    dlm.release(st['node_id'], dev, task_id)
                                except Exception as e:
                                    logger.warning(f'[pause] device lock release: {str(e)[:80]}')
            except Exception as e:
                logger.warning(f'[pause] device lock cleanup: {str(e)[:80]}')

            # 检查是否有子任务需要 fallback 采集
            sub_tasks = TaskNodeModel.get_exec_rows_by_task_id(task_id)
            # 找出仍为 running/checking 的子任务（执行线程未处理或被 kill）
            pending_collection = []
            for st in sub_tasks:
                cursor.execute("SELECT status FROM task_nodes WHERE id = ?", (st['id'],))
                row = cursor.fetchone()
                if row and row['status'] in ('running', 'checking'):
                    pending_collection.append(st)

            details = []
            all_success = True

            if pending_collection:
                # 按节点分组，并行 fallback 采集
                from collections import defaultdict
                nodes_map = defaultdict(list)
                for st in pending_collection:
                    nodes_map[st['host']].append(st)

                import concurrent.futures

                def _fallback_collect_node(node_host, node_subtasks):
                    """单个节点的 fallback 采集逻辑"""
                    node_result = {'node': node_host, 'success': False, 'message': '', 'collected': []}
                    ssh = None
                    try:
                        first_st = node_subtasks[0]
                        # SSH 重试（统一方法）
                        ssh = self._connect_with_retry(first_st, task_id=task_id, label='[暂停fallback]')

                        task_dir = f'/tmp/fio_platform/task_{task_id}'
                        # SIGTERM FIO（确保已停止）
                        for st in node_subtasks:
                            ssh.exec_command(f'pkill -15 -f "{task_dir}/subtask_{st["id"]}" || true', timeout=10)
                        time.sleep(5)

                        # 采集每个子任务的数据
                        from services.fio.v3_collector import FioV3Collector
                        for st in node_subtasks:
                            subtask_id = st['id']
                            subtask_dir = f'{task_dir}/subtask_{subtask_id}'
                            try:
                                v3_result = FioV3Collector().collect(ssh, subtask_dir, 0)
                                if v3_result and v3_result.get('samples') and len(v3_result['samples']) > 0:
                                    sample_count = len(v3_result['samples'])
                                    summary = v3_result.get('summary', {})
                                    parsed_samples = v3_result['samples']
                                    parser_version = v3_result.get('parser_version', 'fio_v3_log')

                                    # 写入每秒精确数据到 latency_samples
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
                                    TaskNodeModel.update_quality_result(
                                        subtask_id, 'partial',
                                        f'collected {sample_count} seconds (paused fallback)',
                                        parser_version=parser_version)
                                    node_result['collected'].append((subtask_id, sample_count, 'stopped'))
                                else:
                                    TaskNodeModel.update_status(subtask_id, 'pending')
                                    node_result['collected'].append((subtask_id, 0, 'pending'))
                            except Exception as ce:
                                TaskNodeModel.update_status(subtask_id, 'pending')
                                node_result['collected'].append((subtask_id, 0, f'error: {str(ce)[:60]}'))

                        try:
                            ssh.close()
                        except Exception as e:
                            logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')
                        node_result['success'] = True
                        node_result['message'] = 'fallback 采集完成'
                    except Exception as e:
                        node_result['message'] = f'fallback 失败: {str(e)[:100]}'
                        if ssh:
                            try:
                                ssh.close()
                            except Exception as e:
                                logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')
                    return node_result

                # 并行采集所有节点
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(nodes_map)) as executor:
                    futures = {
                        executor.submit(_fallback_collect_node, host, subs): host
                        for host, subs in nodes_map.items()
                    }
                    for future in concurrent.futures.as_completed(futures):
                        node_result = future.result()
                        details.append(node_result)
                        for subtask_id, sample_count, status in node_result.get('collected', []):
                            self._log(task_id, f'[暂停 fallback 采集] subtask {subtask_id}: {sample_count} 条样本，标记 {status}')
                        self._log(task_id, f'暂停任务 - 节点 {node_result["node"]}: {node_result["message"]}')
                        if not node_result['success']:
                            all_success = False

            # 4. 清理残留的 running/checking 子任务
            cursor.execute(
                "UPDATE task_nodes SET status = 'pending' "
                "WHERE task_id = ? AND status IN ('running', 'checking')",
                (task_id,)
            )
            conn.commit()

            # 5. 更新 task 状态为 paused
            cursor.execute("UPDATE tasks SET status = 'paused' WHERE id = ?", (task_id,))
            conn.commit()

            # 统计结果
            ssh_failed_nodes = [d['node'] for d in details if not d.get('success', False)]
            msg = '任务已暂停'
            if not details:
                msg = '任务已暂停（执行线程已自行完成 SIGTERM + 采集）'
            elif ssh_failed_nodes:
                msg = f'任务已暂停（节点 {", ".join(ssh_failed_nodes)} fallback 采集失败，数据未采集）'

            return {'success': True if all_success else False,
                    'message': msg,
                    'details': details}

        except Exception as e:
            return {'success': False, 'message': str(e), 'details': []}
        finally:
            conn.close()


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

    def _release_locks_and_cleanup(self, task_id, dlm, node_id, devices,
                                   ssh, st_or_sts, status='completed',
                                   cleanup=True, close_ssh=True):
        return release_locks_and_cleanup(task_id, dlm, node_id, devices,
                                         ssh, st_or_sts, status, cleanup, close_ssh,
                                         log_func=self._log)

    def _cleanup_remote_files(self, ssh, st, status='completed'):
        return cleanup_remote_files(ssh, st, status, log_func=self._log)

    def _collect_stopped_data(self, task_id, st, subtask_id, subtask_dir, conn, cursor,
                              reason_label='采集', reason_text='stopped by user',
                              mark_no_data_cancelled=False):
        """采集已停止子任务的数据（cancel 和 stop_task 共用）。

        从 TaskExecutor 移植。用 st 中的 SSH 凭证新建连接采集。
        【根因修复】conn/cursor 可为 None，此时内部自建连接做 DB 操作。
        """
        from services.fio.v3_collector import FioV3Collector
        collect_ssh = None
        try:
            collect_ssh = self._build_ssh(st)
            v3_result = FioV3Collector().collect(collect_ssh, subtask_dir, 0)
            if v3_result and v3_result.get('samples') and len(v3_result['samples']) > 0:
                sample_count = len(v3_result['samples'])
                summary = v3_result.get('summary', {})
                parsed_samples = v3_result['samples']
                parser_version = v3_result.get('parser_version', 'fio_v3_log')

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
                TaskNodeModel.update_quality_result(
                    subtask_id, 'partial',
                    f'collected {sample_count} seconds ({reason_text})',
                    parser_version=parser_version)
                self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 采集到 {sample_count} 条样本')
                return (True, sample_count, 'stopped')
            else:
                if mark_no_data_cancelled:
                    _local_conn = get_db_connection()
                    try:
                        _local_conn.execute(
                            "UPDATE task_nodes SET status = 'cancelled', data_quality_status = 'fail', "
                            "data_quality_msg = 'collect_failed: no samples', "
                            "finished_at = NOW() WHERE id = ?",
                            (subtask_id,))
                        _local_conn.commit()
                    finally:
                        _local_conn.close()
                    self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 无样本数据，标记 cancelled')
                return (False, 0, 'cancelled' if mark_no_data_cancelled else 'no_data')
        except Exception as e:
            if mark_no_data_cancelled:
                _local_conn = get_db_connection()
                try:
                    _local_conn.execute(
                        "UPDATE task_nodes SET status = 'cancelled', data_quality_status = 'fail', "
                        "data_quality_msg = ?, finished_at = NOW() WHERE id = ?",
                        (f'collect_failed: {str(e)[:80]}', subtask_id))
                    _local_conn.commit()
                finally:
                    _local_conn.close()
                self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 采集异常 {str(e)[:80]}')
            else:
                self._log(task_id, f'[{reason_label}] subtask {subtask_id}: 采集失败 {str(e)[:80]}')
            return (False, 0, 'cancelled' if mark_no_data_cancelled else 'error')
        finally:
            if collect_ssh:
                try:
                    collect_ssh.close()
                except Exception:
                    pass
