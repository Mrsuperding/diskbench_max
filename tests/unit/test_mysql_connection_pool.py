# -*- coding: utf-8 -*-
"""
MySQL 连接池单元测试 (DBUtils.PooledDB)

测试覆盖：
1. 连接池懒初始化（线程安全双重检查锁）
2. get_db_connection 返回 MySQLConnectionWrapper
3. close() 归还连接到池（幂等，多次调用安全）
4. 连接复用（close 后再 get 拿到可用的连接）
5. SQL 转换功能不受影响（? → %s, INSERT OR REPLACE → ON DUPLICATE KEY）
6. datetime 转换功能不受影响
7. 上下文管理器 (__enter__/__exit__)
8. 多线程并发获取连接
9. close_mysql_pool 重置功能
10. _closed 标志防止重复归还
"""
import os
import threading
import unittest
from unittest.mock import MagicMock, patch, PropertyMock

# 在导入 database 模块前设置环境变量，确保测试环境隔离
os.environ.setdefault('MYSQL_HOST', '127.0.0.1')
os.environ.setdefault('MYSQL_PORT', '3306')
os.environ.setdefault('MYSQL_USER', 'root')
os.environ.setdefault('MYSQL_PASSWORD', '123456')
os.environ.setdefault('MYSQL_DATABASE', 'fio_perf')


class TestConnectionPoolInitialization(unittest.TestCase):
    """测试连接池懒初始化"""

    def setUp(self):
        """每个测试前重置连接池"""
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_pool_lazy_init(self, mock_pooled_db_cls):
        """连接池在首次调用 get_db_connection 时才创建"""
        from models.database import _get_mysql_pool, _mysql_pool

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance

        # 首次调用应创建池
        pool = _get_mysql_pool()
        self.assertIs(pool, mock_pool_instance)
        mock_pooled_db_cls.assert_called_once()

        # 验证连接池参数
        call_kwargs = mock_pooled_db_cls.call_args
        self.assertEqual(call_kwargs.kwargs['mincached'], 2)
        self.assertEqual(call_kwargs.kwargs['maxcached'], 10)
        self.assertEqual(call_kwargs.kwargs['maxconnections'], 20)
        self.assertTrue(call_kwargs.kwargs['blocking'])
        self.assertEqual(call_kwargs.kwargs['maxusage'], 100)
        self.assertEqual(call_kwargs.kwargs['ping'], 1)
        self.assertIn('SET FOREIGN_KEY_CHECKS = 0', call_kwargs.kwargs['setsession'])

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_pool_singleton(self, mock_pooled_db_cls):
        """多次调用 _get_mysql_pool 只创建一个池"""
        from models.database import _get_mysql_pool

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance

        pool1 = _get_mysql_pool()
        pool2 = _get_mysql_pool()
        pool3 = _get_mysql_pool()

        self.assertIs(pool1, pool2)
        self.assertIs(pool2, pool3)
        mock_pooled_db_cls.assert_called_once()

    @patch('models.database._DBUTILS_AVAILABLE', False)
    def test_pool_dbutils_not_available(self):
        """DBUtils 不可用时抛出 RuntimeError"""
        from models.database import _get_mysql_pool

        with self.assertRaises(RuntimeError) as ctx:
            _get_mysql_pool()
        self.assertIn('DBUtils', str(ctx.exception))

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_close_mysql_pool(self, mock_pooled_db_cls):
        """close_mysql_pool 关闭池并允许重建"""
        from models.database import _get_mysql_pool, close_mysql_pool

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance

        # 创建池
        pool1 = _get_mysql_pool()
        self.assertIsNotNone(pool1)

        # 关闭池
        close_mysql_pool()
        mock_pool_instance.close.assert_called_once()

        # 重新创建
        mock_pool_instance2 = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance2
        pool2 = _get_mysql_pool()
        self.assertIsNotNone(pool2)
        self.assertIsNot(pool1, pool2)


