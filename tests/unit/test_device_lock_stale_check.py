# -*- coding: utf-8 -*-
"""
设备锁 DB TTL 模式单元测试

验证 DeviceLockManager 基于 DB 的 TTL 锁行为：
- acquire: 原子获取、同 task 重入续租、过期锁抢占、stale check 覆盖
- renew: 续租成功/失败（锁已丢失）
- release: 正常释放/非持有者释放/锁不存在
- get_occupied / get_status / release_all
- _is_task_terminal: 终态/过渡态/运行态/DB 异常
"""
import unittest
from unittest.mock import patch, MagicMock, call
from services.monitoring.device_lock import DeviceLockManager


def _make_mock_conn(fetch_result=None, rowcount=1, lastrowid=None):
    """创建模拟的 DB 连接，返回 (mock_conn, mock_cursor)"""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = fetch_result
    mock_cursor.fetchall.return_value = fetch_result if isinstance(fetch_result, list) else []
    mock_cursor.rowcount = rowcount
    mock_cursor.lastrowid = lastrowid
    mock_conn.cursor.return_value = mock_cursor
    return mock_conn, mock_cursor


class TestIsTaskTerminal(unittest.TestCase):
    """_is_task_terminal 测试"""

    def setUp(self):
        # 重置单例，确保每次测试都是干净状态
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def _mock_terminal(self, status):
        mock_conn, _ = _make_mock_conn(fetch_result={'status': status})
        return mock_conn

    def test_terminal_states(self):
        """终态集合：锁应被视为 stale 可覆盖"""
        for status in ('completed', 'failed', 'cancelled', 'timeout',
                       'partial_failed', 'stopped', 'collect_failed', 'force_stopped'):
            with self.subTest(status=status):
                with patch('models.get_db_connection', return_value=self._mock_terminal(status)):
                    with patch.object(DeviceLockManager, 'ensure_table'):
                        dlm = DeviceLockManager()
                        self.assertTrue(dlm._is_task_terminal(517),
                                        f"status={status} should be terminal")

    def test_transition_states(self):
        """过渡态集合（用户已请求停止）：锁应被视为 stale"""
        for status in ('stopping', 'cancelling', 'pausing', 'force_stopping', 'paused'):
            with self.subTest(status=status):
                with patch('models.get_db_connection', return_value=self._mock_terminal(status)):
                    with patch.object(DeviceLockManager, 'ensure_table'):
                        dlm = DeviceLockManager()
                        self.assertTrue(dlm._is_task_terminal(517),
                                        f"status={status} should be treated as stale")

    def test_running_not_stale(self):
        """运行态不应被视为 stale"""
        with patch('models.get_db_connection', return_value=self._mock_terminal('running')):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                self.assertFalse(dlm._is_task_terminal(517))

    def test_pending_not_stale(self):
        """pending 不应被视为 stale"""
        with patch('models.get_db_connection', return_value=self._mock_terminal('pending')):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                self.assertFalse(dlm._is_task_terminal(517))

    def test_deleted_task_is_stale(self):
        """task 记录已被删除 → 视为 stale"""
        mock_conn, _ = _make_mock_conn(fetch_result=None)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                self.assertTrue(dlm._is_task_terminal(999))

    def test_db_error_not_stale(self):
        """DB 异常 → 保守返回 False"""
        with patch('models.get_db_connection', side_effect=Exception("DB down")):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                self.assertFalse(dlm._is_task_terminal(517))

    def test_none_task_id(self):
        """task_id=None → 返回 False"""
        with patch.object(DeviceLockManager, 'ensure_table'):
            dlm = DeviceLockManager()
            self.assertFalse(dlm._is_task_terminal(None))


