# -*- coding: utf-8 -*-
"""
HandlerChain 集成测试

验证 _run_with_subtasks 通过 HandlerChain.execute() 编排后：
1. 所有 7 个 Handler 按序执行
2. ctx 在 Handler 间正确传递数据
3. on_failure 策略生效（abort/skip）
4. 暂停状态跳过逻辑保留
"""
import pytest
from unittest.mock import MagicMock, patch, PropertyMock
from services.task_engine.handlers.base import HandlerContext, HandlerChain, Handler, StepStatus
from services.task_engine.handlers.init_handler import InitHandler
from services.task_engine.handlers.pre_check_handler import PreCheckHandler
from services.task_engine.handlers.aggregate_handler import AggregateHandler
from services.task_engine.handlers.cleanup_handler import CleanupHandler
from services.task_engine.handlers.complete_handler import CompleteHandler
from services.task_engine.handlers.test_execute_handler import TestExecuteHandler


class TestInitHandler:
    """InitHandler 测试"""

    def test_sets_started_at(self):
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set_log_func(lambda tid, msg: None)
        handler = InitHandler()
        handler.execute(ctx)
        assert ctx.get('started_at') is not None
        assert len(ctx.get('started_at')) == 19  # YYYY-MM-DD HH:MM:SS

    def test_logs_completion(self):
        logs = []
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set_log_func(lambda tid, msg: logs.append(msg))
        handler = InitHandler()
        handler.execute(ctx)
        assert any('初始化完成' in m for m in logs)


class TestPreCheckHandler:
    """PreCheckHandler 测试"""

    def test_calls_engine_pre_check(self):
        engine = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[{'node_id': 1, 'host': '10.0.0.1'}])
        ctx.set('engine', engine)
        ctx.set_log_func(lambda tid, msg: None)
        handler = PreCheckHandler()
        handler.execute(ctx)
        engine._pre_check_subtasks.assert_called_once()

    def test_on_failure_abort(self):
        handler = PreCheckHandler()
        assert handler.on_failure() == 'abort'


class TestAggregateHandler:
    """AggregateHandler 测试"""

    def test_calls_engine_aggregate_when_results_exist(self):
        engine = MagicMock()
        conn = MagicMock()
        cursor = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set('engine', engine)
        ctx.set('all_results', [{'sub_task_id': 1}])
        ctx.set('conn', conn)
        ctx.set('cursor', cursor)
        ctx.set_log_func(lambda tid, msg: None)
        handler = AggregateHandler()
        handler.execute(ctx)
        engine._aggregate_subtasks.assert_called_once()

    def test_skips_when_no_results(self):
        engine = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set('engine', engine)
        ctx.set('all_results', [])
        ctx.set_log_func(lambda tid, msg: None)
        handler = AggregateHandler()
        handler.execute(ctx)
        engine._aggregate_subtasks.assert_not_called()

    def test_on_failure_skip(self):
        handler = AggregateHandler()
        assert handler.on_failure() == 'skip'


class TestCleanupHandler:
    """CleanupHandler 测试"""

    def test_calls_engine_cleanup(self):
        engine = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[{'id': 1}])
        ctx.set('engine', engine)
        ctx.set('all_results', [{'sub_task_id': 1}])
        ctx.set('group_errors', [])
        ctx.set_log_func(lambda tid, msg: None)
        handler = CleanupHandler()
        handler.execute(ctx)
        engine._finalize_task_cleanup.assert_called_once_with(1, [{'id': 1}], [], [{'sub_task_id': 1}])

    def test_on_failure_skip(self):
        handler = CleanupHandler()
        assert handler.on_failure() == 'skip'


