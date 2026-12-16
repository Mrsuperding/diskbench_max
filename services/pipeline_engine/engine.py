# -*- coding: utf-8 -*-
"""
流水线 DAG 调度引擎

核心流程：
1. 触发 → 创建 pipeline_run + 所有 node_run（status=pending）
2. 入度计算 → 前置节点全部 success 的 pending 节点进入可执行队列
3. 并发执行 → ThreadPoolExecutor 并发拉起可执行节点
4. 完成回调 → 更新状态 → 重新计算入度 → 新的可执行节点入队
5. 失败策略 → abort(终止下游) / skip(跳过继续) / retry(重试N次)
6. 流水线结束 → 所有节点终态 → pipeline_run 标记完成
"""
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from models import (
    PipelineRunModel, PipelineNodeRunModel,
    PipelineNodeModel, PipelineEdgeModel, PipelineModel,
)
from models.database import get_db_connection

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=8)
_executor_shutdown = False
_active_runs = {}   # run_id -> {'cancel': bool, 'pause': bool, 'epoch': int}
_active_lock = threading.Lock()
_run_epoch = {}    # run_id -> 最新代次（resume 后旧 _execute 线程 finally 不再误清新条目）


class PipelineEngine:

    @staticmethod
    def start(run_id):
        with _active_lock:
            epoch = _run_epoch.get(run_id, 0) + 1
            _run_epoch[run_id] = epoch
            _active_runs[run_id] = {'cancel': False, 'pause': False, 'epoch': epoch}
        # 先检查 scheduled_at：有未来时间则设 scheduled，否则设 running
        run = PipelineRunModel.get_by_id(run_id)
        scheduled_at = run.get('scheduled_at') if run else None
        initial_status = 'running'
        if scheduled_at:
            if isinstance(scheduled_at, str):
                try:
                    scheduled_dt = datetime.strptime(scheduled_at[:19], '%Y-%m-%d %H:%M:%S')
                except (ValueError, TypeError):
                    scheduled_dt = None
            else:
                scheduled_dt = scheduled_at
            if scheduled_dt and (scheduled_dt - datetime.now()).total_seconds() > 0:
                initial_status = 'scheduled'
        PipelineRunModel.update_status(run_id, initial_status)
        threading.Thread(target=PipelineEngine._execute, args=(run_id,), daemon=True).start()

    @staticmethod
    def cancel(pipeline_id):
        with _active_lock:
            found_active = False
            for rid, info in list(_active_runs.items()):
                run = PipelineRunModel.get_by_id(rid)
                if run and run['pipeline_id'] == pipeline_id:
                    info['cancel'] = True
                    found_active = True
            if not found_active:
                logger.info("Pipeline cancel: pipeline_id=%d, no active_runs entry (thread may have exited), relying on DB-driven cancellation", pipeline_id)

        # 直接从 DB 查所有非终态的 run（不依赖 get_running_by_pipeline，避免内存与 DB 不一致）
        conn = get_db_connection()
        try:
            non_terminal_runs = conn.execute(
                "SELECT id FROM pipeline_runs WHERE pipeline_id = ? AND status NOT IN ('success','failed','cancelled','partial','paused','force_stopped')",
                (pipeline_id,)
            ).fetchall()
        finally:
            conn.close()

        for row in non_terminal_runs:
            run_id = row['id'] if hasattr(row, 'keys') else row[0]
            node_runs = PipelineNodeRunModel.get_by_run(run_id)
            for nr in node_runs:
                if nr['status'] == 'running':
                    PipelineEngine._cancel_running_node(run_id, nr, pause=False)
                    PipelineNodeRunModel.update_status(nr['id'], 'cancelled', error_msg='pipeline_cancelled')
                    logger.info("Pipeline cancel: node_run %d (node %d) cancelled", nr['id'], nr['node_id'])

            # 批量更新所有未完成节点为 cancelled
            conn2 = get_db_connection()
            try:
                conn2.execute(
                    "UPDATE pipeline_node_runs SET status = 'cancelled', finished_at = CURRENT_TIMESTAMP, "
                    "error_msg = COALESCE(error_msg, 'pipeline_cancelled') "
                    "WHERE run_id = ? AND status NOT IN ('success','failed','skipped','cancelled','force_stopped')",
                    (run_id,)
                )
                conn2.execute(
                    "UPDATE pipeline_runs SET status = 'cancelled', finished_at = CURRENT_TIMESTAMP WHERE id = ? AND status NOT IN ('cancelled')",
                    (run_id,)
                )
                conn2.commit()
            finally:
                conn2.close()

    @staticmethod
    def pause(pipeline_id):
        with _active_lock:
            for rid, info in list(_active_runs.items()):
                run = PipelineRunModel.get_by_id(rid)
                if run and run['pipeline_id'] == pipeline_id:
                    info['pause'] = True

        conn = get_db_connection()
        try:
            non_terminal_runs = conn.execute(
                "SELECT id FROM pipeline_runs WHERE pipeline_id = ? AND status NOT IN ('success','failed','cancelled','partial','paused','force_stopped')",
                (pipeline_id,)
            ).fetchall()
        finally:
            conn.close()

        for row in non_terminal_runs:
            run_id = row['id'] if hasattr(row, 'keys') else row[0]
            PipelineRunModel.update_status(run_id, 'pausing')

            node_runs = PipelineNodeRunModel.get_by_run(run_id)
            for nr in node_runs:
                if nr['status'] != 'running':
                    continue
                # 修复"暂停不传导"：检查底层任务是否真的停了。
                # 旧实现无条件把 node_run 置 paused——即使任务级 pause 失败
                # （如状态门拒绝/异常），流水线显示"已暂停"但任务真身继续跑。
                ok = PipelineEngine._cancel_running_node(run_id, nr, pause=True)
                if ok:
                    PipelineNodeRunModel.update_status(nr['id'], 'paused', error_msg='pipeline_paused')
                    logger.info("Pipeline pause: node_run %d (node %d) paused", nr['id'], nr['node_id'])
                else:
                    PipelineNodeRunModel.update_status(nr['id'], 'paused', error_msg='pipeline_pause_degraded:task_stopped')
                    logger.warning("Pipeline pause: node_run %d (node %d) pause degraded to stop_task", nr['id'], nr['node_id'])

            PipelineRunModel.update_status(run_id, 'paused')
            logger.info("Pipeline pause: pipeline_id=%d run_id=%d paused", pipeline_id, run_id)

    @staticmethod
    def resume(run_id):
        run = PipelineRunModel.get_by_id(run_id)
        if not run or run['status'] not in ('paused', 'cancelled', 'failed', 'partial', 'force_stopped'):
            return False, f'流水线运行 {run_id} 状态为 {run["status"] if run else "不存在"}，无法恢复'

        conn = get_db_connection()
        try:
            # 恢复非成功节点为 pending。
            # skipped 节点按原因区分（修复"失败后无法继续"的主根因）：
            # - aborted_upstream（上游 abort 失败被级联跳过）→ 重臂为 pending，
            #   上游重跑成功后能继续执行，不再静默丢失下游
            # - parallel_race_cancelled / 失败策略 skip → 保持 skipped 不重跑
            conn.execute(
                "UPDATE pipeline_node_runs SET status = 'pending', finished_at = NULL, error_msg = NULL "
                "WHERE run_id = ? AND (status NOT IN ('success', 'skipped') "
                "  OR (status = 'skipped' AND error_msg = 'aborted_upstream'))",
                (run_id,)
            )
            conn.commit()
        finally:
            conn.close()

        PipelineEngine.start(run_id)
        logger.info("Pipeline resume: run_id=%d resumed from %s", run_id, run['status'])
        return True, None

    @staticmethod
    def _is_cancelled(run_id):
        with _active_lock:
            info = _active_runs.get(run_id)
            if not info:
                return True
            return info['cancel'] or info['pause']

    @staticmethod
    def _execute(run_id):
        global _executor_shutdown
        if _executor_shutdown:
            _executor_shutdown = False
            logger.info("Pipeline _execute: run_id=%d, resetting _executor_shutdown flag", run_id)
        # 记录本线程的代次：resume 后旧线程 finally 只清理自己代的条目，
        # 不再误 pop 新线程的 _active_runs（避免新 run 被判 cancelled）
        with _active_lock:
            my_epoch = (_active_runs.get(run_id) or {}).get('epoch')
        logger.info("Pipeline _execute start: run_id=%d, epoch=%s", run_id, my_epoch)
        try:
            # 定时执行：如果 scheduled_at 设定在未来，等待到指定时间
            run = PipelineRunModel.get_by_id(run_id)
            scheduled_at = run.get('scheduled_at') if run else None
            if scheduled_at:
                if isinstance(scheduled_at, str):
                    try:
                        scheduled_dt = datetime.strptime(scheduled_at[:19], '%Y-%m-%d %H:%M:%S')
                    except (ValueError, TypeError):
                        scheduled_dt = None
                else:
                    scheduled_dt = scheduled_at
                if scheduled_dt:
                    now = datetime.now()
                    wait_seconds = (scheduled_dt - now).total_seconds()
                    if wait_seconds > 0:
                        PipelineRunModel.update_status(run_id, 'scheduled')
                        logger.info("Pipeline _execute: run_id=%d scheduled at %s, waiting %.0f seconds", run_id, scheduled_dt.strftime('%Y-%m-%d %H:%M:%S'), wait_seconds)
                        waited = 0
                        while waited < wait_seconds:
                            if PipelineEngine._is_cancelled(run_id):
                                logger.info("Pipeline _execute: run_id=%d cancelled during scheduled wait", run_id)
                                return
                            time.sleep(min(5, wait_seconds - waited))
                            waited += 5
                        logger.info("Pipeline _execute: run_id=%d scheduled time reached, starting", run_id)
                        PipelineRunModel.update_status(run_id, 'running')
                    else:
                        logger.info("Pipeline _execute: run_id=%d scheduled_at already passed, starting immediately", run_id)
                        PipelineRunModel.update_status(run_id, 'running')

            # 持续调度模式：不阻塞在 as_completed 上，每秒轮询 ready 节点 + 收割已完成 future
            futures = {}  # {future: node_info}
            while not PipelineEngine._is_cancelled(run_id):
                # 1. 收割已完成的 future（非阻塞）
                done_futures = [f for f in futures if f.done()]
                for f in done_futures:
                    node_info = futures.pop(f)
                    try:
                        result = f.result()
                    except Exception as e:
                        result = {'status': 'failed', 'error_msg': str(e)}
                        logger.exception("Pipeline node %s failed", node_info.get('name'))
                    logger.info("Pipeline _execute: run_id=%d, node '%s' finished with status=%s",
                                run_id, node_info.get('name'), result.get('status'))
                    PipelineEngine._on_node_finished(run_id, node_info, result)

                # 2. 查询新的 ready 节点
                ready = PipelineNodeRunModel.get_ready_nodes(run_id)
                if ready:
                    for node_info in ready:
                        if _executor_shutdown:
                            break
                        node_run_id = node_info['node_run_id']
                        PipelineNodeRunModel.update_status(node_run_id, 'running')
                        logger.info("Pipeline _execute: run_id=%d, submitting node '%s' (node_run_id=%d, type=%s)",
                                    run_id, node_info.get('name'), node_run_id, node_info.get('task_type'))
                        try:
                            f = _executor.submit(PipelineEngine._execute_node, run_id, node_info)
                            futures[f] = node_info
                        except RuntimeError:
                            PipelineNodeRunModel.update_status(node_run_id, 'failed', error_msg='executor已关闭')
                            _executor_shutdown = True
                            break
                # 3. 没有 ready 节点
                if not ready:
                    if not futures and not PipelineNodeRunModel.has_pending_or_running(run_id):
                        logger.info("Pipeline _execute: run_id=%d, no ready nodes, no in-flight futures, no pending/running, breaking", run_id)
                        break
                    # 有在运行的 future 或有 pending 节点，等待 1 秒后重新轮询
                    threading.Event().wait(1)
            summary = PipelineNodeRunModel.get_run_summary(run_id)
            has_failed = summary.get('failed', 0) > 0 or summary.get('force_stopped', 0) > 0
            has_success = summary.get('success', 0) > 0
            logger.info("Pipeline _execute: run_id=%d, while loop exited, summary=%s, has_failed=%s, has_success=%s",
                        run_id, summary, has_failed, has_success)
            with _active_lock:
                info = _active_runs.get(run_id)
                is_paused = info and info.get('pause') and not info.get('cancel')
            if is_paused:
                logger.info("Pipeline _execute: run_id=%d, paused, skipping status update", run_id)
                pass
            elif PipelineEngine._is_cancelled(run_id):
                logger.info("Pipeline _execute: run_id=%d, updating status to cancelled", run_id)
                PipelineRunModel.update_status(run_id, 'cancelled')
            elif has_failed and not has_success:
                logger.info("Pipeline _execute: run_id=%d, updating status to failed", run_id)
                PipelineRunModel.update_status(run_id, 'failed')
            elif has_failed:
                logger.info("Pipeline _execute: run_id=%d, updating status to partial", run_id)
                PipelineRunModel.update_status(run_id, 'partial')
            else:
                logger.info("Pipeline _execute: run_id=%d, updating status to success", run_id)
                PipelineRunModel.update_status(run_id, 'success')
        except Exception as e:
            logger.exception("Pipeline run %d crashed", run_id)
            PipelineRunModel.update_status(run_id, 'failed', error_msg=str(e))
        finally:
            with _active_lock:
                # 代次一致才清理：resume 后新线程的条目不能被旧线程误删
                current = _active_runs.get(run_id)
                if my_epoch is None or not current or current.get('epoch') == my_epoch:
                    _active_runs.pop(run_id, None)
                    if my_epoch is not None:
                        _run_epoch.pop(run_id, None)
            logger.info("Pipeline _execute done: run_id=%d, epoch=%s", run_id, my_epoch)

    @staticmethod
    def _execute_node(run_id, node_info):
        task_type = node_info['task_type']
        task_config = node_info.get('task_config') or '{}'
        timeout = node_info.get('timeout_seconds') or 3600
        retry_count = node_info.get('retry_count') or 0
        failure_strategy = node_info.get('failure_strategy') or 'skip'
        node_id = node_info['node_id']
        node_run_id = node_info['node_run_id']
        if PipelineEngine._is_cancelled(run_id):
            return {'status': 'skipped'}
        config = json.loads(task_config) if isinstance(task_config, str) else task_config
        config['run_id'] = run_id
        config['node_run_id'] = node_run_id
        if task_type == 'script_execution':
            node_name = node_info.get('name', 'unknown')
            run_info = PipelineRunModel.get_by_id(run_id)
            pipeline_id = run_info.get('pipeline_id') if run_info else None
            pipeline_info = PipelineModel.get_by_id(pipeline_id) if pipeline_id else None
            pipeline_name = pipeline_info.get('name', '') if pipeline_info else ''
            config['node_run_id'] = node_run_id
            config['pipeline_id'] = pipeline_id
            config['pipeline_name'] = pipeline_name
            config['run_id'] = run_id
            config['pipeline_node_id'] = node_id
            config['node_name'] = node_name
        attempts = retry_count + 1
        last_error = None
        for attempt in range(attempts):
            if PipelineEngine._is_cancelled(run_id):
                return {'status': 'skipped'}
            try:
                if attempt > 0:
                    PipelineNodeRunModel.increment_retry(node_run_id)
                    PipelineNodeRunModel.update_status(node_run_id, 'running')
                result = PipelineEngine._dispatch_task(task_type, config, timeout)
                if result.get('success', False):
                    return {'status': 'success', 'data': result}
                last_error = result.get('error_msg', 'Unknown error')
            except Exception as e:
                last_error = str(e)
                logger.warning("Node %s attempt %d/%d failed: %s", node_info.get('name'), attempt + 1, attempts, e)
        if failure_strategy == 'skip':
            return {'status': 'skipped', 'error_msg': last_error}
        return {'status': 'failed', 'error_msg': last_error}

    @staticmethod
    def _dispatch_task(task_type, config, timeout):
        if task_type == 'fio_test':
            return PipelineEngine._run_fio_test(config, timeout)
        elif task_type == 'ssh_command':
            return PipelineEngine._run_ssh_command(config, timeout)
        elif task_type == 'env_check':
            return PipelineEngine._run_env_check(config, timeout)
        elif task_type == 'data_summary':
            return PipelineEngine._run_data_summary(config, timeout)
        elif task_type == 'script_execution':
            return PipelineEngine._run_script_execution(config, timeout)
        else:
            return {'success': False, 'error_msg': f'Unknown task type: {task_type}'}

    @staticmethod
    def _run_fio_test(config, timeout):
        """执行 FIO 测试：只有已完成(completed)的任务才克隆后运行，其余状态直接运行原任务"""
        try:
            task_id = config.get('task_id')
            if not task_id:
                return {'success': False, 'error_msg': 'Missing task_id in node config'}
            conn = get_db_connection()
            try:
                task = conn.execute('SELECT * FROM tasks WHERE id = %s', (task_id,)).fetchone()
                if not task:
                    return {'success': False, 'error_msg': f'Task {task_id} not found'}
                task_status = task['status'] if 'status' in task.keys() else 'pending'
            finally:
                conn.close()

            terminal_statuses = ('completed', 'failed', 'cancelled', 'timeout', 'partial_failed', 'stopped', 'force_stopped', 'paused', 'pausing')
            resumed_by_service = False
            if task_status == 'completed':
                run_task_id = PipelineEngine._clone_task(task_id, task)
                cloned = True
            elif task_status in terminal_statuses:
                run_task_id = task_id
                cloned = False
                # 复用任务级 resume 语义（修复"流水线重跑抹掉子任务断点"）：
                # 保留已完成/已停止子任务及其数据，只重跑未完成部分。
                # 对照旧实现：把 tasks + 所有 task_nodes 一刀切重置 pending，
                # 子任务级断点被抹掉、整任务从头重跑。
                from services.task_rerun_service import TaskRerunService
                if task_status == 'pausing':
                    # pausing 不在可恢复状态集：先 stop 收敛到终态再 resume
                    try:
                        from services.task_engine.orchestrator import TaskEngine
                        TaskEngine().stop_task(task_id)
                    except Exception as e:
                        logger.warning("Pipeline _run_fio_test: stop pausing task %d failed: %s", task_id, e)
                result = TaskRerunService.resume(task_id)
                if not result.get('success'):
                    return {'success': False, 'error_msg': f'Task {task_id} resume failed: {result.get("message")}'}
                # TaskRerunService.resume 内部已完成提交，不再重复 submit
                resumed_by_service = True
            else:
                run_task_id = task_id
                cloned = False

            if not resumed_by_service:
                from services import TaskEngine
                engine = TaskEngine()
                engine.submit(run_task_id)

            node_run_id = config.get('node_run_id')
            if node_run_id:
                PipelineNodeRunModel.update_actual_task_id(node_run_id, run_task_id)
                logger.info("Pipeline _run_fio_test: node_run_id=%s, actual_task_id=%d, cloned=%s", node_run_id, run_task_id, cloned)

            import time as _time
            poll_interval = 3
            deadline = _time.time() + timeout
            while _time.time() < deadline:
                if PipelineEngine._is_cancelled(config.get('run_id', 0)):
                    return {'success': False, 'error_msg': 'pipeline_cancelled'}
                conn = get_db_connection()
                try:
                    conn.commit()
                    row = conn.execute('SELECT status FROM tasks WHERE id = %s', (run_task_id,)).fetchone()
                finally:
                    conn.close()
                if not row:
                    return {'success': False, 'error_msg': f'Task {run_task_id} disappeared'}
                current_status = row['status'] if 'status' in row.keys() else 'pending'
                if current_status in terminal_statuses:
                    if current_status == 'completed':
                        return {'success': True, 'task_id': run_task_id, 'cloned': cloned}
                    elif current_status == 'paused':
                        return {'success': False, 'error_msg': 'pipeline_paused'}
                    else:
                        return {'success': False, 'error_msg': f'Task {run_task_id} ended with status: {current_status}'}
                _time.sleep(poll_interval)
            return {'success': False, 'error_msg': f'Task {run_task_id} timed out after {timeout}s'}
        except Exception as e:
            logger.exception("Pipeline _run_fio_test failed")
            return {'success': False, 'error_msg': str(e)}

    @staticmethod
    def _clone_task(task_id, task):
        conn = get_db_connection()
        try:
            clone_name = f'{task["name"]}_pipeline' if not task["name"].endswith('_pipeline') else f'{task["name"]}_2'
            cursor = conn.execute(
                'INSERT INTO tasks (name, scenario_id, status, created_at, workspace_id) VALUES (?, ?, ?, ?, ?)',
                (clone_name, task['scenario_id'], 'pending',
                 datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                 task['workspace_id'] if 'workspace_id' in task.keys() else None))
            run_task_id = cursor.lastrowid
            # 注册行/执行行判定与 orchestrator._run 保持一致：
            # - 注册行：scenario_id=0 且无 fio_bs（节点+设备型，运行时按场景展开）
            # - 执行行：scenario_id!=0（场景行）或 scenario_id=0 且带 fio_bs（advanced 模式行）
            # （旧实现把 advanced 执行行也当注册行复制、且 exec_rows 只查 scenario_id!=0，
            #  advanced 任务克隆后没有执行行 → "没有子任务"失败）
            reg_rows = conn.execute(
                "SELECT node_id, devices FROM task_nodes WHERE task_id = ? AND scenario_id = 0 "
                "AND (fio_bs = '' OR fio_bs IS NULL)", (task_id,)).fetchall()
            for row in reg_rows:
                conn.execute('INSERT INTO task_nodes (task_id, node_id, devices, scenario_id, status) VALUES (%s, %s, %s, 0, %s)',
                             (run_task_id, row['node_id'], row['devices'], 'pending'))
            exec_rows = conn.execute(
                'SELECT scenario_id, node_id, COALESCE(device_id,0) as device_id, devices, exec_order, runtime, '
                'fio_bs, fio_rw, fio_iodepth, start_delay, numjobs, size, offset, direct, time_based, rwmixread, extra_opts '
                "FROM task_nodes WHERE task_id = ? AND (scenario_id != 0 OR (fio_bs IS NOT NULL AND fio_bs != '')) "
                'ORDER BY exec_order, id', (task_id,)).fetchall()
            for row in exec_rows:
                # 从场景补齐空参数（修复历史任务参数未复制的问题）
                scenario_obj = None
                sid_val = row['scenario_id'] if 'scenario_id' in row.keys() else 0
                if sid_val:
                    scenario_obj = conn.execute('SELECT * FROM scenarios WHERE id = %s', (sid_val,)).fetchone()
                fio_bs = row['fio_bs'] or (scenario_obj['bs'] if scenario_obj else '')
                fio_rw = row['fio_rw'] or (scenario_obj['rw'] if scenario_obj else '')
                fio_iodepth = row['fio_iodepth'] or (scenario_obj['iodepth'] if scenario_obj else 0)
                runtime = row['runtime'] or (scenario_obj['runtime'] if scenario_obj else 0)
                time_based = row['time_based'] if row['time_based'] is not None else (scenario_obj['time_based'] if scenario_obj and scenario_obj['time_based'] is not None else 0)
                size = row['size'] or (scenario_obj['size'] if scenario_obj else '')
                direct = row['direct'] if row['direct'] is not None else (scenario_obj['direct'] if scenario_obj and scenario_obj['direct'] is not None else 1)
                numjobs = row['numjobs'] or (scenario_obj['numjobs'] if scenario_obj else 1)
                rwmixread = row['rwmixread'] or (scenario_obj['rwmixread'] if scenario_obj else 70)
                offset = row['offset'] or (scenario_obj['offset'] if scenario_obj else '')
                extra_opts = row['extra_opts'] or (scenario_obj['extra_opts'] if scenario_obj else '')
                conn.execute(
                    'INSERT INTO task_nodes (task_id, scenario_id, node_id, device_id, devices, exec_order, runtime, '
                    'fio_bs, fio_rw, fio_iodepth, start_delay, numjobs, size, offset, direct, time_based, rwmixread, extra_opts, status) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (run_task_id, row['scenario_id'], row['node_id'], row['device_id'], row['devices'],
                     row['exec_order'], runtime, fio_bs, fio_rw, fio_iodepth,
                     row['start_delay'] if row['start_delay'] is not None else 0,
                     numjobs, size, offset, direct, time_based, rwmixread, extra_opts,
                     'pending'))
            ts_rows = conn.execute('SELECT scenario_id FROM task_scenarios WHERE task_id = %s', (task_id,)).fetchall()
            for row in ts_rows:
                conn.execute('INSERT IGNORE INTO task_scenarios (task_id, scenario_id) VALUES (%s, %s)',
                             (run_task_id, row['scenario_id']))
            conn.commit()
            return run_task_id
        finally:
            conn.close()

    @staticmethod
    def _run_ssh_command(config, timeout):
        try:
            from services.ssh import SSHService
            node_id = config.get('node_id')
            command = config.get('command', '')
            if not node_id or not command:
                return {'success': False, 'error_msg': 'Missing node_id or command'}
            from models import NodeModel
            node = NodeModel.get_by_id(node_id)
            if not node:
                return {'success': False, 'error_msg': f'Node {node_id} not found'}
            ssh = SSHService(
                host=node['host'], port=node.get('port', 22),
                username=node['username'], password=node.get('password', ''),
                key_file=node.get('key_file_path', ''),
            )
            ssh.connect()
            try:
                stdout, stderr, rc = ssh.execute_command(command, timeout=timeout)
                return {'success': rc == 0, 'stdout': stdout, 'stderr': stderr, 'exit_code': rc}
            finally:
                ssh.close()
        except Exception as e:
            return {'success': False, 'error_msg': str(e)}

    @staticmethod
    def _run_env_check(config, timeout):
        try:
            from services.ssh import SSHService
            from models import NodeModel
            node_id = config.get('node_id')
            checks = config.get('checks', [])
            if not node_id:
                return {'success': False, 'error_msg': 'Missing node_id'}
            node = NodeModel.get_by_id(node_id)
            if not node:
                return {'success': False, 'error_msg': f'Node {node_id} not found'}
            ssh = SSHService(
                host=node['host'], port=node.get('port', 22),
                username=node['username'], password=node.get('password', ''),
            )
            ssh.connect()
            try:
                results = []
                for check in checks:
                    stdout, stderr, rc = ssh.execute_command(check.get('command', 'echo ok'), timeout=timeout)
                    results.append({'name': check.get('name', ''), 'passed': rc == 0, 'output': stdout})
                all_passed = all(r['passed'] for r in results)
                return {'success': all_passed, 'results': results}
            finally:
                ssh.close()
        except Exception as e:
            return {'success': False, 'error_msg': str(e)}

    @staticmethod
    def _run_data_summary(config, timeout):
        """数据汇总：收集流水线中已完成节点的任务数据，生成汇总"""
        try:
            task_id = config.get('task_id')
            if not task_id:
                return {'success': False, 'error_msg': '数据汇总节点未关联任务，请配置 task_id'}

            conn = get_db_connection()
            try:
                task = conn.execute('SELECT id, name, status FROM tasks WHERE id = %s', (task_id,)).fetchone()
                if not task:
                    return {'success': False, 'error_msg': f'Task {task_id} not found'}

                task_status = task['status']
                terminal_failed = ('failed', 'cancelled', 'timeout', 'partial_failed')
                if task_status in terminal_failed:
                    return {'success': False, 'error_msg': f'关联任务 {task_id} 状态为 {task_status}，无法汇总'}

                sub_tasks = conn.execute(
                    'SELECT id, status, iops, iops_read, iops_write, lat_avg, lat_99, lat_999, lat_max '
                    'FROM sub_tasks WHERE task_id = ?', (task_id,)).fetchall()
                summary = {
                    'task_id': task_id,
                    'task_name': task['name'],
                    'task_status': task['status'],
                    'sub_task_count': len(sub_tasks),
                    'completed_count': sum(1 for s in sub_tasks if s['status'] == 'completed'),
                    'failed_count': sum(1 for s in sub_tasks if s['status'] == 'failed'),
                }
                completed = [s for s in sub_tasks if s['status'] == 'completed']
                if completed:
                    avg_iops = sum(s['iops'] or 0 for s in completed) / len(completed)
                    avg_lat = sum(s['lat_avg'] or 0 for s in completed) / len(completed)
                    max_lat = max(s['lat_max'] or 0 for s in completed)
                    summary['avg_iops'] = round(avg_iops, 2)
                    summary['avg_lat_us'] = round(avg_lat, 2)
                    summary['max_lat_us'] = round(max_lat, 2)

                if summary['failed_count'] > 0 and summary['completed_count'] == 0:
                    return {'success': False, 'error_msg': f'任务 {task_id} 所有子任务均失败，无法汇总'}
            finally:
                conn.close()

            return {'success': True, 'message': '数据汇总完成', 'summary': summary}
        except Exception as e:
            logger.exception("Pipeline _run_data_summary failed")
            return {'success': False, 'error_msg': str(e)}

    @staticmethod
    def _run_script_execution(config, timeout):
        """执行自定义脚本：支持新格式（选择已有脚本执行记录）和旧格式（逐级配置）

        新格式：task_config 含 script_execution_id → clone_execution + start
        旧格式：task_config 含 script_id → create_execution + start（保持不变）
        """
        import time as _time
        from services.custom_script.execution_engine import ExecutionEngine
        from models.script_execution import ScriptExecutionModel

        try:
            script_execution_id = config.get('script_execution_id')
            script_id = config.get('script_id')
            pipeline_name = config.get('pipeline_name', '')
            node_name = config.get('node_name', '')
            node_run_id = config.get('node_run_id')
            execution_id = None

            # 生成克隆执行名称时过滤非法字符（NAME_PATTERN 仅允许中文汉字、英文、数字、下划线、连字符）
            # 流水线名称/节点名称可能包含中文标点（如顿号、逗号），需要替换为下划线
            import re as _re
            _NAME_CLEAN = _re.compile(r'[^\u4e00-\u9fff\u3400-\u4dbf\U00020000-\U0002a6dfa-zA-Z0-9_\-]')
            _safe_pipeline = _NAME_CLEAN.sub('_', pipeline_name) if pipeline_name else ''
            _safe_node = _NAME_CLEAN.sub('_', node_name) if node_name else ''

            if script_execution_id:
                # 新格式：克隆已有脚本执行记录
                exec_name = f"pipeline_{_safe_pipeline}_node_{_safe_node}" if _safe_pipeline else f"clone_of_{script_execution_id}"
                execution_id, err = ExecutionEngine.clone_execution(script_execution_id, exec_name)
                if execution_id is None:
                    return {'success': False, 'error_msg': f'克隆脚本执行失败: {err}'}
            elif script_id:
                # 旧格式：逐级配置创建执行
                node_ids = config.get('node_ids', [])
                if not node_ids:
                    return {'success': False, 'error_msg': '脚本执行节点未选择目标节点，请配置 node_ids'}
                script_version = config.get('script_version', 1)
                input_values = config.get('input_values', {})
                execution_mode = config.get('execution_mode', 'parallel')
                upload_fio = config.get('upload_fio', False)
                node_configs = config.get('node_configs')
                exec_name = f"pipeline_{_safe_pipeline}_node_{_safe_node}" if _safe_pipeline else f"script_{script_id}_pipeline_exec"
                execution_id, err = ExecutionEngine.create_execution(
                    exec_name, script_id, script_version, node_ids, input_values,
                    timeout=timeout, execution_mode=execution_mode, upload_fio=upload_fio,
                    node_configs=node_configs,
                )
                if execution_id is None:
                    return {'success': False, 'error_msg': f'创建脚本执行失败: {err}'}
            else:
                return {'success': False, 'error_msg': '未选择脚本执行记录（缺少 script_execution_id 或 script_id）'}

            if node_run_id:
                PipelineNodeRunModel.update_script_execution_id(node_run_id, execution_id)

            pipeline_source = {
                'pipeline_id': config.get('pipeline_id'),
                'pipeline_name': pipeline_name,
                'run_id': config.get('run_id'),
                'pipeline_node_id': config.get('pipeline_node_id'),
                'node_name': node_name,
            }
            ScriptExecutionModel.update_ext_meta(execution_id, {'pipeline_source': pipeline_source})

            ok, result = ExecutionEngine.start_execution(execution_id, force=True)
            if not ok:
                return {'success': False, 'error_msg': f'启动脚本执行失败: {result}'}

            terminal_states = ('completed', 'failed', 'timeout', 'cancelled', 'partial_failed', 'collect_failed', 'stopped', 'force_stopped')
            start_time = _time.time()
            while True:
                _time.sleep(3)
                if PipelineEngine._is_cancelled(config.get('run_id', 0)):
                    return {'success': False, 'error_msg': 'pipeline_cancelled'}
                exec_info = ScriptExecutionModel.get_by_id(execution_id)
                if not exec_info:
                    return {'success': False, 'error_msg': f'脚本执行 {execution_id} 记录丢失'}
                if exec_info['status'] in terminal_states:
                    if exec_info['status'] == 'completed':
                        return {'success': True, 'execution_id': execution_id, 'exit_code': exec_info.get('exit_code')}
                    else:
                        return {'success': False, 'error_msg': f"脚本执行 {execution_id} 状态: {exec_info['status']}", 'execution_id': execution_id}
                if timeout and (_time.time() - start_time) > timeout:
                    return {'success': False, 'error_msg': f'脚本执行 {execution_id} 超时 ({timeout}s)'}
        except Exception as e:
            logger.exception("Pipeline _run_script_execution failed")
            return {'success': False, 'error_msg': str(e)}

    @staticmethod
    def _on_node_finished(run_id, node_info, result):
        node_run_id = node_info['node_run_id']
        node_id = node_info['node_id']
        status = result.get('status', 'failed')
        error_msg = result.get('error_msg')
        PipelineNodeRunModel.update_status(node_run_id, status, error_msg=error_msg)
        run = PipelineRunModel.get_by_id(run_id)
        if not run:
            return
        pipeline_id = run['pipeline_id']
        if status == 'failed' and node_info.get('failure_strategy') == 'abort':
            PipelineNodeRunModel.mark_downstream_skipped(run_id, node_id, pipeline_id)

        # race 模式：成功完成后取消同组其余节点
        if status == 'success':
            PipelineEngine._handle_race_cancel(run_id, node_id, pipeline_id)

    @staticmethod
    def _get_parallel_group_for_node(pipeline_id, node_id):
        """返回节点所属并行组的成员集合和 parallel_mode"""
        groups = PipelineEdgeModel.get_parallel_groups(pipeline_id)
        for group in groups:
            if node_id in group:
                mode = PipelineEdgeModel.get_parallel_mode(pipeline_id, group)
                return (group, mode)
        return (set(), 'all')

    @staticmethod
    def _cancel_running_node(run_id, node_run, pause=False):
        """取消/暂停正在运行的节点：FIO 任务用 TaskEngine.pause(暂停) 或 stop_task(取消)，脚本用 ExecutionEngine.cancel

        Returns:
            bool: 底层任务是否确实进入暂停/停止（pause=True 时）；
                  pause=False（取消路径）恒返回 True（保持旧行为）
        """
        task_type = node_run.get('task_type', '')
        task_config = node_run.get('task_config', '{}')
        config = json.loads(task_config) if isinstance(task_config, str) else task_config

        if task_type in ('fio_test', 'ssh_command', 'env_check', 'data_summary'):
            task_id = node_run.get('actual_task_id') or config.get('task_id')
            if task_id:
                try:
                    from services.task_engine.orchestrator import TaskEngine
                    engine = TaskEngine()
                    if pause:
                        result = engine.pause(task_id)
                        paused_ok = isinstance(result, dict) and result.get('success')
                        if paused_ok:
                            logger.info("Pipeline pause: paused FIO task %d (actual_task_id=%s, config_task_id=%s)", task_id, node_run.get('actual_task_id'), config.get('task_id'))
                            return True
                        # pause 返回失败有两种情况：
                        # a) 任务实际已 paused（fallback 采集失败也算 paused 成功）
                        # b) 任务真的没停（状态门拒绝/内部异常）
                        # 先查任务状态，只有确实没停才降级 stop_task
                        try:
                            conn = get_db_connection()
                            try:
                                conn.commit()
                                row = conn.execute('SELECT status FROM tasks WHERE id = %s', (task_id,)).fetchone()
                            finally:
                                conn.close()
                            task_status = row['status'] if row else None
                        except Exception as e:
                            logger.warning("Pipeline pause: check task %d status failed: %s", task_id, e)
                            task_status = None
                        if task_status == 'paused':
                            logger.info("Pipeline pause: FIO task %d already paused (collect degraded)", task_id)
                            return True
                        logger.warning("Pipeline pause: task %d pause failed (status=%s, %s), falling back to stop_task", task_id, task_status, (result or {}).get('message') if isinstance(result, dict) else result)
                        engine.stop_task(task_id)
                        logger.info("Pipeline pause: stop_task fallback done for FIO task %d", task_id)
                        return False
                    else:
                        result = engine.stop_task(task_id)
                        # 【根因修复·任务2243】stop_task 返回失败时任务可能仍卡
                        # running（线程已死/状态门拒绝/SSH 异常），设备锁不释放，
                        # 阻塞同设备所有后续任务。必须检查返回值并记录，
                        # 便于事后审计；此处不再重试（stop_task 内部已有 fallback）。
                        stop_ok = isinstance(result, dict) and result.get('success')
                        if stop_ok:
                            logger.info("Cancel: stopped FIO task %d (actual_task_id=%s, config_task_id=%s)", task_id, node_run.get('actual_task_id'), config.get('task_id'))
                        else:
                            logger.error("Cancel: stop_task(%d) FAILED: %s — task may be stuck running, device locks may leak", task_id, (result or {}).get('message') if isinstance(result, dict) else result)
                        return stop_ok
                except Exception as e:
                    logger.warning("Failed to %s task %d: %s", 'pause' if pause else 'stop', task_id, e)
                    return False
            return True
        elif task_type == 'script_execution':
            script_execution_id = node_run.get('script_execution_id') or config.get('script_execution_id')
            if script_execution_id:
                try:
                    from services.custom_script.execution_engine import ExecutionEngine
                    ExecutionEngine.cancel_execution(script_execution_id)
                    logger.info("Race cancel: cancelled script execution %d", script_execution_id)
                except Exception as e:
                    logger.warning("Race cancel: failed to cancel execution %d: %s", script_execution_id, e)
            # 脚本节点无 pause 语义：cancel + 恢复时重跑（resume 会把 skipped/paused 重臂为 pending）
            return True
        return True

    @staticmethod
    def _handle_race_cancel(run_id, finished_node_id, pipeline_id):
        """race 模式核心逻辑：取消同组其余节点，不触发 mark_downstream_skipped"""
        group_node_ids, mode = PipelineEngine._get_parallel_group_for_node(pipeline_id, finished_node_id)
        if not group_node_ids or mode != 'race':
            return

        node_runs = PipelineNodeRunModel.get_by_run(run_id)
        cancel_count = 0
        for nr in node_runs:
            if nr['node_id'] == finished_node_id:
                continue
            if nr['node_id'] not in group_node_ids:
                continue
            if nr['status'] not in ('running', 'pending'):
                continue

            if nr['status'] == 'running':
                PipelineEngine._cancel_running_node(run_id, nr)

            PipelineNodeRunModel.update_status(nr['id'], 'cancelled', error_msg='parallel_race_cancelled')
            cancel_count += 1
            logger.info("Race cancel: node_run %d (node %d) cancelled", nr['id'], nr['node_id'])

        logger.info("Race cancel: finished_node=%d, cancelled=%d nodes in pipeline %d",
                     finished_node_id, cancel_count, pipeline_id)
