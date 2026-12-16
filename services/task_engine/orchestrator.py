# -*- coding: utf-8 -*-
"""
任务执行引擎 — 薄编排器

P1-P6 重构后的 orchestrator.py：
- 核心编排逻辑保留（__init__, _log, submit, _run, _run_with_subtasks, _collect_sysinfo）
- 所有功能域方法转发到对应子模块
"""
import json
import threading
import time
from datetime import datetime
from collections import defaultdict

from models.database import get_db_connection
from models.task import TaskModel
from models.task_node import TaskNodeModel
from models.scenario import ScenarioModel
from models.task_scenario import TaskScenarioModel
from services.monitoring.iostat_collector import IostatCollector
from services.task_engine.cancellation import get_token, clear_token
from services.analytics.scenario_expander import build_io_model_key, sort_io_model_keys, RW_LABELS, expand_scenario

import logging
logger = logging.getLogger(__name__)

# ---- P1 拆分：re-import 保持向后兼容 ----
from services.task_engine.thread_registry import (
    _register_thread, _unregister_thread, kill_task_threads,
)
from services.task_engine.utils import (
    _log_ch_error_throttled, _save_fio_output, _load_fio_output, build_model_label,
)
from services.task_engine.ssh_factory import SSHFactory

# ---- P2-P6 拆分：import 子模块 ----
from services.task_engine.fio_command import (
    generate_jobfile, format_fio_command, build_runner_script,
)
from services.task_engine.data_persistence import (
    save_v3_samples_to_db, dual_write_clickhouse,
)
from services.task_engine.incremental_collector import IncrementalCollector
from services.task_engine.quality_gate import run_quality_gates, check_data_consistency
from services.task_engine.result_aggregator import (
    aggregate_subtasks, append_result, aggregate,
)
from services.task_engine.cleanup_service import (
    release_locks_and_cleanup, safe_rm_dir,
    finalize_task_cleanup, finalize_task_cleanup_legacy,
    cleanup_remote_files,
)
from services.task_engine.executor import FioExecutor
from services.task_engine.planner import ExecutionPlanner
from services.task_engine.control import TaskControlService
from services.task_engine.rerun import RerunService
from services.task_engine.legacy import LegacyRunner

TASK_STOPPING_STATES = ('cancelling', 'cancelled', 'pausing', 'paused', 'stopping', 'force_stopping', 'force_stopped')
TASK_CANCEL_STATES = ('cancelling', 'cancelled', 'stopping', 'force_stopping', 'force_stopped')


