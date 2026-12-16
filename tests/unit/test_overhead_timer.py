# -*- coding: utf-8 -*-
"""
OverheadTimer 单元测试
"""
import time
import unittest
from services.monitoring.overhead_timer import OverheadTimer


class TestOverheadTimer(unittest.TestCase):

    def test_normal_timing(self):
        timer = OverheadTimer(1, 60)
        timer.start_phase('ssh_connect')
        time.sleep(0.05)
        elapsed = timer.end_phase('ssh_connect')
        self.assertGreater(elapsed, 0.03)
        s = timer.summary()
        self.assertIn('subtask=1', s)
        self.assertIn('SSH=', s)

    def test_skip_phase(self):
        timer = OverheadTimer(2, 60)
        timer.skip_phase('deploy_check')
        d = timer.to_dict()
        self.assertEqual(d['deploy_check'], 0.0)

    def test_unstarted_phase_shows_zero(self):
        timer = OverheadTimer(3, 60)
        timer.start_phase('fio_run')
        timer.end_phase('fio_run')
        d = timer.to_dict()
        self.assertEqual(d['deploy_check'], 0.0)
        self.assertEqual(d['ssh_connect'], 0.0)

    def test_overhead_alert_triggered(self):
        timer = OverheadTimer(4, 10)
        timer._phases['fio_run'] = 10.0
        timer._phases['data_collect'] = 5.0
        alert = timer.check_overhead_alert()
        self.assertIsNotNone(alert)
        self.assertIn('30%', alert)

    def test_overhead_alert_not_triggered(self):
        timer = OverheadTimer(5, 60)
        timer._phases['fio_run'] = 60.0
        timer._phases['ssh_connect'] = 5.0
        alert = timer.check_overhead_alert()
        self.assertIsNone(alert)

    def test_to_dict(self):
        timer = OverheadTimer(6, 60)
        timer._phases = {
            'deploy_check': 2.0, 'ssh_connect': 3.0, 'fio_run': 60.0,
            'data_collect': 10.0, 'db_write': 5.0
        }
        d = timer.to_dict()
        self.assertEqual(d['sub_task_id'], 6)
        self.assertEqual(d['deploy_check'], 2.0)
        self.assertEqual(d['total_overhead'], 80.0)

    def test_auto_end_previous_phase(self):
        timer = OverheadTimer(7, 60)
        timer.start_phase('ssh_connect')
        time.sleep(0.02)
        timer.start_phase('deploy_check')
        self.assertIn('ssh_connect', timer._phases)
        self.assertGreater(timer._phases['ssh_connect'], 0.01)


if __name__ == '__main__':
    unittest.main()