class TestCompleteHandler:
    """CompleteHandler 测试"""

    def test_skips_when_paused(self):
        """暂停状态跳过状态更新"""
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set('all_results', [])
        ctx.set('group_errors', [])
        ctx.set('conn', MagicMock())
        ctx.set_log_func(lambda tid, msg: None)
        handler = CompleteHandler()
        with patch('services.task_engine.handlers.complete_handler.TaskModel') as mock_task:
            mock_task.get_status_by_id.return_value = 'paused'
            mock_task.update_status = MagicMock()
            handler.execute(ctx)
            mock_task.update_status.assert_not_called()

    def test_skips_when_stopped(self):
        """停止状态跳过状态更新"""
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set('all_results', [])
        ctx.set('group_errors', [])
        ctx.set('conn', MagicMock())
        ctx.set_log_func(lambda tid, msg: None)
        handler = CompleteHandler()
        with patch('services.task_engine.handlers.complete_handler.TaskModel') as mock_task:
            mock_task.get_status_by_id.return_value = 'stopped'
            handler.execute(ctx)
            mock_task.update_status.assert_not_called()

    def test_updates_completed_when_no_errors(self):
        """无错误时标记 completed"""
        conn = MagicMock()
        cursor = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set('all_results', [{'sub_task_id': 1}])
        ctx.set('group_errors', [])
        ctx.set('conn', MagicMock())
        ctx.set_log_func(lambda tid, msg: None)
        handler = CompleteHandler()
        with patch('services.task_engine.handlers.complete_handler.TaskModel') as mock_task, \
             patch('services.task_engine.handlers.complete_handler.get_db_connection', return_value=conn):
            mock_task.get_status_by_id.return_value = 'running'
            conn.cursor.return_value = cursor
            handler.execute(ctx)
            # Verify UPDATE to completed was executed
            assert cursor.execute.called
            sql_arg = cursor.execute.call_args[0][0]
            assert 'completed' in sql_arg

    def test_updates_partial_failed_when_some_errors(self):
        """有错误且有结果时标记 partial_failed"""
        conn = MagicMock()
        cursor = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set('all_results', [{'sub_task_id': 1}])
        ctx.set('group_errors', ['group1: error'])
        ctx.set('conn', MagicMock())
        ctx.set_log_func(lambda tid, msg: None)
        handler = CompleteHandler()
        with patch('services.task_engine.handlers.complete_handler.TaskModel') as mock_task, \
             patch('services.task_engine.handlers.complete_handler.get_db_connection', return_value=conn):
            mock_task.get_status_by_id.return_value = 'running'
            conn.cursor.return_value = cursor
            handler.execute(ctx)
            sql_arg = cursor.execute.call_args[0][0]
            assert 'partial_failed' in sql_arg

    def test_updates_failed_when_all_errors(self):
        """有错误且无结果时标记 failed"""
        conn = MagicMock()
        cursor = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set('all_results', [])
        ctx.set('group_errors', ['group1: error'])
        ctx.set('conn', MagicMock())
        ctx.set_log_func(lambda tid, msg: None)
        handler = CompleteHandler()
        with patch('services.task_engine.handlers.complete_handler.TaskModel') as mock_task, \
             patch('services.task_engine.handlers.complete_handler.get_db_connection', return_value=conn):
            mock_task.get_status_by_id.return_value = 'running'
            conn.cursor.return_value = cursor
            handler.execute(ctx)
            sql_arg = cursor.execute.call_args[0][0]
            assert 'failed' in sql_arg
            assert 'partial_failed' not in sql_arg

    def test_on_failure_abort(self):
        handler = CompleteHandler()
        assert handler.on_failure() == 'abort'


class TestTestExecuteHandler:
    """TestExecuteHandler 测试"""

    def test_skips_when_paused(self):
        """暂停状态跳过测试执行"""
        engine = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[{'node_id': 1, 'host': '10.0.0.1'}])
        ctx.set('engine', engine)
        ctx.set_log_func(lambda tid, msg: None)
        handler = TestExecuteHandler()
        with patch('services.task_engine.handlers.test_execute_handler.TaskModel') as mock_task:
            mock_task.get_status_by_id.return_value = 'paused'
            handler.execute(ctx)
            assert ctx.get('all_results') == []
            assert ctx.get('group_errors') == []
            engine._run_subtask_group.assert_not_called()

    def test_on_failure_skip(self):
        handler = TestExecuteHandler()
        assert handler.on_failure() == 'skip'