class TestAcquire(unittest.TestCase):
    """acquire 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_acquire_new_lock(self):
        """新锁获取成功"""
        # 第一次调用 acquire 的 _try_acquire_once 内部 SQL
        # 第二次调用是验证 SELECT
        mock_conn, mock_cursor = _make_mock_conn(
            fetch_result={'owner_task_id': 100}, rowcount=1)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                success, msg = dlm.acquire(1, '/dev/sdb', 100, ttl_sec=90, timeout=5)
        self.assertTrue(success)
        self.assertIn('100', msg)

    def test_acquire_same_task_reentry(self):
        """同 task_id 重入 → 续租成功（ON DUPLICATE KEY UPDATE 中 owner 匹配）"""
        mock_conn, mock_cursor = _make_mock_conn(
            fetch_result={'owner_task_id': 100}, rowcount=1)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                success, msg = dlm.acquire(1, '/dev/sdb', 100, ttl_sec=90, timeout=5)
        self.assertTrue(success)

    def test_acquire_locked_by_other(self):
        """被其他 task 占用且未过期 → 获取失败（超时）"""
        call_count = [0]

        def mock_get_conn():
            call_count[0] += 1
            mock_conn, mock_cursor = _make_mock_conn(rowcount=0)
            # _try_acquire_once 的验证 SELECT 返回其他 task
            mock_cursor.fetchone.return_value = {'owner_task_id': 200}
            # _get_owner 返回其他 task
            return mock_conn

        with patch('models.get_db_connection', side_effect=mock_get_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                # 用很短的 timeout 和 retry_interval 加速测试
                success, msg = dlm.acquire(1, '/dev/sdb', 100, ttl_sec=90,
                                           timeout=2, retry_interval=1)
        self.assertFalse(success)
        self.assertIn('200', msg)

    def test_acquire_stale_lock_override(self):
        """stale lock（持有者已终态）→ 强制覆盖"""
        call_count = [0]

        def mock_get_conn():
            call_count[0] += 1
            mock_conn = MagicMock()
            mock_cursor = MagicMock()
            mock_conn.cursor.return_value = mock_cursor
            mock_conn.commit.return_value = None

            # 根据调用顺序设置不同返回值
            if call_count[0] <= 1:
                # _try_acquire_once: INSERT 失败（其他 task 持有）
                mock_cursor.fetchone.return_value = {'owner_task_id': 517}
                mock_cursor.rowcount = 0
            elif call_count[0] <= 2:
                # _get_owner: 返回 stale task
                mock_cursor.fetchone.return_value = {'owner_task_id': 517}
            elif call_count[0] <= 3:
                # _is_task_terminal: 返回终态（通过 mock DB）
                mock_cursor.fetchone.return_value = {'status': 'failed'}
            elif call_count[0] <= 4:
                # _force_override: DELETE 成功 + INSERT
                mock_cursor.rowcount = 1
                mock_cursor.fetchone.return_value = None
            else:
                mock_cursor.fetchone.return_value = None
                mock_cursor.rowcount = 0

            return mock_conn

        with patch('models.get_db_connection', side_effect=mock_get_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                # _is_task_terminal 也用 get_db_connection
                # 需要让 stale check 走通
                with patch.object(dlm, '_is_task_terminal', return_value=True):
                    with patch.object(dlm, '_get_owner', return_value=517):
                        with patch.object(dlm, '_force_override', return_value=True):
                            success, msg = dlm.acquire(1, '/dev/sdb', 518,
                                                       ttl_sec=90, timeout=5)
        self.assertTrue(success)
        self.assertIn('stale lock', msg)

    def test_acquire_expired_lock(self):
        """过期锁（ON DUPLICATE KEY UPDATE 中 expires_at < NOW()）→ 自动抢占"""
        # INSERT ... ON DUPLICATE KEY UPDATE 中 CASE 判断过期 → 覆盖
        # 验证 SELECT 返回当前 task_id
        mock_conn, mock_cursor = _make_mock_conn(
            fetch_result={'owner_task_id': 100}, rowcount=1)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                success, msg = dlm.acquire(1, '/dev/sdb', 100, ttl_sec=90, timeout=5)
        self.assertTrue(success)


class TestRenew(unittest.TestCase):
    """renew 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_renew_success(self):
        """续租成功（rowcount > 0）"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=1)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm.renew(1, '/dev/sdb', 100, ttl_sec=90)
        self.assertTrue(result)

    def test_renew_failure_lock_lost(self):
        """续租失败（锁已丢失/被抢占，rowcount == 0）"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=0)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm.renew(1, '/dev/sdb', 100, ttl_sec=90)
        self.assertFalse(result)

    def test_renew_db_error(self):
        """DB 异常 → 返回 False"""
        with patch('models.get_db_connection', side_effect=Exception("DB down")):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm.renew(1, '/dev/sdb', 100, ttl_sec=90)
        self.assertFalse(result)


class TestRelease(unittest.TestCase):
    """release 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_release_success(self):
        """正常释放（owner 匹配，rowcount > 0）"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=1)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                msg = dlm.release(1, '/dev/sdb', 100)
        self.assertIn('已解锁', msg)

    def test_release_wrong_owner(self):
        """非持有者尝试释放"""
        # 第一次 DELETE rowcount=0（owner 不匹配）
        # 第二次 SELECT 返回实际持有者
        mock_conn, mock_cursor = _make_mock_conn(rowcount=0)
        mock_cursor.fetchone.return_value = {'owner_task_id': 200}
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                msg = dlm.release(1, '/dev/sdb', 100)
        self.assertIn('200', msg)
        self.assertIn('无法由 task 100 释放', msg)

    def test_release_no_lock(self):
        """锁不存在"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=0)
        mock_cursor.fetchone.return_value = None
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                msg = dlm.release(1, '/dev/sdb', 100)
        self.assertIn('未被锁定', msg)

    def test_release_force_no_task_id(self):
        """task_id=None → 无条件删除"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=1)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                msg = dlm.release(1, '/dev/sdb', task_id=None)
        self.assertIn('已解锁', msg)


