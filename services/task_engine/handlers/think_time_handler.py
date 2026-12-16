# -*- coding: utf-8 -*-
"""
思考时间 Handler

参照 Diskbench ThinkTimeHandler: 在 IO 模型组间插入等待时间，
让存储缓存冷却，避免热数据影响下一组测试结果。
"""
import time
from services.task_engine.handlers.base import Handler, StepStatus
from models.database import get_db_connection


class ThinkTimeHandler(Handler):
    name = 'think_time'
    description = '指标间思考时间（缓存冷却）'

    def __init__(self, group_idx, think_time_seconds):
        self._group_idx = group_idx
        self._think_time = think_time_seconds

    def execute(self, ctx):
        if self._group_idx > 0 and self._think_time > 0:
            ctx.log(f'ThinkTime: 等待 {self._think_time}s 让缓存冷却...')
            time.sleep(self._think_time)

    def on_failure(self):
        return 'skip'
