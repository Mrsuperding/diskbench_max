# -*- coding: utf-8 -*-
"""
任务重新运行/继续运行服务

提供任务级别的重新运行和继续运行两种复跑策略：
- 重新运行(rerun)：清除所有子任务数据，从头执行全部IO模型
- 继续运行(resume)：保留已完成子任务数据，仅执行未完成部分
"""
import logging
from datetime import datetime

from models.database import get_db_connection
from models.task import TaskModel
from models.task_node import TaskNodeModel
from models.latency_sample import LatencySampleModel
from services.monitoring.device_lock import get_device_lock_manager
from services.task_engine.orchestrator import TaskEngine

logger = logging.getLogger(__name__)


class TaskRerunService:
    """任务重新运行/继续运行服务"""

    OPERABLE_STATUSES = frozenset({
        'completed', 'partial_failed', 'failed', 'stopped',
        'cancelled', 'timeout', 'collect_failed', 'force_stopped', 'paused'
    })

    RUNNING_STATUSES = frozenset({
        'pending', 'checking', 'running', 'stopping',
        'cancelling', 'pausing', 'force_stopping', 'paused', 'scheduled'
    })

    SUBTASK_TERMINAL_STATUSES = frozenset({'completed', 'stopped'})

    SUBTASK_NON_TERMINAL_STATUSES = frozenset({
        'pending', 'running', 'checking', 'failed', 'timeout',
        'cancelled', 'partial_failed', 'collect_failed'
    })

    @staticmethod
    def _validate_task(task_id):
        """校验任务存在性和状态

        Returns:
            tuple: (task_dict, error_response)
                - 校验通过: (task_dict, None)
                - 校验失败: (None, {'success': False, 'message': str, 'status_code': int})
        """
        task = TaskModel.get_by_id(task_id)
        if not task:
            return None, {'success': False, 'message': '任务不存在', 'status_code': 404}
        if task['status'] not in TaskRerunService.OPERABLE_STATUSES:
            return None, {
                'success': False,
                'message': f'任务状态为 {task["status"]}，无法操作',
                'status_code': 409
            }
        return task, None

    @staticmethod
    def _release_task_locks(task_id):
        """释放该任务持有的所有设备锁（容错：释放失败仅记警告，不抛异常）"""
        dlm = get_device_lock_manager()
        occupied = dlm.get_occupied()
        released = 0
        for (node_id_str, device), info in occupied.items():
            if info.get('task_id') == task_id:
                try:
                    msg = dlm.release(int(node_id_str), device, task_id)
                    released += 1
                    logger.info(f"[TaskRerun] 释放设备锁: {device}@node_{node_id_str}, result={msg}")
                except Exception as e:
                    logger.warning(f"[TaskRerun] 释放设备锁异常: {device}@node_{node_id_str}, error={e}")
        logger.info(f"[TaskRerun] 任务 {task_id} 共释放 {released} 个设备锁")

    @staticmethod
    def _append_resume_log_mark(task_id):
        """在 progress_log 末尾追加继续运行标记（容错：追加失败仅记警告，不抛异常）"""
        try:
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute('SELECT progress_log FROM tasks WHERE id = %s', (task_id,))
                row = cursor.fetchone()
                old_log = row['progress_log'] if row else ''
                timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                new_log = f"{old_log}\n=== 继续运行 {timestamp} ===\n"
                cursor.execute('UPDATE tasks SET progress_log = %s WHERE id = %s', (new_log, task_id))
                conn.commit()
            finally:
                conn.close()
        except Exception as e:
            logger.warning(f"[TaskRerun] 追加继续运行日志标记失败: task_id={task_id}, error={e}")

    @staticmethod
    def rerun(task_id):
        """重新运行：清除所有子任务数据，从头执行全部IO模型

        流程：
        1. 校验任务状态
        2. DB事务：删除latency_samples + 重置task_nodes + 重置tasks
        3. 释放设备锁（容错）
        4. 提交TaskEngine执行

        Returns:
            dict: {'success': bool, 'message': str, ...}
        """
        task, error = TaskRerunService._validate_task(task_id)
        if error:
            return error

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM latency_samples WHERE task_id = %s', (task_id,))
            logger.info(f"[TaskRerun] rerun: 删除任务 {task_id} 的 latency_samples")

            TaskNodeModel.rerun_reset_all_by_task(task_id, conn=conn)
            logger.info(f"[TaskRerun] rerun: 重置任务 {task_id} 的所有执行单元")

            TaskModel.reset_for_rerun(task_id, conn=conn)
            logger.info(f"[TaskRerun] rerun: 重置任务 {task_id} 的状态和汇总指标")

            conn.commit()
        except Exception as e:
            conn.rollback()
            logger.error(f"[TaskRerun] rerun 事务失败: task_id={task_id}, error={e}")
            return {'success': False, 'message': f'操作失败：{e}', 'status_code': 500}
        finally:
            conn.close()

        TaskRerunService._release_task_locks(task_id)

        logger.info(f"[TaskRerun] rerun: 任务 {task_id} 数据清理完成，提交执行")
        TaskEngine().submit(task_id)

        return {'success': True, 'message': '任务已重新启动', 'task_id': task_id}

    @staticmethod
    def resume(task_id):
        """继续运行：保留已完成子任务数据，仅执行未完成部分

        流程：
        1. 校验任务状态
        2. 查询子任务，区分终态/非终态
        3. 全部已完成 → 直接标记completed
        4. DB事务：删除非终态latency_samples + 重置非终态task_nodes + 重置tasks
        5. 追加日志标记（容错）
        6. 释放设备锁（容错）
        7. 提交TaskEngine执行

        Returns:
            dict: {'success': bool, 'message': str, ...}
        """
        task, error = TaskRerunService._validate_task(task_id)
        if error:
            return error

        all_nodes = TaskNodeModel.get_by_task_id_lite(task_id)
        # 执行行定义与 orchestrator._run 保持一致：
        # scenario_id != 0 的场景行 + scenario_id=0 但带 fio_bs 的高级模式行。
        # （旧过滤只认 scenario_id != 0，advanced 模式任务（scenario_id=0 + fio_bs）
        #  会被误判为"没有执行行"→ 直接标记 completed 而不续跑）
        exec_nodes = [n for n in all_nodes
                      if n.get('scenario_id', 0) != 0
                      or (n.get('scenario_id', 0) == 0 and n.get('fio_bs', ''))]

        terminal_nodes = [n for n in exec_nodes if n['status'] in TaskRerunService.SUBTASK_TERMINAL_STATUSES]
        non_terminal_nodes = [n for n in exec_nodes if n['status'] not in TaskRerunService.SUBTASK_TERMINAL_STATUSES]

        if not non_terminal_nodes:
            TaskModel.update_status(task_id, 'completed')
            logger.info(f"[TaskRerun] resume: 任务 {task_id} 所有子任务已完成，直接标记completed")
            return {
                'success': True,
                'message': '所有子任务已完成，无需继续运行',
                'task_id': task_id
            }

        skipped_count = len(terminal_nodes)
        non_terminal_ids = [n['id'] for n in non_terminal_nodes]

        logger.info(f"[TaskRerun] resume: 任务 {task_id} 跳过 {skipped_count} 个已完成，重置 {len(non_terminal_ids)} 个未完成")

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            LatencySampleModel.delete_by_task_node_ids(task_id, non_terminal_ids, conn=conn)
            logger.info(f"[TaskRerun] resume: 删除任务 {task_id} 非终态子任务的 latency_samples")

            TaskNodeModel.rerun_reset_by_ids(task_id, non_terminal_ids, conn=conn)
            logger.info(f"[TaskRerun] resume: 重置任务 {task_id} 非终态执行单元")

            TaskModel.reset_for_resume(task_id, conn=conn)
            logger.info(f"[TaskRerun] resume: 重置任务 {task_id} 状态")

            conn.commit()
        except Exception as e:
            conn.rollback()
            logger.error(f"[TaskRerun] resume 事务失败: task_id={task_id}, error={e}")
            return {'success': False, 'message': f'操作失败：{e}', 'status_code': 500}
        finally:
            conn.close()

        TaskRerunService._append_resume_log_mark(task_id)
        TaskRerunService._release_task_locks(task_id)

        logger.info(f"[TaskRerun] resume: 任务 {task_id} 数据清理完成，提交执行")
        TaskEngine().submit(task_id)

        return {
            'success': True,
            'message': '任务已继续运行',
            'task_id': task_id,
            'skipped_count': skipped_count
        }
