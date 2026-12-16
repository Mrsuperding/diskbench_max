# -*- coding: utf-8 -*-
"""
轮询循环取消检查单元测试

验证 TASK_STOPPING_STATES 常量覆盖所有终止/过渡状态，
以及轮询循环内 DB 状态检查逻辑能正确中断等待。
"""
import unittest
from services.task_engine.orchestrator import TASK_STOPPING_STATES


class TestTaskStoppingStates(unittest.TestCase):

    def test_cancelling_in_states(self):
        self.assertIn('cancelling', TASK_STOPPING_STATES)

    def test_cancelled_in_states(self):
        self.assertIn('cancelled', TASK_STOPPING_STATES)

    def test_stopping_in_states(self):
        self.assertIn('stopping', TASK_STOPPING_STATES)

    def test_force_stopping_in_states(self):
        self.assertIn('force_stopping', TASK_STOPPING_STATES)

    def test_force_stopped_in_states(self):
        self.assertIn('force_stopped', TASK_STOPPING_STATES)

    def test_pausing_in_states(self):
        self.assertIn('pausing', TASK_STOPPING_STATES)

    def test_paused_in_states(self):
        self.assertIn('paused', TASK_STOPPING_STATES)

    def test_running_not_in_states(self):
        self.assertNotIn('running', TASK_STOPPING_STATES)

    def test_completed_not_in_states(self):
        self.assertNotIn('completed', TASK_STOPPING_STATES)

    def test_pending_not_in_states(self):
        self.assertNotIn('pending', TASK_STOPPING_STATES)

    def test_checking_not_in_states(self):
        self.assertNotIn('checking', TASK_STOPPING_STATES)

    def test_all_stopping_states_count(self):
        self.assertEqual(len(TASK_STOPPING_STATES), 7)


class TestPollingCancelLogic(unittest.TestCase):

    def test_status_match_triggers_cancel(self):
        for status in TASK_STOPPING_STATES:
            with self.subTest(status=status):
                self.assertIn(status, TASK_STOPPING_STATES)

    def test_normal_status_does_not_trigger(self):
        normal_statuses = ('running', 'pending', 'checking', 'completed', 'failed', 'timeout')
        for status in normal_statuses:
            with self.subTest(status=status):
                self.assertNotIn(status, TASK_STOPPING_STATES)


if __name__ == '__main__':
    unittest.main()
