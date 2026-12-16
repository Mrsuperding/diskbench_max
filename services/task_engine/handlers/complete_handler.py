# -*- coding: utf-8 -*-
"""
完成 Handler

参照 Diskbench TaskCompleteHandler: 释放调度器资源，更新任务最终状态

包含：
- 重建 DB 连接（原 orchestrator 第 413-418 行）
- 暂停/停止/取消状态跳过逻辑（原 orchestrator 第 419-423 行）
- 更新任务最终状态（completed/partial_failed/failed）
"""
from datetime import datetime
from services.task_engine.handlers.base import Handler
from models.database import get_db_connection
from models.task import TaskModel

import logging
_logger = logging.getLogger(__name__)

# 用户操作导致的终态，跳过 CompleteHandler 状态更新
_SKIP_STATUSES = ('paused', 'stopped', 'cancelled', 'pausing', 'stopping',
                  'cancelling', 'force_stopping', 'force_stopped')


class CompleteHandler(Handler):
    name = 'complete'
    description = '更新任务最终状态'

    def execute(self, ctx):
        task_id = ctx.task_id
        all_results = ctx.get('all_results', [])
        group_errors = ctx.get('group_errors', [])

        # --- 重建 DB 连接（原 orchestrator 第 413-418 行）---
        old_conn = ctx.get('conn')
        if old_conn:
            try:
                old_conn.close()
            except Exception as e:
                _logger.warning(f'[complete] DB close: {str(e)[:80]}')
        conn = get_db_connection()
        cursor = conn.cursor()

        # --- 暂停/停止/取消状态跳过（原 orchestrator 第 419-423 行）---
        current_task_status = TaskModel.get_status_by_id(task_id)
        if current_task_status in _SKIP_STATUSES:
            ctx.log(f'任务状态为 {current_task_status}（用户操作），跳过 CompleteHandler 状态更新')
            # 更新 ctx 中的 conn/cursor 供后续使用
            ctx.set('conn', conn)
            ctx.set('cursor', cursor)
            return

        # --- 更新任务最终状态（原 orchestrator 第 424-446 行）---
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        if group_errors:
            if all_results:
                error_summary = '; '.join(group_errors)
                cursor.execute(
                    "UPDATE tasks SET status = 'partial_failed', finished_at = ?, error_msg = ? WHERE id = ?",
                    (now, f'部分子任务失败: {error_summary}', task_id))
                conn.commit()
                ctx.log(f'任务部分完成: {len(all_results)} 个子任务成功, {len(group_errors)} 组失败')
            else:
                error_summary = '; '.join(group_errors)
                cursor.execute(
                    "UPDATE tasks SET status = 'failed', finished_at = ?, error_msg = ? WHERE id = ?",
                    (now, error_summary, task_id))
                conn.commit()
                ctx.log(f'任务全部失败: {error_summary}')
        else:
            cursor.execute(
                "UPDATE tasks SET status = 'completed', finished_at = ? WHERE id = ?",
                (now, task_id))
            conn.commit()
            ctx.log('任务执行完成')

        # 更新 ctx 中的 conn/cursor
        ctx.set('conn', conn)
        ctx.set('cursor', cursor)

    def on_failure(self):
        return 'abort'