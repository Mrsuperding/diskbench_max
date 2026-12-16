# -*- coding: utf-8 -*-
"""
BaselineEntryModel 单元测试

覆盖：
- TC-BE-MOD-001: _ensure_category 新建分类
- TC-BE-MOD-002: _ensure_category 复用已存在分类
- TC-BE-MOD-003: _ensure_version 新建版本
- TC-BE-MOD-004: _ensure_version 复用已存在版本
- TC-BE-MOD-005: _ensure_environment 新建环境
- TC-BE-MOD-006: _ensure_environment 复用已存在环境
- TC-BE-MOD-007: _upsert_perf_data 新建条目（INSERT）
- TC-BE-MOD-008: _upsert_perf_data 更新条目（UPDATE 仅非空字段）
- TC-BE-MOD-009: check_existing 归属信息存在时返回已匹配条目
- TC-BE-MOD-010: check_existing 归属信息不存在时返回空列表
- TC-BE-MOD-011: enter_from_task 完整流程（新建分类+版本+环境+条目+审计日志）
- TC-BE-MOD-012: enter_from_task 混合操作（部分新建+部分更新）
- TC-BE-MOD-013: enter_from_task 事务回滚（中途异常→全量回滚）

预置条件：使用 mock 替代真实数据库连接
"""
import unittest
from unittest.mock import patch, MagicMock, call
from models.baseline_entry import BaselineEntryModel


class TestEnsureCategory(unittest.TestCase):
    """TC-BE-MOD-001~002: _ensure_category"""

    def _mock_conn(self, fetch_result=None):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = fetch_result
        mock_cursor.lastrowid = 100
        mock_conn.execute.return_value = mock_cursor
        return mock_conn

    def test_new_category(self):
        """TC-BE-MOD-001: 新建分类"""
        mock_conn = self._mock_conn(fetch_result=None)
        result = BaselineEntryModel._ensure_category(mock_conn, '新分类')
        self.assertEqual(result, (100, True))

    def test_existing_category(self):
        """TC-BE-MOD-002: 复用已存在分类"""
        mock_conn = self._mock_conn(fetch_result={'id': 50, 'name': '已有分类'})
        result = BaselineEntryModel._ensure_category(mock_conn, '已有分类')
        self.assertEqual(result, (50, False))


class TestEnsureVersion(unittest.TestCase):
    """TC-BE-MOD-003~004: _ensure_version"""

    def _mock_conn(self, fetch_result=None):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = fetch_result
        mock_cursor.lastrowid = 200
        mock_conn.execute.return_value = mock_cursor
        return mock_conn

    def test_new_version(self):
        """TC-BE-MOD-003: 新建版本"""
        mock_conn = self._mock_conn(fetch_result=None)
        result = BaselineEntryModel._ensure_version(mock_conn, 1, 'V3.0')
        self.assertEqual(result, (200, True))

    def test_existing_version(self):
        """TC-BE-MOD-004: 复用已存在版本"""
        mock_conn = self._mock_conn(fetch_result={'id': 80, 'version': 'V2.0'})
        result = BaselineEntryModel._ensure_version(mock_conn, 1, 'V2.0')
        self.assertEqual(result, (80, False))


class TestEnsureEnvironment(unittest.TestCase):
    """TC-BE-MOD-005~006: _ensure_environment"""

    def _mock_conn(self, fetch_result=None):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = fetch_result
        mock_cursor.lastrowid = 300
        mock_conn.execute.return_value = mock_cursor
        return mock_conn

    def test_new_environment(self):
        """TC-BE-MOD-005: 新建环境"""
        mock_conn = self._mock_conn(fetch_result=None)
        result = BaselineEntryModel._ensure_environment(mock_conn, 1, '节点X')
        self.assertEqual(result, (300, True))

    def test_existing_environment(self):
        """TC-BE-MOD-006: 复用已存在环境"""
        mock_conn = self._mock_conn(fetch_result={'id': 90, 'env_name': '节点A'})
        result = BaselineEntryModel._ensure_environment(mock_conn, 1, '节点A')
        self.assertEqual(result, (90, False))