class TestGetDbConnection(unittest.TestCase):
    """测试 get_db_connection 返回值"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_returns_mysql_connection_wrapper(self, mock_pooled_db_cls):
        """get_db_connection 返回 MySQLConnectionWrapper"""
        from models.database import get_db_connection, MySQLConnectionWrapper

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()

        self.assertIsInstance(conn, MySQLConnectionWrapper)
        mock_pool_instance.connection.assert_called_once()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_connection_pool_called(self, mock_pooled_db_cls):
        """get_db_connection 从池中获取连接"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()

        # 验证 pool.connection() 被调用
        mock_pool_instance.connection.assert_called_once()


class TestCloseBehavior(unittest.TestCase):
    """测试 close() 归还连接到池"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_close_returns_to_pool(self, mock_pooled_db_cls):
        """close() 调用底层 PooledDedicatedDBConnection.close()"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        conn.close()

        mock_conn.close.assert_called_once()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_close_idempotent(self, mock_pooled_db_cls):
        """多次调用 close() 是安全的（幂等）"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        conn.close()
        conn.close()
        conn.close()

        # 底层 close 只被调用一次
        mock_conn.close.assert_called_once()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_close_does_not_raise_on_error(self, mock_pooled_db_cls):
        """close() 底层异常不会传播"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_conn.close.side_effect = Exception("connection already closed")
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        # 不应抛出异常
        conn.close()


class TestContextManager(unittest.TestCase):
    """测试上下文管理器"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_context_manager_closes_on_exit(self, mock_pooled_db_cls):
        """with 语句退出时自动 close"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        with get_db_connection() as conn:
            pass  # 退出 with 块

        mock_conn.close.assert_called_once()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_context_manager_closes_on_exception(self, mock_pooled_db_cls):
        """with 语句中抛异常时也会 close"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        with self.assertRaises(ValueError):
            with get_db_connection() as conn:
                raise ValueError("test error")

        mock_conn.close.assert_called_once()


class TestSQLConversionPreserved(unittest.TestCase):
    """测试 SQL 转换功能不受连接池影响"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_question_mark_conversion(self, mock_pooled_db_cls):
        """? → %s 转换仍然工作"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        conn.execute('SELECT * FROM tasks WHERE id = ?', (1,))

        # 验证 cursor.execute 被调用时用的是 %s 而非 ?
        mock_cursor.execute.assert_called_once_with('SELECT * FROM tasks WHERE id = %s', (1,))

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_insert_or_ignore_conversion(self, mock_pooled_db_cls):
        """INSERT OR IGNORE → INSERT IGNORE 转换仍然工作"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        conn.execute('INSERT OR IGNORE INTO nodes (id, name) VALUES (?, ?)', (1, 'test'))

        call_args = mock_cursor.execute.call_args
        converted_sql = call_args[0][0]
        self.assertIn('INSERT IGNORE INTO', converted_sql)
        self.assertNotIn('INSERT OR IGNORE', converted_sql)

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_insert_or_replace_conversion(self, mock_pooled_db_cls):
        """INSERT OR REPLACE → ON DUPLICATE KEY UPDATE 转换仍然工作"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        conn.execute(
            'INSERT OR REPLACE INTO latency_samples (sub_task_id, second, iops) VALUES (?, ?, ?)',
            (1, 0, 100)
        )

        call_args = mock_cursor.execute.call_args
        converted_sql = call_args[0][0]
        self.assertIn('INSERT INTO', converted_sql)
        self.assertIn('ON DUPLICATE KEY UPDATE', converted_sql)
        self.assertIn('iops=VALUES(iops)', converted_sql)
        # sub_task_id 和 second 在 skip_cols 中，不应出现在 UPDATE 子句
        self.assertNotIn('sub_task_id=VALUES(sub_task_id)', converted_sql)
        self.assertNotIn('second=VALUES(second)', converted_sql)

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_pragma_returns_none(self, mock_pooled_db_cls):
        """PRAGMA 语句被跳过"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        result = conn.execute('PRAGMA table_info(tasks)')

        # PRAGMA 不应调用 cursor.execute
        mock_cursor.execute.assert_not_called()
        self.assertIs(result, conn)


