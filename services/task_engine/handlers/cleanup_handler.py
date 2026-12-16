# -*- coding: utf-8 -*-
"""
清理 Handler

参照 Diskbench CleanHandler: 任务完成后清理远端环境

通过 ctx.get('engine') 获取 TaskEngine 引用，调用 engine._finalize_task_cleanup()。
"""
from services.task_engine.handlers.base import Handler


class CleanupHandler(Handler):
    name = 'cleanup'
    description = '清理远端环境和释放资源'

    def execute(self, ctx):
        engine = ctx.get('engine')
        task_id = ctx.task_id
        sub_tasks = ctx.sub_tasks
        all_results = ctx.get('all_results', [])
        group_errors = ctx.get('group_errors', [])

        engine._finalize_task_cleanup(task_id, sub_tasks, group_errors, all_results)

    def on_failure(self):
        return 'skip'

    def rollback(self, ctx):
        pass