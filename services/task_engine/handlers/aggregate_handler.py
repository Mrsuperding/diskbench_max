# -*- coding: utf-8 -*-
"""
聚合 Handler

参照 Diskbench Parser: 将各子任务执行结果聚合为任务级汇总数据。

通过 ctx.get('engine') 获取 TaskEngine 引用，调用 engine._aggregate_subtasks()。
"""
from services.task_engine.handlers.base import Handler


class AggregateHandler(Handler):
    name = 'aggregate'
    description = '聚合子任务结果'

    def execute(self, ctx):
        engine = ctx.get('engine')
        task_id = ctx.task_id
        all_results = ctx.get('all_results', [])
        conn = ctx.get('conn')
        cursor = ctx.get('cursor')

        if all_results:
            engine._aggregate_subtasks(task_id, all_results, conn, cursor)
            ctx.log(f'聚合完成: {len(all_results)} 个子任务结果')

    def on_failure(self):
        return 'skip'