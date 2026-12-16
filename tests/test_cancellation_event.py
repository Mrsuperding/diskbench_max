# -*- coding: utf-8 -*-
"""
测试进程内 Event 信号（cancellation.py）及 orchestrator 集成
"""
import threading
import time
import pytest
from unittest.mock import patch, MagicMock

from services.task_engine.cancellation import get_token, clear_token, TaskControlToken, _tokens


class TestTaskControlToken:
    """TaskControlToken 基本功能测试"""

    def setup_method(self):
        """每个测试前清理全局 _tokens"""
        _tokens.clear()

    def test_get_token_creates_new(self):
        """首次获取 task_id 的 token 应创建新实例"""
        token = get_token(1)
        assert isinstance(token, TaskControlToken)
        assert not token.pause_event.is_set()
        assert not token.cancel_event.is_set()

    def test_get_token_returns_same_instance(self):
        """同一 task_id 多次获取返回同一实例"""
        token1 = get_token(42)
        token2 = get_token(42)
        assert token1 is token2

    def test_get_token_different_task_ids(self):
        """不同 task_id 返回不同实例"""
        token_a = get_token(1)
        token_b = get_token(2)
        assert token_a is not token_b

    def test_clear_token_removes_entry(self):
        """clear_token 后再 get_token 应创建新实例"""
        token1 = get_token(100)
        clear_token(100)
        token2 = get_token(100)
        assert token1 is not token2

    def test_clear_token_idempotent(self):
        """clear_token 不存在的 task_id 不报错"""
        clear_token(999)  # should not raise

    def test_pause_event_set_and_clear(self):
        """pause_event 可 set/clear"""
        token = get_token(1)
        token.pause_event.set()
        assert token.pause_event.is_set()
        token.pause_event.clear()
        assert not token.pause_event.is_set()

    def test_cancel_event_set_and_clear(self):
        """cancel_event 可 set/clear"""
        token = get_token(1)
        token.cancel_event.set()
        assert token.cancel_event.is_set()
        token.cancel_event.clear()
        assert not token.cancel_event.is_set()


class TestEventWaitBehavior:
    """验证 Event.wait(timeout) 的行为符合预期"""

    def setup_method(self):
        _tokens.clear()

    def test_pause_event_wait_timeout(self):
        """未 set 时 Event.wait(timeout) 超时返回 False"""
        token = get_token(1)
        result = token.pause_event.wait(timeout=0.05)
        assert result is False

    def test_pause_event_wait_immediate_return_on_set(self):
        """已 set 时 Event.wait(timeout) 立即返回 True"""
        token = get_token(1)
        token.pause_event.set()
        start = time.monotonic()
        result = token.pause_event.wait(timeout=5)
        elapsed = time.monotonic() - start
        assert result is True
        assert elapsed < 1.0  # 应该毫秒级返回

    def test_cancel_event_nonblocking_check(self):
        """cancel_event.wait(timeout=0) 非阻塞检查"""
        token = get_token(1)
        # 未 set 时立即返回 False
        assert token.cancel_event.wait(timeout=0) is False
        # set 后立即返回 True
        token.cancel_event.set()
        assert token.cancel_event.wait(timeout=0) is True

    def test_pause_signal_wakes_waiting_thread(self):
        """另一个线程 set pause_event 后，等待线程被唤醒"""
        token = get_token(1)
        wake_time = []

        def waiter():
            token.pause_event.wait(timeout=10)
            wake_time.append(time.monotonic())

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.1)  # 确保 waiter 已进入 wait
        set_time = time.monotonic()
        token.pause_event.set()
        t.join(timeout=2)
        assert len(wake_time) == 1
        # 唤醒延迟应 < 0.5 秒（毫秒级）
        assert wake_time[0] - set_time < 0.5


class TestOrchestratorIntegration:
    """orchestrator.py 中 Event 信号集成测试（mock 外部依赖）"""

    def setup_method(self):
        _tokens.clear()

    @patch('services.task_engine.control.get_db_connection')
    @patch('services.task_engine.control.TaskModel')
    @patch('services.task_engine.control.TaskNodeModel')
    @patch('services.task_engine.control.kill_task_threads')
    def test_pause_sets_pause_event(self, mock_kill, mock_tn, mock_task_model, mock_db):
        """pause() 调用后 pause_event 应被 set"""
        from services.task_engine.orchestrator import TaskEngine

        # Mock DB
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = {'status': 'running'}
        mock_cursor.fetchall.return_value = []
        mock_db.return_value = mock_conn
        mock_tn.get_exec_rows_by_task_id.return_value = []

        engine = TaskEngine()
        # 调用 pause
        engine.pause(1)

        token = get_token(1)
        assert token.pause_event.is_set()

    @patch('services.task_engine.orchestrator.kill_task_threads')
    @patch('services.task_engine.orchestrator.get_db_connection')
    @patch('services.task_engine.orchestrator.TaskModel')
    @patch('services.task_engine.orchestrator.TaskNodeModel')
    def test_terminate_and_collect_sets_both_events(self, mock_tn, mock_task, mock_db, mock_kill):
        """_terminate_and_collect() 调用后 cancel_event 和 pause_event 都应被 set"""
        from services.task_engine.orchestrator import TaskEngine

        # Mock DB - 让状态检查通过
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = {'status': 'running'}
        mock_cursor.fetchall.return_value = []
        mock_db.return_value = mock_conn

        # Mock TaskNodeModel.get_exec_rows_by_task_id
        mock_tn.get_exec_rows_by_task_id.return_value = []

        engine = TaskEngine()
        engine._terminate_and_collect(1, mode='cancel')

        token = get_token(1)
        assert token.cancel_event.is_set()
        assert token.pause_event.is_set()

    def test_clear_token_on_task_run_finally(self):
        """_run 的 finally 块应调用 clear_token"""
        # 验证 clear_token 在 _run 的 finally 块中被调用
        # 通过检查 orchestrator.py 源码确认
        import inspect
        from services.task_engine.orchestrator import TaskEngine

        source = inspect.getsource(TaskEngine._run)
        assert 'clear_token(task_id)' in source, "_run finally 块应包含 clear_token(task_id)"

    def test_poll_until_done_uses_event_wait(self):
        """_poll_until_done 应使用 Event.wait 替代 time.sleep"""
        import inspect
        from services.task_engine.executor import FioExecutor

        source = inspect.getsource(FioExecutor._poll_until_done)
        assert 'pause_event.wait' in source, "_poll_until_done 应使用 pause_event.wait"
        assert 'cancel_event.wait' in source, "_poll_until_done 应使用 cancel_event.wait"


class TestMemoryLeakPrevention:
    """内存泄漏防护测试"""

    def setup_method(self):
        _tokens.clear()

    def test_clear_token_prevents_accumulation(self):
        """反复创建和清理 token 不会累积"""
        for i in range(1000):
            get_token(i)
            clear_token(i)
        assert len(_tokens) == 0

    def test_uncleared_tokens_accumulate(self):
        """未清理的 token 会累积（反面测试）"""
        for i in range(100):
            get_token(i)
        assert len(_tokens) == 100
        _tokens.clear()  # cleanup

    def test_thread_safety_of_get_token(self):
        """多线程并发 get_token 不应创建重复实例"""
        results = {}
        errors = []

        def worker(task_id):
            try:
                token = get_token(task_id)
                results.setdefault(task_id, []).append(id(token))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(1,)) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        assert not errors
        # 所有线程拿到的应该是同一个 token 实例
        assert len(set(results[1])) == 1, "并发 get_token 应返回同一实例"