class TestUpsertPerfData(unittest.TestCase):
    """TC-BE-MOD-007~008: _upsert_perf_data"""

    def _mock_conn(self, fetch_result=None):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = fetch_result
        mock_conn.execute.return_value = mock_cursor
        return mock_conn

    def test_insert_new_entry(self):
        """TC-BE-MOD-007: 新建条目（INSERT）"""
        mock_conn = self._mock_conn(fetch_result=None)
        entry = {
            'test_case': '4k随机读',
            'iops': 12500.0,
            'bw_mbs': 48.8,
            'lat_ms': 79.8,
            'lat_99_ms': 152.3,
        }
        result = BaselineEntryModel._upsert_perf_data(mock_conn, 55, entry)
        self.assertEqual(result, 'created')
        mock_conn.execute.assert_called()

    def test_update_existing_entry(self):
        """TC-BE-MOD-008: 更新条目（UPDATE 仅非空字段）"""
        mock_conn = self._mock_conn(fetch_result={'id': 101, 'test_case': '4k随机读'})
        entry = {
            'test_case': '4k随机读',
            'iops': 13000.0,
            'lat_ms': None,
        }
        result = BaselineEntryModel._upsert_perf_data(mock_conn, 55, entry)
        self.assertEqual(result, 'updated')
        execute_call = mock_conn.execute.call_args
        sql_str = str(execute_call)
        self.assertIn('UPDATE', sql_str)
        self.assertNotIn('lat_ms', sql_str.split('WHERE')[0])


class TestCheckExisting(unittest.TestCase):
    """TC-BE-MOD-009~010: check_existing"""

    @patch('models.baseline_entry.get_db_connection')
    def test_existing_items_found(self, mock_get_conn):
        """TC-BE-MOD-009: 归属信息存在时返回已匹配条目"""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()

        cat_row = {'id': 1}
        ver_row = {'id': 2}
        env_row = {'id': 3}
        perf_rows = [
            {'id': 101, 'test_case': '4k随机读'},
            {'id': 102, 'test_case': '4k随机写'},
        ]
        mock_cursor.fetchone.side_effect = [cat_row, ver_row, env_row]
        mock_cursor.fetchall.return_value = perf_rows
        mock_conn.execute.return_value = mock_cursor
        mock_get_conn.return_value = mock_conn

        result = BaselineEntryModel.check_existing(
            '产品线A', 'V2.0', '节点A', ['4k随机读', '4k随机写', '1M顺序读']
        )
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]['test_case'], '4k随机读')
        self.assertEqual(result[0]['id'], 101)

    @patch('models.baseline_entry.get_db_connection')
    def test_category_not_exist_returns_empty(self, mock_get_conn):
        """TC-BE-MOD-010: 归属信息不存在时返回空列表"""
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = None
        mock_conn.execute.return_value = mock_cursor
        mock_get_conn.return_value = mock_conn

        result = BaselineEntryModel.check_existing(
            '不存在分类', 'V1.0', '节点X', ['test1']
        )
        self.assertEqual(result, [])


