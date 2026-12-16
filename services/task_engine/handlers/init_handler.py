# -*- coding: utf-8 -*-
"""
初始化 Handler

参照 Diskbench TaskBeginHandler: 创建目录、初始化日志
"""
from datetime import datetime
from services.task_engine.handlers.base import Handler


class InitHandler(Handler):
    name = 'init'
    description = '初始化任务目录和日志'

    def execute(self, ctx):
        ctx.set('started_at', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        ctx.log('任务初始化完成')

    def rollback(self, ctx):
        pass