class TestHandlerChainExecution:
    """HandlerChain 端到端编排测试"""

    def test_chain_executes_all_handlers_in_order(self):
        """验证 7 个 Handler 按序执行"""
        execution_order = []

        class TrackingInit(InitHandler):
            def execute(self, ctx):
                execution_order.append('init')
                super().execute(ctx)

        class TrackingPreCheck(PreCheckHandler):
            def execute(self, ctx):
                execution_order.append('pre_check')
                engine = ctx.get('engine')
                engine._pre_check_subtasks(ctx.sub_tasks, ctx.task_id)

        class TrackingSysinfo(Handler):
            name = 'sysinfo'
            description = 'sysinfo'
            def execute(self, ctx):
                execution_order.append('sysinfo')
            def on_failure(self):
                return 'skip'

        class TrackingTestExecute(TestExecuteHandler):
            def execute(self, ctx):
                execution_order.append('test_execute')
                ctx.set('all_results', [{'sub_task_id': 1}])
                ctx.set('group_errors', [])

        class TrackingAggregate(AggregateHandler):
            def execute(self, ctx):
                execution_order.append('aggregate')
                super().execute(ctx)

        class TrackingCleanup(CleanupHandler):
            def execute(self, ctx):
                execution_order.append('cleanup')
                super().execute(ctx)

        class TrackingComplete(CompleteHandler):
            def execute(self, ctx):
                execution_order.append('complete')
                # 不实际执行 DB 操作

        engine = MagicMock()
        ctx = HandlerContext(task_id=1, sub_tasks=[{'node_id': 1, 'host': '10.0.0.1'}])
        ctx.set_log_func(lambda tid, msg: None)
        ctx.set('engine', engine)
        ctx.set('conn', MagicMock())
        ctx.set('cursor', MagicMock())

        chain = HandlerChain([
            TrackingInit(),
            TrackingPreCheck(),
            TrackingSysinfo(),
            TrackingTestExecute(),
            TrackingAggregate(),
            TrackingCleanup(),
            TrackingComplete(),
        ])
        chain.execute(ctx)

        assert execution_order == ['init', 'pre_check', 'sysinfo', 'test_execute', 'aggregate', 'cleanup', 'complete']

    def test_chain_abort_stops_on_pre_check_failure(self):
        """PreCheckHandler 失败时 abort 终止后续"""
        engine = MagicMock()
        engine._pre_check_subtasks.side_effect = Exception('SSH failed')

        ctx = HandlerContext(task_id=1, sub_tasks=[{'node_id': 1, 'host': '10.0.0.1'}])
        ctx.set_log_func(lambda tid, msg: None)
        ctx.set('engine', engine)

        chain = HandlerChain([
            InitHandler(),
            PreCheckHandler(),
        ])

        with pytest.raises(Exception, match='SSH failed'):
            chain.execute(ctx)

        # init 应该完成，pre_check 应该失败
        assert ctx.get_step('init')['status'] == StepStatus.COMPLETED
        assert ctx.get_step('pre_check')['status'] == StepStatus.FAILED

    def test_chain_skip_continues_on_test_execute_failure(self):
        """TestExecuteHandler 失败时 skip 继续后续"""
        class FailingTestExecute(Handler):
            name = 'test_execute'
            description = 'fails'
            def execute(self, ctx):
                raise Exception('FIO failed')
            def on_failure(self):
                return 'skip'

        class TrackingHandler(Handler):
            name = 'after_test'
            description = 'after'
            executed = False
            def execute(self, ctx):
                TrackingHandler.executed = True
            def on_failure(self):
                return 'skip'

        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set_log_func(lambda tid, msg: None)

        chain = HandlerChain([
            FailingTestExecute(),
            TrackingHandler(),
        ])
        chain.execute(ctx)

        assert TrackingHandler.executed is True
        assert ctx.get_step('test_execute')['status'] == StepStatus.FAILED
        assert ctx.get_step('after_test')['status'] == StepStatus.COMPLETED

    def test_ctx_passes_data_between_handlers(self):
        """验证 ctx 在 Handler 间传递数据"""
        class ProducerHandler(Handler):
            name = 'producer'
            description = 'produces data'
            def execute(self, ctx):
                ctx.set('all_results', [1, 2, 3])
                ctx.set('group_errors', ['err1'])
            def on_failure(self):
                return 'skip'

        class ConsumerHandler(Handler):
            name = 'consumer'
            description = 'consumes data'
            def execute(self, ctx):
                assert ctx.get('all_results') == [1, 2, 3]
                assert ctx.get('group_errors') == ['err1']
            def on_failure(self):
                return 'skip'

        ctx = HandlerContext(task_id=1, sub_tasks=[])
        ctx.set_log_func(lambda tid, msg: None)

        chain = HandlerChain([ProducerHandler(), ConsumerHandler()])
        chain.execute(ctx)

        assert ctx.get_step('producer')['status'] == StepStatus.COMPLETED
        assert ctx.get_step('consumer')['status'] == StepStatus.COMPLETED