# -*- coding: utf-8 -*-
"""
Handler 基类和上下文

参照 Diskbench 责任链模式：
- Handler: 独立阶段处理器，有 name/execute/rollback
- HandlerContext: 在 Handler 间传递状态，可持久化
- HandlerChain: 编排 Handler 执行顺序
"""
import json
import time
from datetime import datetime
from models.database import get_db_connection


class StepStatus:
    PENDING = 'pending'
    RUNNING = 'running'
    COMPLETED = 'completed'
    FAILED = 'failed'
    SKIPPED = 'skipped'


class Handler:
    """Handler 基类（参照 Diskbench Handler 抽象）

    每个 Handler 代表任务执行的一个阶段，职责单一。
    支持执行(execute)、回滚(rollback)、失败策略(on_failure)。

    子类必须实现:
        execute(ctx) -> None: 执行本阶段逻辑
    可选覆盖:
        rollback(ctx) -> None: 回滚本阶段的副作用
        on_failure() -> str: 失败策略 'abort'|'skip'|'retry'
    """

    name = 'base'
    description = ''

    def execute(self, ctx):
        raise NotImplementedError

    def rollback(self, ctx):
        pass

    def on_failure(self):
        return 'abort'


class HandlerContext:
    """Handler 上下文（参照 Diskbench DiskbenchContext）

    在 Handler 间传递状态和数据。支持：
    1. 内存中传递（进程内）
    2. 步骤级状态持久化到 DB（step_status 表）
    3. 进度上报
    """

    def __init__(self, task_id, sub_tasks=None):
        self.task_id = task_id
        self.sub_tasks = sub_tasks or []
        self.data = {}
        self._step_status = {}
        self._log_func = None

    def set_log_func(self, func):
        self._log_func = func

    def log(self, message):
        if self._log_func:
            self._log_func(self.task_id, message)

    def set(self, key, value):
        self.data[key] = value

    def get(self, key, default=None):
        return self.data.get(key, default)

    def mark_step(self, handler_name, status, error_msg=None):
        """记录步骤状态到内存和 DB"""
        self._step_status[handler_name] = {
            'status': status,
            'updated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'error_msg': error_msg,
        }
        self._persist_step(handler_name, status, error_msg)

    def get_step(self, handler_name):
        return self._step_status.get(handler_name)

    def get_all_steps(self):
        return dict(self._step_status)

    def _persist_step(self, handler_name, status, error_msg=None):
        conn = get_db_connection()
        try:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            conn.execute('''
                INSERT INTO task_step_status (task_id, step_name, status, error_msg, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(task_id, step_name) DO UPDATE SET
                    status = excluded.status,
                    error_msg = excluded.error_msg,
                    updated_at = excluded.updated_at
            ''', (self.task_id, handler_name, status, error_msg, now))
            conn.commit()
        except Exception:
            pass
        finally:
            conn.close()


class HandlerChain:
    """Handler 链（参照 Diskbench 责任链编排）

    按顺序执行 Handler，支持：
    1. 失败策略：abort（终止后续）、skip（跳过继续）、retry（重试）
    2. 回滚：失败时逆序回滚已执行的 Handler
    3. 步骤级状态追踪
    """

    def __init__(self, handlers=None):
        self.handlers = handlers or []

    def add(self, handler):
        self.handlers.append(handler)

    def execute(self, ctx):
        """执行 Handler 链"""
        executed = []
        for handler in self.handlers:
            ctx.mark_step(handler.name, StepStatus.RUNNING)
            ctx.log(f'[Handler] {handler.name}: {handler.description or "执行中..."}')

            try:
                handler.execute(ctx)
                ctx.mark_step(handler.name, StepStatus.COMPLETED)
                executed.append(handler)
            except Exception as e:
                error_msg = str(e)
                ctx.mark_step(handler.name, StepStatus.FAILED, error_msg)
                ctx.log(f'[Handler] {handler.name} 失败: {error_msg}')

                strategy = handler.on_failure()
                if strategy == 'abort':
                    self._rollback(executed, ctx)
                    raise
                elif strategy == 'skip':
                    ctx.log(f'[Handler] {handler.name} 跳过，继续后续阶段')
                    continue
                elif strategy == 'retry':
                    raise

        return ctx

    def _rollback(self, executed, ctx):
        """逆序回滚已执行的 Handler"""
        for handler in reversed(executed):
            try:
                handler.rollback(ctx)
                ctx.log(f'[Handler] {handler.name} 回滚完成')
            except Exception as e:
                ctx.log(f'[Handler] {handler.name} 回滚失败: {str(e)}')