class TestDatetimeConversionPreserved(unittest.TestCase):
    """测试 datetime 转换功能不受连接池影响"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_datetime_to_string(self, mock_pooled_db_cls):
        """datetime 对象转换为字符串"""
        from datetime import datetime
        from models.database import MySQLCursorWrapper

        row = {'created_at': datetime(2025, 1, 15, 10, 30, 0), 'name': 'test'}
        result = MySQLCursorWrapper._convert_datetime_values(row)

        self.assertEqual(result['created_at'], '2025-01-15 10:30:00')
        self.assertEqual(result['name'], 'test')

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_left_join_column_normalize(self, mock_pooled_db_cls):
        """LEFT JOIN 同名列归一化"""
        from models.database import MySQLCursorWrapper

        row = {
            'id': 1,
            'nodes.id': 2,
            'name': 'test',
            'nodes.name': 'node1'
        }
        result = MySQLCursorWrapper._convert_datetime_values(row)

        # 'table.field' 的值应复制到 'field'
        self.assertEqual(result['id'], 2)  # nodes.id 覆盖 id
        self.assertEqual(result['name'], 'node1')  # nodes.name 覆盖 name


class TestCommitRollback(unittest.TestCase):
    """测试 commit/rollback 代理到底层连接"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_commit_proxies(self, mock_pooled_db_cls):
        """commit() 代理到底层连接"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        conn.commit()

        mock_conn.commit.assert_called_once()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_rollback_proxies(self, mock_pooled_db_cls):
        """rollback() 代理到底层连接"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance
        mock_conn = MagicMock()
        mock_pool_instance.connection.return_value = mock_conn

        conn = get_db_connection()
        conn.rollback()

        mock_conn.rollback.assert_called_once()


class TestMultiThreadedAccess(unittest.TestCase):
    """测试多线程并发访问连接池"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_concurrent_get_db_connection(self, mock_pooled_db_cls):
        """多线程同时调用 get_db_connection 不出错"""
        from models.database import get_db_connection, MySQLConnectionWrapper

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance

        # 每次调用 connection() 返回一个新的 mock
        mock_pool_instance.connection.side_effect = [MagicMock() for _ in range(20)]

        results = []
        errors = []
        lock = threading.Lock()

        def worker():
            try:
                conn = get_db_connection()
                with lock:
                    results.append(conn)
                conn.close()
            except Exception as e:
                with lock:
                    errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0, f"Errors: {errors}")
        self.assertEqual(len(results), 20)
        for r in results:
            self.assertIsInstance(r, MySQLConnectionWrapper)

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_pool_init_thread_safety(self, mock_pooled_db_cls):
        """多线程同时首次调用 _get_mysql_pool 只创建一个池"""
        from models.database import _get_mysql_pool

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance

        results = []
        threads = [threading.Thread(target=lambda: results.append(_get_mysql_pool())) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 所有线程拿到同一个池实例
        self.assertEqual(len(results), 10)
        for r in results:
            self.assertIs(r, mock_pool_instance)
        # PooledDB 只被构造一次
        mock_pooled_db_cls.assert_called_once()


class TestConnectionReuse(unittest.TestCase):
    """测试连接复用"""

    def setUp(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    def tearDown(self):
        from models.database import close_mysql_pool
        close_mysql_pool()

    @patch('models.database._DBUTILS_AVAILABLE', True)
    @patch('models.database.PooledDB')
    def test_close_then_get_new_connection(self, mock_pooled_db_cls):
        """close 后再 get_db_connection 能拿到新连接"""
        from models.database import get_db_connection

        mock_pool_instance = MagicMock()
        mock_pooled_db_cls.return_value = mock_pool_instance

        mock_conn1 = MagicMock()
        mock_conn2 = MagicMock()
        mock_pool_instance.connection.side_effect = [mock_conn1, mock_conn2]

        conn1 = get_db_connection()
        conn1.close()

        conn2 = get_db_connection()
        self.assertIsNotNone(conn2)

        # pool.connection() 被调用两次
        self.assertEqual(mock_pool_instance.connection.call_count, 2)


if __name__ == '__main__':
    unittest.main()
