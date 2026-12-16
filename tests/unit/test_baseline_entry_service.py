# -*- coding: utf-8 -*-
"""
BaselineEntryService 单元测试

覆盖：
- TC-BE-SVC-001: check_existing 校验 category 为空
- TC-BE-SVC-002: check_existing 校验 test_cases 为空
- TC-BE-SVC-003: enter_from_task 校验 task 状态非 completed/partial_failed
- TC-BE-SVC-004: enter_from_task 校验 entries 为空
- TC-BE-SVC-005: enter_from_task 校验 test_case 为空
- TC-BE-SVC-006: enter_from_task 校验 iops < 0
- TC-BE-SVC-007: enter_from_task 正常录入（completed 状态）
- TC-BE-SVC-008: enter_from_task 正常录入（partial_failed 状态）
- TC-BE-SVC-009: extract_entries_from_task 任务级汇总
- TC-BE-SVC-010: extract_entries_from_task 子任务明细

预置条件：使用 mock 替代 TaskModel、BaselineEntryModel
"""
import unittest
from unittest.mock import patch, MagicMock
from services.baseline_entry_service import BaselineEntryService


class TestCheckExistingValidation(unittest.TestCase):
    """TC-BE-SVC-001~002: check_existing 校验"""

    def test_category_empty(self):
        """TC-BE-SVC-001: category 为空"""
        with self.assertRaises(ValueError) as ctx:
            BaselineEntryService.check_existing('', 'V1.0', '节点A', ['test1'])
        self.assertIn('分类', str(ctx.exception))

    def test_test_cases_empty(self):
        """TC-BE-SVC-002: test_cases 为空"""
        with self.assertRaises(ValueError) as ctx:
            BaselineEntryService.check_existing('分类A', 'V1.0', '节点A', [])
        self.assertIn('测试用例', str(ctx.exception))


class TestEnterFromTaskValidation(unittest.TestCase):
    """TC-BE-SVC-003~006: enter_from_task 校验"""

    def test_task_status_invalid(self):
        """TC-BE-SVC-003: task 状态非 completed/partial_failed/failed"""
        with patch('services.baseline_entry_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = {
                'id': 1, 'status': 'running', 'name': 'test'
            }
            with self.assertRaises(ValueError) as ctx:
                BaselineEntryService.enter_from_task(
                    1, '分类', 'V1.0', '节点A',
                    [{'test_case': 't1', 'iops': 100}], 'admin'
                )
            self.assertIn('仅已完成、部分失败或失败', str(ctx.exception))

    def test_entries_empty(self):
        """TC-BE-SVC-004: entries 为空"""
        with patch('services.baseline_entry_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = {
                'id': 1, 'status': 'completed', 'name': 'test'
            }
            with self.assertRaises(ValueError) as ctx:
                BaselineEntryService.enter_from_task(
                    1, '分类', 'V1.0', '节点A', [], 'admin'
                )
            self.assertIn('无可用性能数据', str(ctx.exception))

    def test_test_case_empty(self):
        """TC-BE-SVC-005: test_case 为空"""
        with patch('services.baseline_entry_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = {
                'id': 1, 'status': 'completed', 'name': 'test'
            }
            with self.assertRaises(ValueError) as ctx:
                BaselineEntryService.enter_from_task(
                    1, '分类', 'V1.0', '节点A',
                    [{'test_case': '', 'iops': 100}], 'admin'
                )
            self.assertIn('测试用例标识不能为空', str(ctx.exception))

    def test_iops_negative(self):
        """TC-BE-SVC-006: iops < 0"""
        with patch('services.baseline_entry_service.TaskModel') as MockModel:
            MockModel.get_by_id.return_value = {
                'id': 1, 'status': 'completed', 'name': 'test'
            }
            with self.assertRaises(ValueError) as ctx:
                BaselineEntryService.enter_from_task(
                    1, '分类', 'V1.0', '节点A',
                    [{'test_case': 't1', 'iops': -1}], 'admin'
                )
            self.assertIn('IOPS', str(ctx.exception))


