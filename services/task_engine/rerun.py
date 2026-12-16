"""RerunService — 子任务重跑模块

从 orchestrator.py 拆出的重跑逻辑：
- _rerun_single_subtask → rerun_single_subtask
"""
import re
import time
import threading
from datetime import datetime, timedelta

from services.task_engine.ssh_factory import SSHFactory
from services.task_engine.fio_command import generate_jobfile, format_fio_command, build_runner_script
from services.task_engine.data_persistence import save_v3_samples_to_db
from services.task_engine.quality_gate import run_quality_gates
from services.task_engine.result_aggregator import append_result
from services.task_engine.cleanup_service import release_locks_and_cleanup
from services.task_engine.utils import _save_fio_output, build_model_label
from services.task_engine.cancellation import get_token, clear_token

from models.task import TaskModel
from models.task_node import TaskNodeModel
from models.scenario import ScenarioModel
import config
import logging
from models.database import get_db_connection

logger = logging.getLogger(__name__)


class RerunService:
    """子任务重跑服务。"""

    def __init__(self, log_func=None, lock=None):
        self._log = log_func or (lambda task_id, msg: None)
        self._lock = lock or threading.Lock()
        self.COLLECT_RETRY_COUNT = 5
        self.SSH_RETRY_DELAYS = [10, 20, 40, 60, 60]

    def _connect_with_retry(self, st, task_id=None, label=''):
        return SSHFactory.connect_with_retry(st, max_attempts=5, task_id=task_id, label=label, log_func=self._log)

    @staticmethod
    def _build_ssh(st):
        return SSHFactory.build_ssh(st)

    @staticmethod
    def detect_fio_version(ssh, fio_path='fio'):
        return SSHFactory.detect_fio_version(ssh, fio_path)

    def _rerun_single_subtask(self, task_id, sub_task_id):
        """复跑单个子任务"""
        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            # 获取子任务信息
            sub_tasks = TaskNodeModel.get_exec_rows_by_task_id(task_id)
            target_st = None
            for st in sub_tasks:
                if st['id'] == sub_task_id:
                    target_st = st
                    break

            if not target_st:
                self._log(task_id, f'复跑失败：子任务 {sub_task_id} 不存在')
                cursor.execute(
                    "UPDATE tasks SET status = 'failed', error_msg = ? WHERE id = ?",
                    (f'复跑失败：子任务 {sub_task_id} 不存在', task_id))
                conn.commit()
                return

            self._log(task_id, f'开始复跑子任务 [{target_st["scenario_name"]}] @ {target_st["device"]}')

            # 前置检查（仅检查该子任务涉及的节点）
            self._pre_check_subtasks([target_st], task_id)

            # 执行该子任务（作为单元素组）
            group_results = self._run_subtask_group(task_id, [target_st])

            # 重新汇总所有子任务（不仅是复跑的这个）
            all_sub_tasks = TaskNodeModel.get_exec_rows_by_task_id(task_id)
            completed_results = []
            for st in all_sub_tasks:
                if st['status'] == 'completed' and st.get('iops') is not None:
                    completed_results.append({
                        'task_node_id': st['id'],
                        'exec_order': st.get('exec_order', 0),
                        'scenario_id': st.get('scenario_id'),
                        'scenario_name': st.get('scenario_name', ''),
                        'node_id': st.get('node_id'),
                        'host': st.get('host', ''),
                        'node_name': st.get('node_name', ''),
                        'device': st.get('device'),
                        'iops': st.get('iops', 0),
                        'bw': st.get('bw', 0),
                        'lat_avg': st.get('lat_avg', 0),
                        'lat_99': st.get('lat_99', 0),
                        'lat_999': st.get('lat_999', 0),
                        'lat_9999': st.get('lat_9999', 0),
                        'lat_max': st.get('lat_max', 0),
                        'fio_bs': st.get('fio_bs', ''),
                        'fio_rw': st.get('fio_rw', ''),
                        'fio_iodepth': st.get('fio_iodepth', 0),
                        'scenario_bs': st.get('scenario_bs', ''),
                        'scenario_rw': st.get('scenario_rw', ''),
                        'scenario_iodepth': st.get('scenario_iodepth', 0),
                    })

            if completed_results:
                # 清除旧汇总，重新计算
                cursor.execute('''
                    UPDATE tasks SET total_iops = NULL, total_bw = NULL,
                    avg_lat = NULL, avg_lat_99 = NULL, avg_lat_999 = NULL,
                    avg_lat_9999 = NULL, avg_lat_max = NULL
                    WHERE id = ?
                ''', (task_id,))
                conn.commit()
                self._aggregate_subtasks(task_id, completed_results, conn, cursor)

            # 更新任务状态
            # 检查任务是否已被用户暂停/停止/取消——如果是，不覆盖状态
            current_task_status = TaskModel.get_status_by_id(task_id)
            if current_task_status in ('paused', 'stopped', 'cancelled', 'pausing', 'stopping', 'cancelling', 'force_stopping', 'force_stopped'):
                self._log(task_id, f'任务状态为 {current_task_status}（用户操作），跳过复跑状态更新')
                return
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            # 检查是否所有子任务都完成了
            # D2 修复:timeout 是终态失败的一种,必须参与聚合,否则有 timeout 子任务的
            # task 会被错误标为 completed(因为 timeout != 'failed' 也 != 'completed')
            _terminal_failed_statuses = {'failed', 'timeout'}
            _sub_tasks = TaskNodeModel.get_exec_rows_by_task_id(task_id)
            all_completed = all(st['status'] == 'completed' for st in _sub_tasks)
            any_failed = any(st['status'] in _terminal_failed_statuses for st in _sub_tasks)

            if all_completed:
                cursor.execute(
                    "UPDATE tasks SET status = 'completed', finished_at = ? WHERE id = ?",
                    (now, task_id))
            elif any_failed:
                cursor.execute(
                    "UPDATE tasks SET status = 'partial_failed', finished_at = ? WHERE id = ?",
                    (now, task_id))
            else:
                cursor.execute(
                    "UPDATE tasks SET status = 'completed', finished_at = ? WHERE id = ?",
                    (now, task_id))

            conn.commit()
            self._log(task_id, f'子任务复跑完成')

        except Exception as e:
            error_msg = str(e)
            cursor.execute(
                "UPDATE tasks SET status = 'partial_failed', error_msg = ? WHERE id = ?",
                (f'复跑失败: {error_msg}', task_id))
            conn.commit()
            self._log(task_id, f'子任务复跑失败: {error_msg}')
        finally:
            conn.close()
            # 关闭本次复跑可能创建的 SSH 连接池（防泄漏）
            try:
                self._ssh_pool_close(task_id)
            except Exception as e:
                logger.warning(f'[rerun] ssh pool close: {str(e)[:80]}')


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
