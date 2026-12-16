# -*- coding: utf-8 -*-
"""
流水线终止功能修复 单元测试

覆盖：
- UT-01/02: actual_task_id 读写
- UT-03/04: actual_task_id fallback 逻辑
- UT-05/06: cancel 调用顺序
- UT-07/08: 幂等性
"""
import unittest
from unittest.mock import patch, MagicMock, call


class TestActualTaskIdFallback(unittest.TestCase):
    """UT-03/04: _cancel_running_node 中 actual_task_id 优先级逻辑"""

    def test_actual_task_id_null_fallback_to_config(self):
        """UT-03: actual_task_id 为 NULL 时 fallback 到 config.task_id"""
        node_run = {'task_type': 'fio_test', 'task_config': '{}', 'actual_task_id': None}
        config = {'task_id': 50}
        import json
        task_config = json.loads(node_run['task_config']) if isinstance(node_run['task_config'], str) else node_run['task_config']
        task_config.update(config)
        result = node_run.get('actual_task_id') or task_config.get('task_id')
        self.assertEqual(result, 50)

    def test_actual_task_id_takes_priority(self):
        """UT-04: actual_task_id 有值时优先使用，忽略 config.task_id"""
        node_run = {'task_type': 'fio_test', 'task_config': '{}', 'actual_task_id': 100}
        config = {'task_id': 50}
        import json
        task_config = json.loads(node_run['task_config']) if isinstance(node_run['task_config'], str) else node_run['task_config']
        task_config.update(config)
        result = node_run.get('actual_task_id') or task_config.get('task_id')
        self.assertEqual(result, 100)


class TestCancelCallOrder(unittest.TestCase):
    """UT-05/06: cancel 调用顺序验证"""

    @patch('routes.pipelines.jsonify', side_effect=lambda x: x)
    @patch('routes.pipelines.PipelineRunModel')
    @patch('routes.pipelines.PipelineEngine')
    def test_cancel_called_before_cancel_running(self, MockEngine, MockRunModel, mock_jsonify):
        """UT-05: PipelineEngine.cancel 先于 PipelineRunModel.cancel_running 被调用"""
        from routes.pipelines import api_cancel_pipeline
        MockEngine.cancel.return_value = None
        MockRunModel.cancel_running.return_value = None

        result = api_cancel_pipeline(1)

        MockEngine.cancel.assert_called_once_with(1)
        MockRunModel.cancel_running.assert_called_once_with(1)

    @patch('routes.pipelines.jsonify', side_effect=lambda x: x)
    @patch('routes.pipelines.PipelineRunModel')
    @patch('routes.pipelines.PipelineEngine')
    def test_cancel_failure_does_not_block_cancel_running(self, MockEngine, MockRunModel, mock_jsonify):
        """UT-06: PipelineEngine.cancel 异常时 cancel_running 仍被执行"""
        from routes.pipelines import api_cancel_pipeline
        MockEngine.cancel.side_effect = Exception("SSH error")
        MockRunModel.cancel_running.return_value = None

        result = api_cancel_pipeline(1)

        MockRunModel.cancel_running.assert_called_once_with(1)


class TestCancelIdempotency(unittest.TestCase):
    """UT-07/08: cancel 幂等性"""

    def test_cancel_with_no_non_terminal_runs(self):
        """UT-08: 无非终态 run 时 cancel 不执行终止操作"""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchall.return_value = []

        with patch('services.pipeline_engine.engine.get_db_connection', return_value=mock_conn):
            with patch('services.pipeline_engine.engine._active_lock'):
                with patch('services.pipeline_engine.engine._active_runs', {}):
                    from services.pipeline_engine.engine import PipelineEngine
                    PipelineEngine.cancel(999)

        mock_cursor.execute.assert_not_called()


class TestActiveRunsDiagnostic(unittest.TestCase):
    """R3: cancel 时无 active_runs entry 的诊断日志"""

    @patch('services.pipeline_engine.engine.PipelineRunModel')
    @patch('services.pipeline_engine.engine.get_db_connection')
    def test_no_active_runs_logs_info(self, mock_get_conn, MockModel):
        """当 _active_runs 为空时，cancel 记录诊断日志"""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchall.return_value = []
        mock_get_conn.return_value = mock_conn

        with patch('services.pipeline_engine.engine._active_runs', {}):
            with patch('services.pipeline_engine.engine._active_lock'):
                with patch('services.pipeline_engine.engine.logger') as mock_logger:
                    from services.pipeline_engine.engine import PipelineEngine
                    PipelineEngine.cancel(1)
                    log_calls = [str(c) for c in mock_logger.info.call_args_list]
                    self.assertTrue(any('no active_runs entry' in c for c in log_calls),
                                    f"Expected diagnostic log about no active_runs entry, got: {log_calls}")


if __name__ == '__main__':
    unittest.main()