class TestEnterFromTaskSuccess(unittest.TestCase):
    """TC-BE-SVC-007~008: enter_from_task 正常录入"""

    @patch('services.baseline_entry_service.BaselineEntryModel')
    @patch('services.baseline_entry_service.TaskModel')
    def test_completed_status(self, MockTask, MockEntry):
        """TC-BE-SVC-007: completed 状态正常录入"""
        MockTask.get_by_id.return_value = {
            'id': 517, 'status': 'completed', 'name': 'test_task'
        }
        MockEntry.enter_from_task.return_value = {
            'new_categories': 1,
            'new_versions': 1,
            'new_envs': 1,
            'new_entries': 2,
            'updated_entries': 0,
            'env_id': 55,
        }
        result = BaselineEntryService.enter_from_task(
            517, '分类A', 'V1.0', '节点A',
            [{'test_case': 't1', 'iops': 100},
             {'test_case': 't2', 'iops': 200}],
            'admin'
        )
        self.assertEqual(result['new_entries'], 2)
        self.assertEqual(result['updated_entries'], 0)
        self.assertEqual(result['env_id'], 55)

    @patch('services.baseline_entry_service.BaselineEntryModel')
    @patch('services.baseline_entry_service.TaskModel')
    def test_partial_failed_status(self, MockTask, MockEntry):
        """TC-BE-SVC-008: partial_failed 状态正常录入"""
        MockTask.get_by_id.return_value = {
            'id': 517, 'status': 'partial_failed', 'name': 'test_task'
        }
        MockEntry.enter_from_task.return_value = {
            'new_categories': 0,
            'new_versions': 0,
            'new_envs': 0,
            'new_entries': 0,
            'updated_entries': 1,
            'env_id': 55,
        }
        result = BaselineEntryService.enter_from_task(
            517, '分类A', 'V1.0', '节点A',
            [{'test_case': 't1', 'iops': 100}],
            'admin'
        )
        self.assertEqual(result['updated_entries'], 1)


class TestExtractEntries(unittest.TestCase):
    """TC-BE-SVC-009~010: extract_entries_from_task"""

    @patch('services.baseline_entry_service.SubTaskModel')
    @patch('services.baseline_entry_service.TaskModel')
    @patch('routes.tasks.task_detail._compute_aggregation')
    def test_task_summary(self, mock_agg, MockTask, MockSub):
        """TC-BE-SVC-009: 任务级汇总"""
        MockTask.get_by_id.return_value = {
            'id': 517, 'name': 'perf_test', 'status': 'completed'
        }
        MockSub.get_by_task_id_lite.return_value = [{'id': 1, 'status': 'completed'}]
        mock_agg.return_value = {
            'total': {
                'iops': 12000,
                'bw': 48.8,
                'lat_avg': 79800,
                'lat_99': 152300,
                'lat_max': 5800000,
                'iops_read': 12000,
                'iops_write': 0,
                'bw_read': 48.8,
                'bw_write': 0,
                'lat_9999': 320500,
            },
            'by_io_model': [],
        }

        entries = BaselineEntryService.extract_entries_from_task(517, 'task_summary')
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['test_case'], 'perf_test_汇总')
        self.assertEqual(entries[0]['iops'], 12000)
        self.assertEqual(entries[0]['lat_ms'], 79.8)
        self.assertEqual(entries[0]['lat_99_ms'], 152.3)
        self.assertEqual(entries[0]['lat_max_ms'], 5800.0)
        self.assertEqual(entries[0]['lat_p9999_ms'], 320.5)

    @patch('services.baseline_entry_service.SubTaskModel')
    @patch('services.baseline_entry_service.TaskModel')
    @patch('routes.tasks.task_detail._compute_aggregation')
    def test_subtask_detail(self, mock_agg, MockTask, MockSub):
        """TC-BE-SVC-010: 子任务明细"""
        MockTask.get_by_id.return_value = {
            'id': 517, 'name': 'perf_test', 'status': 'completed'
        }
        MockSub.get_by_task_id_lite.return_value = [{'id': 1, 'status': 'completed'}]
        mock_agg.return_value = {
            'total': None,
            'by_io_model': [
                {
                    'label': '场景A_2VM_3VOL_4k_100R0W_100%Rand_1D',
                    'base_label': '4k_100R0W_100%Rand_1D',
                    'iops': 12000,
                    'bw': 48.8,
                    'lat_avg': 79800,
                    'lat_99': 152300,
                    'lat_max': 5800000,
                    'iops_read': 12000,
                    'iops_write': 0,
                    'bw_read': 48.8,
                    'bw_write': 0,
                    'lat_9999': 320500,
                },
                {
                    'label': '场景A_2VM_3VOL_4k_0R100W_100%Rand_1D',
                    'base_label': '4k_0R100W_100%Rand_1D',
                    'iops': 10000,
                    'bw': 39.8,
                    'lat_avg': 97600,
                    'lat_99': 185100,
                    'lat_max': 6000000,
                    'iops_read': 0,
                    'iops_write': 10000,
                    'bw_read': 0,
                    'bw_write': 39.8,
                    'lat_9999': 350000,
                },
            ],
        }

        entries = BaselineEntryService.extract_entries_from_task(517, 'subtask_detail')
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]['test_case'], '场景A_2VM_3VOL_4k_100R0W_100%Rand_1D')
        self.assertEqual(entries[0]['iops'], 12000)
        self.assertEqual(entries[0]['lat_ms'], 79.8)
        self.assertEqual(entries[1]['test_case'], '场景A_2VM_3VOL_4k_0R100W_100%Rand_1D')
        self.assertEqual(entries[1]['iops'], 10000)


if __name__ == '__main__':
    unittest.main()
