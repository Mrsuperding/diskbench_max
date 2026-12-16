# -*- coding: utf-8 -*-
"""
前置检查 Handler

参照 Diskbench WaitForEnvHandler: SSH连接、FIO部署、版本检测、设备存在性检查

通过 ctx.get('engine') 获取 TaskEngine 引用，调用 engine._pre_check_subtasks()
避免与 orchestrator 的 _pre_check_subtasks 逻辑重复。
"""
from services.task_engine.handlers.base import Handler
from models.task import TaskModel


class PreCheckHandler(Handler):
    name = 'pre_check'
    description = '前置检查（SSH/部署/版本/设备）'

    def execute(self, ctx):
        engine = ctx.get('engine')
        sub_tasks = ctx.sub_tasks
        task_id = ctx.task_id

        TaskModel.update_status(task_id, 'checking')
        ctx.log('开始前置检查')
        engine._pre_check_subtasks(sub_tasks, task_id)

    def on_failure(self):
        return 'abort'