class TestGetOccupied(unittest.TestCase):
    """get_occupied 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_get_occupied_with_locks(self):
        """查询到未过期的锁"""
        mock_conn, mock_cursor = _make_mock_conn()
        mock_cursor.fetchall.return_value = [
            {'node_id': 1, 'device': '/dev/sdb', 'owner_task_id': 100,
             'expires_at': '2026-09-03 12:00:00'},
        ]
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm.get_occupied()
        self.assertIn(('1', '/dev/sdb'), result)
        self.assertEqual(result[('1', '/dev/sdb')]['task_id'], 100)

    def test_get_occupied_empty(self):
        """没有锁"""
        mock_conn, mock_cursor = _make_mock_conn()
        mock_cursor.fetchall.return_value = []
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm.get_occupied()
        self.assertEqual(result, {})


class TestGetStatus(unittest.TestCase):
    """get_status 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_get_status_locked(self):
        """设备被锁定"""
        mock_conn, mock_cursor = _make_mock_conn(
            fetch_result={'owner_task_id': 100, 'expires_at': '2026-09-03 12:00:00'})
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm.get_status(1, '/dev/sdb')
        self.assertIsNotNone(result)
        self.assertEqual(result['task_id'], 100)

    def test_get_status_unlocked(self):
        """设备未被锁定"""
        mock_conn, mock_cursor = _make_mock_conn(fetch_result=None)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm.get_status(1, '/dev/sdb')
        self.assertIsNone(result)


class TestReleaseAll(unittest.TestCase):
    """release_all 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_release_all(self):
        """释放所有锁"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=3)
        mock_cursor.fetchone.return_value = {'cnt': 3}
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                count = dlm.release_all()
        self.assertEqual(count, 3)


class TestEnsureTable(unittest.TestCase):
    """ensure_table 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_ensure_table_called_on_init(self):
        """初始化时自动调用 ensure_table"""
        with patch.object(DeviceLockManager, 'ensure_table') as mock_ensure:
            dlm = DeviceLockManager()
            mock_ensure.assert_called_once()

    def test_ensure_table_creates_table(self):
        """ensure_table 执行 CREATE TABLE IF NOT EXISTS"""
        mock_conn, mock_cursor = _make_mock_conn()
        with patch('models.get_db_connection', return_value=mock_conn):
            DeviceLockManager.ensure_table()
        # 验证执行了 CREATE TABLE
        mock_cursor.execute.assert_called_once()
        sql = mock_cursor.execute.call_args[0][0]
        self.assertIn('CREATE TABLE IF NOT EXISTS device_locks', sql)
        mock_conn.commit.assert_called_once()


class TestSingleton(unittest.TestCase):
    """单例模式测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_singleton_identity(self):
        """多次获取返回同一实例"""
        with patch.object(DeviceLockManager, 'ensure_table'):
            dlm1 = DeviceLockManager()
            dlm2 = DeviceLockManager()
        self.assertIs(dlm1, dlm2)


class TestForceOverride(unittest.TestCase):
    """_force_override 测试"""

    def setUp(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def tearDown(self):
        DeviceLockManager._instance = None
        DeviceLockManager._initialized = False

    def test_override_success(self):
        """成功覆盖 stale lock"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=1)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm._force_override(1, '/dev/sdb', 518, 90, 517)
        self.assertTrue(result)
        # 验证执行了 DELETE 和 INSERT
        self.assertEqual(mock_cursor.execute.call_count, 2)

    def test_override_double_check_failed(self):
        """double-check 失败（锁状态已变）→ 不覆盖"""
        mock_conn, mock_cursor = _make_mock_conn(rowcount=0)
        with patch('models.get_db_connection', return_value=mock_conn):
            with patch.object(DeviceLockManager, 'ensure_table'):
                dlm = DeviceLockManager()
                result = dlm._force_override(1, '/dev/sdb', 518, 90, 517)
        self.assertFalse(result)
        # DELETE rowcount=0 → rollback，不执行 INSERT
        mock_conn.rollback.assert_called()


if __name__ == '__main__':
    unittest.main()