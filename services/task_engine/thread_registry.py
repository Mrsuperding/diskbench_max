# -*- coding: utf-8 -*-
"""
线程注册表模块

管理任务执行线程的全局注册表，用于在 pause/cancel/stop/force_stop 时
强制终止执行线程。
"""
import ctypes
import threading
import logging

logger = logging.getLogger(__name__)

# ---- 全局线程注册表 ----
# task_id -> list[threading.Thread]
# 用于在 pause/cancel/stop/force_stop 时强制终止执行线程
_task_threads = {}
_task_threads_lock = threading.Lock()


def _register_thread(task_id, thread):
    """注册线程到全局表，使其可被 kill_task_threads 终止"""
    with _task_threads_lock:
        _task_threads.setdefault(task_id, []).append(thread)


def _unregister_thread(task_id, thread):
    """线程正常结束后从全局表移除"""
    with _task_threads_lock:
        lst = _task_threads.get(task_id)
        if lst:
            try:
                lst.remove(thread)
            except ValueError:
                pass
            if not lst:
                _task_threads.pop(task_id, None)


def has_live_task_threads(task_id):
    """该任务是否还有存活执行线程（pause 等待循环的快速出口用）。

    背景（流水线暂停不传导根因之一）：TaskControlService.pause 的等待循环
    曾引用不存在的 self._task_threads 抛 AttributeError，导致 pause 半途
    崩溃（kill/锁释放/fallback 采集/置 paused 全部跳过）。
    """
    with _task_threads_lock:
        threads = _task_threads.get(task_id, [])
        return any(t.is_alive() for t in threads)


def kill_task_threads(task_id):
    """
    强制终止指定任务的所有执行线程。
    使用 ctypes.PyThreadState_SetAsyncExc 向线程注入 SystemExit 异常。
    Python 没有原生 Thread.kill()，这是唯一能从外部终止线程的方式。
    """
    killed = []
    with _task_threads_lock:
        threads = list(_task_threads.get(task_id, []))
    for t in threads:
        if not t.is_alive():
            _unregister_thread(task_id, t)
            continue
        tid = t.ident
        if tid is None:
            continue
        try:
            res = ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_long(tid), ctypes.py_object(SystemExit))
            if res > 1:
                # 如果返回值 > 1，说明有多个线程受影响，需要撤销
                ctypes.pythonapi.PyThreadState_SetAsyncExc(
                    ctypes.c_long(tid), ctypes.c_long(0))
            else:
                killed.append(t.name or f'thread-{tid}')
                _unregister_thread(task_id, t)
        except Exception as e:
            logger.warning(f'[orchestrator] kill_task_threads: {str(e)[:80]}')
    if killed:
        print(f'[TaskEngine] kill_task_threads(task_id={task_id}): terminated {killed}')
    return killed