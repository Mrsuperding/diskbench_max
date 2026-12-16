# -*- coding: utf-8 -*-
"""
任务控制令牌 — 进程内 Event 信号

暂停/取消信号通过进程内 threading.Event 传递，毫秒级响应。
DB 状态字段仍保留，用于持久化和跨进程/重启后的状态恢复。
"""
import threading


class TaskControlToken:
    """每个 task_id 对应一个，进程内共享，不落 DB"""
    def __init__(self):
        self.pause_event = threading.Event()
        self.cancel_event = threading.Event()


_tokens = {}
_tokens_lock = threading.Lock()


def get_token(task_id):
    """获取或创建 task_id 对应的 TaskControlToken"""
    with _tokens_lock:
        if task_id not in _tokens:
            _tokens[task_id] = TaskControlToken()
        return _tokens[task_id]


def clear_token(task_id):
    """任务完成或终止后清理，防止内存泄漏"""
    with _tokens_lock:
        _tokens.pop(task_id, None)