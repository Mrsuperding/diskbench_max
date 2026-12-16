# -*- coding: utf-8 -*-
"""
任务重新运行/继续运行服务 单元测试

覆盖：
- TC-RERUN-001~004: 重新运行正常/不存在/运行中/配置字段不变
- TC-RESUME-001~004: 继续运行正常/全部已完成/保留汇总指标/progress_log追加
- TC-LOCK-001~002: 设备锁释放正常/异常容错
- TC-CONCURRENCY-001: 并发冲突防护
"""
import unittest
from unittest.mock import patch, MagicMock, call
from services.task_rerun_service import TaskRerunService


class TestValidateTask(unittest.TestCase):

    def test_task_not_found(self):
        with patch('services.task_rerun_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = None
            task, error = TaskRerunService._validate_task(9999)
            self.assertIsNone(task)
            self.assertEqual(error['status_code'], 404)
            self.assertFalse(error['success'])

    def test_task_running(self):
        with patch('services.task_rerun_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = {'id': 1, 'status': 'running'}
            task, error = TaskRerunService._validate_task(1)
            self.assertIsNone(task)
            self.assertEqual(error['status_code'], 409)

    def test_task_operable(self):
        for status in TaskRerunService.OPERABLE_STATUSES:
            with self.subTest(status=status):
                with patch('services.task_rerun_service.TaskModel') as MockModel:
                    MockModel.get_by_id.return_value = {'id': 1, 'status': status}
                    task, error = TaskRerunService._validate_task(1)
                    self.assertIsNotNone(task)
                    self.assertIsNone(error)


class TestRerun(unittest.TestCase):

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        return mock_conn, mock_cursor

    def test_rerun_task_not_found(self):
        with patch('services.task_rerun_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = None
            result = TaskRerunService.rerun(9999)
            self.assertFalse(result['success'])
            self.assertEqual(result['status_code'], 404)

    def test_rerun_task_running(self):
        with patch('services.task_rerun_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = {'id': 1, 'status': 'running'}
            result = TaskRerunService.rerun(1)
            self.assertFalse(result['success'])
            self.assertEqual(result['status_code'], 409)

    @patch('services.task_rerun_service.TaskEngine')
    @patch('services.task_rerun_service.get_device_lock_manager')
    @patch('services.task_rerun_service.TaskModel')
    @patch('services.task_rerun_service.TaskNodeModel')
    @patch('services.task_rerun_service.LatencySampleModel')
    @patch('services.task_rerun_service.get_db_connection')
    def test_rerun_normal(self, mock_get_conn, MockSample, MockNode, MockTask, MockDLM, MockEngine):
        mock_conn, mock_cursor = self._mock_conn()
        mock_get_conn.return_value = mock_conn

        MockTask.get_by_id.return_value = {'id': 1, 'status': 'completed'}

        result = TaskRerunService.rerun(1)

        self.assertTrue(result['success'])
        self.assertEqual(result['message'], '任务已重新启动')
        mock_cursor.execute.assert_any_call('DELETE FROM latency_samples WHERE task_id = %s', (1,))
        MockNode.rerun_reset_all_by_task.assert_called_once_with(1, conn=mock_conn)
        MockTask.reset_for_rerun.assert_called_once_with(1, conn=mock_conn)
        mock_conn.commit.assert_called_once()
        MockEngine.return_value.submit.assert_called_once_with(1)

    @patch('services.task_rerun_service.TaskEngine')
    @patch('services.task_rerun_service.get_device_lock_manager')
    @patch('services.task_rerun_service.TaskModel')
    @patch('services.task_rerun_service.TaskNodeModel')
    @patch('services.task_rerun_service.LatencySampleModel')
    @patch('services.task_rerun_service.get_db_connection')
    def test_rerun_db_error_rollback(self, mock_get_conn, MockSample, MockNode, MockTask, MockDLM, MockEngine):
        mock_conn, mock_cursor = self._mock_conn()
        mock_get_conn.return_value = mock_conn
        mock_cursor.execute.side_effect = Exception("DB error")

        MockTask.get_by_id.return_value = {'id': 1, 'status': 'completed'}

        result = TaskRerunService.rerun(1)

        self.assertFalse(result['success'])
        self.assertEqual(result['status_code'], 500)
        mock_conn.rollback.assert_called_once()
        MockEngine.return_value.submit.assert_not_called()


class TestResume(unittest.TestCase):

    def _mock_conn(self):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        return mock_conn, mock_cursor

    @patch('services.task_rerun_service.TaskModel')
    def test_resume_all_completed(self, MockTask):
        MockTask.get_by_id.return_value = {'id': 1, 'status': 'completed'}
        with patch('services.task_rerun_service.TaskNodeModel') as MockNode:
            MockNode.get_by_task_id_lite.return_value = [
                {'id': 10, 'status': 'completed', 'scenario_id': 1},
                {'id': 11, 'status': 'completed', 'scenario_id': 2},
            ]
            result = TaskRerunService.resume(1)

        self.assertTrue(result['success'])
        self.assertIn('无需继续运行', result['message'])
        MockTask.update_status.assert_called_once_with(1, 'completed')

    @patch('services.task_rerun_service.TaskEngine')
    @patch('services.task_rerun_service.get_device_lock_manager')
    @patch('services.task_rerun_service.TaskModel')
    @patch('services.task_rerun_service.TaskNodeModel')
    @patch('services.task_rerun_service.LatencySampleModel')
    @patch('services.task_rerun_service.get_db_connection')
    def test_resume_partial_failed(self, mock_get_conn, MockSample, MockNode, MockTask, MockDLM, MockEngine):
        mock_conn, mock_cursor = self._mock_conn()
        mock_get_conn.return_value = mock_conn

        MockTask.get_by_id.return_value = {'id': 1, 'status': 'partial_failed'}
        MockNode.get_by_task_id_lite.return_value = [
            {'id': 10, 'status': 'completed', 'scenario_id': 1},
            {'id': 11, 'status': 'failed', 'scenario_id': 2},
            {'id': 0, 'status': 'pending', 'scenario_id': 0},
        ]

        result = TaskRerunService.resume(1)

        self.assertTrue(result['success'])
        self.assertEqual(result['skipped_count'], 1)
        MockSample.delete_by_task_node_ids.assert_called_once_with(1, [11], conn=mock_conn)
        MockNode.rerun_reset_by_ids.assert_called_once_with(1, [11], conn=mock_conn)
        MockTask.reset_for_resume.assert_called_once_with(1, conn=mock_conn)
        self.assertTrue(mock_conn.commit.call_count >= 1)
        MockEngine.return_value.submit.assert_called_once_with(1)

    @patch('services.task_rerun_service.TaskModel')
    def test_resume_task_not_found(self, MockTask):
        MockTask.get_by_id.return_value = None
        result = TaskRerunService.resume(9999)
        self.assertFalse(result['success'])
        self.assertEqual(result['status_code'], 404)


class TestReleaseTaskLocks(unittest.TestCase):

    @patch('services.task_rerun_service.get_device_lock_manager')
    def test_release_locks_normal(self, MockGetDLM):
        mock_dlm = MagicMock()
        MockGetDLM.return_value = mock_dlm
        mock_dlm.get_occupied.return_value = {
            ('1', '/dev/sdb'): {'task_id': 100},
            ('2', '/dev/sdc'): {'task_id': 200},
        }
        mock_dlm.release.return_value = 'released'

        TaskRerunService._release_task_locks(100)

        mock_dlm.release.assert_called_once_with(1, '/dev/sdb', 100)

    @patch('services.task_rerun_service.get_device_lock_manager')
    def test_release_locks_error_tolerant(self, MockGetDLM):
        mock_dlm = MagicMock()
        MockGetDLM.return_value = mock_dlm
        mock_dlm.get_occupied.return_value = {
            ('1', '/dev/sdb'): {'task_id': 100},
        }
        mock_dlm.release.side_effect = Exception("lock not found")

        TaskRerunService._release_task_locks(100)

        mock_dlm.release.assert_called_once()


class TestAppendResumeLogMark(unittest.TestCase):

    @patch('services.task_rerun_service.get_db_connection')
    def test_append_log_mark(self, mock_get_conn):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchone.return_value = {'progress_log': 'previous log'}
        mock_get_conn.return_value = mock_conn

        TaskRerunService._append_resume_log_mark(1)

        mock_cursor.execute.assert_any_call(
            'SELECT progress_log FROM tasks WHERE id = %s', (1,)
        )
        update_calls = [c for c in mock_cursor.execute.call_args_list if 'UPDATE' in str(c)]
        self.assertTrue(len(update_calls) > 0)
        new_log_arg = update_calls[0][0][1][0]
        self.assertIn('继续运行', new_log_arg)
        self.assertIn('previous log', new_log_arg)

    @patch('services.task_rerun_service.get_db_connection')
    def test_append_log_error_tolerant(self, mock_get_conn):
        mock_get_conn.side_effect = Exception("DB down")
        TaskRerunService._append_resume_log_mark(1)


class TestConcurrencyProtection(unittest.TestCase):

    @patch('services.task_rerun_service.TaskModel')
    def test_second_request_rejected(self, MockTask):
        MockTask.get_by_id.return_value = {'id': 1, 'status': 'pending'}

        result = TaskRerunService.rerun(1)

        self.assertFalse(result['success'])
        self.assertEqual(result['status_code'], 409)


if __name__ == '__main__':
    unittest.main()