class TestEnterFromTask(unittest.TestCase):
    """TC-BE-MOD-011~013: enter_from_task"""

    def _make_mock_conn(self):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = None
        mock_cursor.fetchall.return_value = []
        mock_cursor.lastrowid = 1
        mock_conn.execute.return_value = mock_cursor
        mock_conn.commit = MagicMock()
        mock_conn.rollback = MagicMock()
        mock_conn.close = MagicMock()
        return mock_conn

    @patch('models.baseline_entry.get_db_connection')
    @patch.object(BaselineEntryModel, 'ensure_source_column')
    @patch.object(BaselineEntryModel, 'ensure_audit_table')
    @patch.object(BaselineEntryModel, '_ensure_category')
    @patch.object(BaselineEntryModel, '_ensure_version')
    @patch.object(BaselineEntryModel, '_ensure_environment')
    @patch.object(BaselineEntryModel, '_upsert_perf_data')
    def test_full_new_entry_flow(self, mock_upsert, mock_env, mock_ver,
                                  mock_cat, mock_audit, mock_source,
                                  mock_get_conn):
        """TC-BE-MOD-011: 完整新建流程"""
        mock_cat.return_value = (1, True)
        mock_ver.return_value = (2, True)
        mock_env.return_value = (3, True)
        mock_upsert.return_value = 'created'
        mock_conn = self._make_mock_conn()
        mock_get_conn.return_value = mock_conn

        entries = [{'test_case': 'test1', 'iops': 1000}]
        result = BaselineEntryModel.enter_from_task(
            517, '新分类', 'V1.0', '节点A', entries, 'admin'
        )

        self.assertEqual(result['new_categories'], 1)
        self.assertEqual(result['new_versions'], 1)
        self.assertEqual(result['new_envs'], 1)
        self.assertEqual(result['new_entries'], 1)
        self.assertEqual(result['updated_entries'], 0)
        self.assertEqual(result['env_id'], 3)
        mock_conn.commit.assert_called_once()
        mock_conn.rollback.assert_not_called()

    @patch('models.baseline_entry.get_db_connection')
    @patch.object(BaselineEntryModel, 'ensure_source_column')
    @patch.object(BaselineEntryModel, 'ensure_audit_table')
    @patch.object(BaselineEntryModel, '_ensure_category')
    @patch.object(BaselineEntryModel, '_ensure_version')
    @patch.object(BaselineEntryModel, '_ensure_environment')
    @patch.object(BaselineEntryModel, '_upsert_perf_data')
    def test_mixed_operations(self, mock_upsert, mock_env, mock_ver,
                               mock_cat, mock_audit, mock_source,
                               mock_get_conn):
        """TC-BE-MOD-012: 混合操作（部分新建+部分更新）"""
        mock_cat.return_value = (1, False)
        mock_ver.return_value = (2, False)
        mock_env.return_value = (3, False)
        mock_upsert.side_effect = ['created', 'updated', 'created']
        mock_conn = self._make_mock_conn()
        mock_get_conn.return_value = mock_conn

        entries = [
            {'test_case': 'test1', 'iops': 1000},
            {'test_case': 'test2', 'iops': 2000},
            {'test_case': 'test3', 'iops': 3000},
        ]
        result = BaselineEntryModel.enter_from_task(
            517, '已有分类', 'V1.0', '节点A', entries, 'admin'
        )

        self.assertEqual(result['new_categories'], 0)
        self.assertEqual(result['new_versions'], 0)
        self.assertEqual(result['new_envs'], 0)
        self.assertEqual(result['new_entries'], 2)
        self.assertEqual(result['updated_entries'], 1)

    @patch('models.baseline_entry.get_db_connection')
    @patch.object(BaselineEntryModel, 'ensure_source_column')
    @patch.object(BaselineEntryModel, 'ensure_audit_table')
    @patch.object(BaselineEntryModel, '_ensure_category')
    @patch.object(BaselineEntryModel, '_ensure_version')
    @patch.object(BaselineEntryModel, '_ensure_environment')
    @patch.object(BaselineEntryModel, '_upsert_perf_data')
    def test_rollback_on_exception(self, mock_upsert, mock_env, mock_ver,
                                    mock_cat, mock_audit, mock_source,
                                    mock_get_conn):
        """TC-BE-MOD-013: 事务回滚（中途异常→全量回滚）"""
        mock_cat.return_value = (1, True)
        mock_ver.return_value = (2, True)
        mock_env.return_value = (3, True)
        mock_upsert.side_effect = Exception('DB write error')
        mock_conn = self._make_mock_conn()
        mock_get_conn.return_value = mock_conn

        entries = [{'test_case': 'test1', 'iops': 1000}]

        with self.assertRaises(Exception) as ctx:
            BaselineEntryModel.enter_from_task(
                517, '分类', 'V1.0', '节点A', entries, 'admin'
            )
        self.assertIn('DB write error', str(ctx.exception))
        mock_conn.rollback.assert_called_once()
        mock_conn.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