class TaskEngine:
    """任务执行引擎类 — 薄编排器"""

    # ---- 类常量 ----
    SSH_RETRY_DELAYS = [10, 20, 40, 60, 60]
    MAX_POLL_WAIT_BASE = 600
    MAX_POLL_WAIT_MARGIN = 300
    INCREMENTAL_INTERVAL = 30
    POLL_INTERVAL = 10
    COLLECT_RETRY_COUNT = 5

    def __init__(self):
        self._lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._log_count = 0
        # P2-P6 子模块实例
        self._planner = ExecutionPlanner(log_func=self._log)
        self._executor = FioExecutor(log_func=self._log, lock=self._lock)
        self._control = TaskControlService(log_func=self._log, lock=self._lock)
        self._rerun = RerunService(log_func=self._log, lock=self._lock)
        self._legacy = LegacyRunner(log_func=self._log, lock=self._lock)
        self._incremental_collector = IncrementalCollector(log_func=self._log)

    # ================================================================
    # 核心方法（保留在 orchestrator 中）
    # ================================================================

    def _log(self, task_id, message):
        """追加任务执行日志（线程安全，使用独立连接）

        优化：用 CONCAT 代替 SELECT+UPDATE，避免把整个 progress_log 读到内存。
        progress_log 超过 500KB 时自动截断旧日志，防止无限增长。
        """
        timestamp = datetime.now().strftime('%H:%M:%S')
        log_line = f'[{timestamp}] {message}'
        print(f'[TaskEngine] {log_line}')

        with self._log_lock:
            self._log_count += 1
            conn = get_db_connection()
            try:
                # 用 CONCAT 追加，不读取旧日志到内存
                conn.execute(
                    "UPDATE tasks SET progress_log = CONCAT(IFNULL(progress_log, ''), ?, '\n') WHERE id = ?",
                    (log_line, task_id)
                )
                conn.commit()

                # 定期截断：每 200 条日志检查一次，超过 500KB 时保留最后 500KB
                if self._log_count % 200 == 0:
                    cursor = conn.cursor()
                    cursor.execute("SELECT LENGTH(progress_log) as len FROM tasks WHERE id = ?", (task_id,))
                    row = cursor.fetchone()
                    if row and row['len'] and row['len'] > 500000:
                        conn.execute(
                            "UPDATE tasks SET progress_log = RIGHT(progress_log, 500000) WHERE id = ?",
                            (task_id,)
                        )
                        conn.commit()
            finally:
                conn.close()

    def submit(self, task_id):
        """提交任务到后台线程执行"""
        t = threading.Thread(target=self._run, args=(task_id,), name=f'task-{task_id}')
        t.daemon = False
        _register_thread(task_id, t)
        t.start()

    def _run(self, task_id):
        """后台执行主流程（支持子任务模式）"""
        task = TaskModel.get_by_id(task_id)
        scheduled_at = task.get('scheduled_at') if task else None
        if scheduled_at:
            try:
                if isinstance(scheduled_at, str):
                    scheduled_dt = datetime.strptime(scheduled_at[:19], '%Y-%m-%d %H:%M:%S')
                else:
                    scheduled_dt = scheduled_at
                now = datetime.now()
                wait_seconds = (scheduled_dt - now).total_seconds()
                if wait_seconds > 0:
                    self._log(task_id, f'定时启动：等待 {wait_seconds:.0f} 秒至 {scheduled_dt.strftime("%Y-%m-%d %H:%M:%S")}')
                    TaskModel.update_status(task_id, 'scheduled')
                    while wait_seconds > 0:
                        sleep_secs = min(wait_seconds, 10)
                        time.sleep(sleep_secs)
                        cur_task = TaskModel.get_by_id(task_id)
                        if cur_task and cur_task['status'] in ('cancelled', 'cancelling'):
                            self._log(task_id, '定时等待期间任务被取消')
                            return
                        if not cur_task or cur_task['status'] not in ('scheduled', 'pending'):
                            self._log(task_id, f'定时等待期间任务状态变更为 {cur_task["status"] if cur_task else "None"}，退出')
                            return
                        now = datetime.now()
                        wait_seconds = (scheduled_dt - now).total_seconds()
                    self._log(task_id, f'定时启动时间到达，开始执行')
                else:
                    self._log(task_id, f'定时启动时间 {scheduled_dt.strftime("%Y-%m-%d %H:%M:%S")} 已过，立即执行')
            except Exception as e:
                self._log(task_id, f'定时启动解析异常: {e}，立即执行')

        self._log(task_id, '任务开始执行')

        conn = get_db_connection()
        cursor = conn.cursor()

        try:
            all_task_nodes = TaskNodeModel.get_by_task_id(task_id)
            exec_rows = [tn for tn in all_task_nodes if tn.get('scenario_id', 0) != 0 or (tn.get('scenario_id', 0) == 0 and tn.get('fio_bs', ''))]
            reg_rows = [tn for tn in all_task_nodes if tn.get('scenario_id', 0) == 0 and not tn.get('fio_bs', '')]

            if exec_rows:
                exec_node_ids = set(st['node_id'] for st in exec_rows if st.get('status') != 'abandoned')
                reg_node_ids = set(tn['node_id'] for tn in reg_rows)
                missing_node_ids = reg_node_ids - exec_node_ids
                if missing_node_ids:
                    self._log(task_id, f'注册节点 {missing_node_ids} 无执行行，补充展开')
                    scenario_ids = self._get_scenario_ids(task_id)
                    existing_keys = set((st['node_id'], st['scenario_id']) for st in exec_rows if st.get('status') != 'abandoned')
                    bulk_rows = self._expand_scenario_rows(
                        task_id, reg_rows, scenario_ids,
                        existing_keys=existing_keys, include_node_ids=missing_node_ids)
                    if bulk_rows:
                        TaskNodeModel.bulk_create(bulk_rows)
                        self._log(task_id, f'补充批量展开 {len(bulk_rows)} 个执行行完成')
                    exec_rows = TaskNodeModel.get_exec_rows_by_task_id(task_id)

                for st in exec_rows:
                    if not st.get('scenario_name') and st.get('fio_bs'):
                        iodepth_val = st.get('fio_iodepth', 0) or 0
                        st['scenario_name'] = f"{st['fio_bs']}_{st['fio_rw']}_{iodepth_val}D"

                pending_sub_tasks = [st for st in exec_rows if st.get('status') not in ('completed', 'stopped', 'abandoned')]
                if pending_sub_tasks:
                    self._log(task_id, f'子任务总数 {len(exec_rows)}，待执行 {len(pending_sub_tasks)}（跳过 {len(exec_rows) - len(pending_sub_tasks)} 个已完成/已停止）')
                    exec_rows = pending_sub_tasks
                else:
                    self._log(task_id, '所有子任务已完成，直接汇总')
                    self._finalize_task_cleanup(task_id, exec_rows, [], [])
                    TaskModel.update_status(task_id, 'completed')
                    return
                self._run_with_subtasks(task_id, exec_rows, conn, cursor)
            elif reg_rows:
                scenario_ids = self._get_scenario_ids(task_id)
                if scenario_ids:
                    bulk_rows = self._expand_scenario_rows(task_id, reg_rows, scenario_ids, cumulative=True)
                    if bulk_rows:
                        TaskNodeModel.bulk_create(bulk_rows)
                        self._log(task_id, f'批量展开 {len(bulk_rows)} 个执行行完成')
                    exec_rows = TaskNodeModel.get_exec_rows_by_task_id(task_id)
                    if exec_rows:
                        self._run_with_subtasks(task_id, exec_rows, conn, cursor)
                        return
                self._log(task_id, '注册节点存在但无IO用例，无法展开执行行：请先添加IO用例（场景）')
                TaskModel.update_status(task_id, 'failed', '没有子任务，请先添加IO用例和测试节点')
                return
            else:
                self._run_legacy(task_id, conn, cursor)

        except Exception as e:
            error_msg = str(e)
            TaskModel.update_status(task_id, 'failed', error_msg)
            self._log(task_id, f'任务执行失败: {error_msg}')
        finally:
            try:
                conn.close()
            except Exception as e:
                logger.warning(f'[orchestrator] DB close: {str(e)[:80]}')
            # 关闭任务级 SSH 连接池（所有路径统一收口，防止连接泄漏）
            try:
                self._ssh_pool_close(task_id)
            except Exception as e:
                logger.warning(f'[orchestrator] ssh pool close: {str(e)[:80]}')
            current_thread = threading.current_thread()
            _unregister_thread(task_id, current_thread)
            clear_token(task_id)

    def _run_with_subtasks(self, task_id, sub_tasks, conn, cursor):
        """子任务模式执行（Handler Chain 编排）"""
        from services.task_engine.handlers.base import HandlerContext, HandlerChain
        from services.task_engine.handlers.init_handler import InitHandler
        from services.task_engine.handlers.pre_check_handler import PreCheckHandler
        from services.task_engine.handlers.bin_replace_handler import BinReplaceHandler, BinRestoreHandler
        from services.task_engine.handlers.dt_param_handler import DtParamHandler
        from services.task_engine.handlers.sysinfo_handler import SysinfoHandler
        from services.task_engine.handlers.test_execute_handler import TestExecuteHandler
        from services.task_engine.handlers.aggregate_handler import AggregateHandler
        from services.task_engine.handlers.cleanup_handler import CleanupHandler
        from services.task_engine.handlers.complete_handler import CompleteHandler

        ctx = HandlerContext(task_id, sub_tasks)
        ctx.set_log_func(self._log)
        ctx.set('engine', self)
        ctx.set('conn', conn)
        ctx.set('cursor', cursor)

        chain = HandlerChain([
            InitHandler(),
            PreCheckHandler(),
            BinReplaceHandler(),
            DtParamHandler(),
            SysinfoHandler(),
            TestExecuteHandler(),
            AggregateHandler(),
            CleanupHandler(),
            BinRestoreHandler(),
            CompleteHandler(),
        ])
        chain.execute(ctx)

    @staticmethod
    def _collect_sysinfo(task_id, sub_tasks, ctx):
        """系统信息采集（SysinfoHandler 内部逻辑）"""
        from services.task_engine.handlers.sysinfo_handler import SysinfoHandler
        handler = SysinfoHandler()
        handler.execute(ctx)

    # ================================================================
    # P1 转发方法（SSHFactory）
    # ================================================================

    @staticmethod
    def _build_ssh(st):
        return SSHFactory.build_ssh(st)

    def _connect_with_retry(self, st, task_id=None, label=''):
        return SSHFactory.connect_with_retry(st, max_attempts=5, task_id=task_id, label=label, log_func=self._log)

    @staticmethod
    def detect_fio_version(ssh, fio_path='fio'):
        return SSHFactory.detect_fio_version(ssh, fio_path)

    # ================================================================
    # P2a 转发方法（fio_command）
    # ================================================================

    @staticmethod
    def _generate_jobfile(scenario, devices, per_job_reporting=False):
        return generate_jobfile(scenario, devices, per_job_reporting)

    @staticmethod
    def _format_fio_command(jobfile_content, fio_path='fio', extra_flags=''):
        return format_fio_command(jobfile_content, fio_path, extra_flags)

    @staticmethod
    def _build_runner_script(fio_path, jobfile_path, subtask_dir, is_v3,
                             done_file=None, rc_file=None, log_file=None,
                             interval_file=None, json_file=None,
                             stderr_file=None, status_file=None, pid_file=None):
        return build_runner_script(fio_path, jobfile_path, subtask_dir, is_v3,
                                   done_file, rc_file, log_file,
                                   interval_file, json_file,
                                   stderr_file, status_file, pid_file)

    # ================================================================
    # P2b 转发方法（data_persistence）
    # ================================================================

    def _save_v3_samples_to_db(self, task_id, st, parsed_samples, start_ts, device):
        return save_v3_samples_to_db(task_id, st, parsed_samples, start_ts, device, log_func=self._log)

    def _dual_write_clickhouse(self, task_id, st, ch_rows, sample_conn, label=''):
        return dual_write_clickhouse(task_id, st, ch_rows, sample_conn, label, log_func=self._log)

    # ================================================================
    # P3a 转发方法（incremental_collector）
    # ================================================================

    def _collect_incremental_status_interval(self, task_id, ssh, status_interval_log_path,
                                              last_status_offset, job_subtask_map, incremental_interval=None):
        collector = getattr(self, '_incremental_collector', None)
        if collector is None:
            collector = IncrementalCollector(log_func=getattr(self, '_log', lambda *a: None))
            self._incremental_collector = collector
        collector._log_func = getattr(self, '_log', None)
        return collector.collect_incremental_status_interval(
            task_id, ssh, status_interval_log_path,
            last_status_offset, job_subtask_map)

    @staticmethod
    def _read_status_delta(ssh, log_path, last_offset):
        return IncrementalCollector.read_status_delta(ssh, log_path, last_offset)

    @staticmethod
    def _calc_instant_metrics(job, st_map):
        return IncrementalCollector.calc_instant_metrics(job, st_map)

    def _write_latency_samples(self, task_id, rows):
        collector = getattr(self, '_incremental_collector', None)
        if collector is None:
            collector = IncrementalCollector(log_func=getattr(self, '_log', lambda *a: None))
            self._incremental_collector = collector
        collector._log_func = getattr(self, '_log', None)
        return collector.write_latency_samples(task_id, rows)

    def _fill_zero_samples(self, task_id, job_subtask_map, no_data_count, incremental_interval):
        collector = getattr(self, '_incremental_collector', None)
        if collector is None:
            collector = IncrementalCollector(log_func=getattr(self, '_log', lambda *a: None))
            self._incremental_collector = collector
        collector._log_func = getattr(self, '_log', None)
        return collector.fill_zero_samples(
            task_id, job_subtask_map, no_data_count, incremental_interval)

    # ================================================================
    # P3b 转发方法（quality_gate）
    # ================================================================

    def _run_quality_gates(self, task_id, st, sub_summary, fidelity, parser_version, fio_version):
        return run_quality_gates(task_id, st, sub_summary, fidelity, parser_version, fio_version,
                                  log_func=self._log)

    def _check_data_consistency(self, sub_task_id, task_id):
        return check_data_consistency(sub_task_id, task_id, log_func=self._log)

    # ================================================================
    # P3c 转发方法（result_aggregator）
    # ================================================================

    def _aggregate_subtasks(self, task_id, all_results, conn, cursor):
        return aggregate_subtasks(task_id, all_results, conn, cursor, log_func=self._log)

    def _append_result(self, results, st, device, summary):
        return append_result(results, st, device, summary, lock=self._lock)

    @staticmethod
    def _aggregate(raw_results, test_model):
        return aggregate(raw_results, test_model)

    # ================================================================
    # P3d 转发方法（cleanup_service）
    # ================================================================

    def _release_locks_and_cleanup(self, task_id, dlm, node_id, devices,
                                   ssh, st_or_sts, status='completed',
                                   cleanup=True, close_ssh=True):
        return release_locks_and_cleanup(task_id, dlm, node_id, devices,
                                         ssh, st_or_sts, status, cleanup, close_ssh,
                                         log_func=self._log)

    def _safe_rm_dir(self, ssh, dir_path):
        return safe_rm_dir(ssh, dir_path, log_func=self._log)

    # ================================================================
    # 任务级 SSH 连接池（转发给 FioExecutor，2026-11-24 性能优化）
    # ================================================================

    def _ssh_pool_checkout(self, task_id, st, label=''):
        return self._executor._ssh_pool_checkout(task_id, st, label=label)

    def _ssh_pool_checkin(self, task_id, node_id, ssh):
        return self._executor._ssh_pool_checkin(task_id, node_id, ssh)

    def _ssh_pool_close(self, task_id):
        return self._executor._ssh_pool_close(task_id)

    def _finalize_task_cleanup(self, task_id, sub_tasks, group_errors, all_results):
        return finalize_task_cleanup(task_id, sub_tasks, group_errors, all_results, log_func=self._log)

    def _finalize_task_cleanup_legacy(self, task_id, task_nodes, errors, results):
        return finalize_task_cleanup_legacy(task_id, task_nodes, errors, results, log_func=self._log)

    def _cleanup_remote_files(self, ssh, st, status='completed'):
        return cleanup_remote_files(ssh, st, status, log_func=self._log)

    # ================================================================
    # P4a 转发方法（executor）
    # ================================================================

    def _run_subtask_group(self, task_id, group):
        # 同步 iostat_collectors 到 FioExecutor（test_execute_handler 设置在 self 上）
        if hasattr(self, '_iostat_collectors') and self._iostat_collectors:
            self._executor._iostat_collectors = self._iostat_collectors
            self._log(task_id, f'[orchestrator] _iostat_collectors synced: {list(self._iostat_collectors.keys())}')
        else:
            self._log(task_id, f'[orchestrator] _iostat_collectors empty, iostat will not work')
        return self._executor._run_subtask_group(task_id, group)

    def _poll_until_done(self, task_id, st, subtask_dir, runtime, ssh,
                         status_file, done_file, rc_file, log_file,
                         interval_file, json_file, stderr_file, pid_file,
                         fio_version, is_v3=True):
        return self._executor._poll_until_done(
            task_id, st, subtask_dir, runtime, ssh,
            status_file, done_file, rc_file, log_file,
            interval_file, json_file, stderr_file, pid_file,
            fio_version, is_v3)

    def _run_precondition(self, task_id, device, scenario, ssh, subtask_dir=None):
        executor = getattr(self, '_executor', None)
        if executor is None:
            executor = FioExecutor(log_func=getattr(self, '_log', lambda *a: None), lock=getattr(self, '_lock', threading.Lock()))
            self._executor = executor
        executor._log_func = getattr(self, '_log', None)
        return executor._run_precondition(task_id, device, scenario, ssh, subtask_dir)

    def _run_warmup(self, task_id, device, scenario, ssh, sub_task_label, subtask_dir):
        return self._executor._run_warmup(task_id, device, scenario, ssh, sub_task_label, subtask_dir)

    def _collect_stopped_data(self, task_id, st, subtask_id, subtask_dir,
                              conn, cursor, reason_label='stopped',
                              reason_text='stopped by user',
                              mark_no_data_cancelled=False):
        return self._executor._collect_stopped_data(
            task_id, st, subtask_id, subtask_dir,
            conn, cursor, reason_label, reason_text, mark_no_data_cancelled)

    # ================================================================
    # P4b 转发方法（planner）
    # ================================================================

    def _get_scenario_ids(self, task_id):
        return self._planner._get_scenario_ids(task_id)

    @staticmethod
    def _split_devices(devices):
        return ExecutionPlanner._split_devices(devices)

    def _build_exec_row(self, task_id, sid, node_id, device, combo, scenario_obj, exec_order):
        return self._planner._build_exec_row(task_id, sid, node_id, device, combo, scenario_obj, exec_order)

    def _expand_scenario_rows(self, task_id, reg_rows, scenario_ids, existing_keys=None,
                              exec_order_offset=0, cumulative=False, include_node_ids=None):
        return self._planner._expand_scenario_rows(
            task_id, reg_rows, scenario_ids, existing_keys,
            exec_order_offset, cumulative, include_node_ids)

    def _pre_check_subtasks(self, sub_tasks, task_id):
        return self._planner._pre_check_subtasks(sub_tasks, task_id)

    # ================================================================
    # P5a 转发方法（control）
    # ================================================================

    def cancel(self, task_id):
        return self._control.cancel(task_id)

    def force_stop(self, task_id):
        return self._control.force_stop(task_id)

    def stop_task(self, task_id):
        return self._control.stop_task(task_id)

    def pause(self, task_id):
        return self._control.pause(task_id)

    def _terminate_and_collect(self, task_id, mode='cancel'):
        return self._control._terminate_and_collect(task_id, mode)

    def _collect_paused_data(self, task_id, st, subtask_id, subtask_dir,
                             conn, cursor, reason_label='paused',
                             reason_text='paused by user'):
        return self._control._collect_paused_data(
            task_id, st, subtask_id, subtask_dir, conn, cursor,
            reason_label, reason_text)

    # ================================================================
    # P5b 转发方法（rerun）
    # ================================================================

    def _rerun_single_subtask(self, task_id, sub_task_id):
        return self._rerun._rerun_single_subtask(task_id, sub_task_id)

    # ================================================================
    # P6a 转发方法（legacy）
    # ================================================================

    def _run_legacy(self, task_id, conn, cursor):
        return self._legacy._run_legacy(task_id, conn, cursor)

    def _pre_check(self, task_nodes, cursor, task_id=None):
        return self._legacy._pre_check(task_nodes, cursor, task_id)

    def _run_fio(self, task, task_nodes, task_id=None):
        return self._legacy._run_fio(task, task_nodes, task_id)