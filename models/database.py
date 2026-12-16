# -*- coding: utf-8 -*-
"""
数据库连接层 — MySQL 唯一后端
自动转换 ? → %s，统一 dict-like Row 访问

连接池：基于 DBUtils.PooledDB，mincached=2, maxcached=5, maxconnections=10, maxusage=0。
get_db_connection() 返回 MySQLConnectionWrapper，close() 归还连接到池中而非真正关闭。
大表导出场景使用 stream_query()（SSDictCursor 服务端游标），避免 fetchall 全量加载。
"""
import os
import threading
import pymysql
import pymysql.cursors

try:
    from dbutils.pooled_db import PooledDB
    _DBUTILS_AVAILABLE = True
except ImportError:
    PooledDB = None
    _DBUTILS_AVAILABLE = False


# ---------------------------------------------------------------------------
# 模块级连接池（懒初始化，线程安全）
# ---------------------------------------------------------------------------
_mysql_pool = None
_pool_lock = threading.Lock()


def _get_mysql_pool():
    """懒初始化 MySQL 连接池（线程安全，双重检查锁）。

    连接池参数：
      mincached=2    — 最小空闲连接数
      maxcached=10   — 最大空闲连接数
      maxconnections=20 — 最大连接数（含正在使用的）
      blocking=True  — 连接耗尽时等待而非报错
      maxusage=100   — 单个连接最大使用次数，防止内存泄漏
      ping=1         — 从池中取出连接时 ping 一次检查存活
      setsession     — 每个新连接创建时执行 SET FOREIGN_KEY_CHECKS = 0
    """
    global _mysql_pool
    if _mysql_pool is not None:
        return _mysql_pool

    with _pool_lock:
        if _mysql_pool is not None:
            return _mysql_pool

        if not _DBUTILS_AVAILABLE:
            raise RuntimeError(
                "DBUtils is required for MySQL connection pooling. "
                "Install it with: pip install DBUtils>=3.0.0"
            )

        _mysql_pool = PooledDB(
            creator=pymysql,
            mincached=2,
            maxcached=5,
            maxshared=0,          # 不使用共享连接，全部使用 dedicated
            maxconnections=10,
            blocking=True,
            # 禁用 maxusage 重建（原值 20）：DBUtils 在连接累计使用 maxusage 次后，
            # 会在下次 cursor()/commit() 时强制关闭重建，重建时 rollback 旧连接上
            # 未提交的事务，导致批量写入（如流水线克隆的 pipeline_edges）的
            # 前一部分 INSERT 被静默回滚、后一部分在新建连接上提交，且无任何报错。
            # 连接总数已由 maxconnections 限制，进程重启也会重建池，无泄漏风险。
            maxusage=0,
            ping=1,               # 从池中取出时 ping 一次
            setsession=['SET FOREIGN_KEY_CHECKS = 0'],
            host=os.environ.get('MYSQL_HOST', '127.0.0.1'),
            port=int(os.environ.get('MYSQL_PORT', 3306)),
            user=os.environ.get('MYSQL_USER', 'root'),
            password=os.environ.get('MYSQL_PASSWORD', '123456'),
            database=os.environ.get('MYSQL_DATABASE', 'fio_perf'),
            charset='utf8mb4',
            autocommit=False,
            connect_timeout=10,
            read_timeout=60,
            write_timeout=60,
        )
        return _mysql_pool


def close_mysql_pool():
    """关闭连接池（仅在应用退出或测试清理时调用）。

    关闭后再次调用 get_db_connection() 会重新创建池。
    """
    global _mysql_pool
    with _pool_lock:
        if _mysql_pool is not None:
            _mysql_pool.close()
            _mysql_pool = None


class MySQLCursorWrapper:
    """包装 pymysql 游标，提供和 sqlite3.Cursor 一致的接口"""

    def __init__(self, conn, parent_wrapper=None):
        self._conn = conn
        self._parent = parent_wrapper
        self._cursor = conn.cursor(pymysql.cursors.DictCursor)

    def _convert_sql(self, sql):
        """SQLite SQL → MySQL SQL 自动转换（防御性保留）"""
        if sql.strip().upper().startswith('PRAGMA'):
            return None
        sql = sql.replace('?', '%s')
        if 'INSERT OR IGNORE INTO' in sql.upper():
            sql = sql.replace('INSERT OR IGNORE INTO', 'INSERT IGNORE INTO')
        if 'INSERT OR REPLACE INTO' in sql.upper():
            sql = self._parent._convert_insert_or_replace(sql) if self._parent else sql.replace('INSERT OR REPLACE INTO', 'INSERT INTO')
        return sql

    def execute(self, sql, params=None):
        converted = self._convert_sql(sql)
        if converted is None:
            return 0
        if params:
            return self._cursor.execute(converted, params)
        else:
            return self._cursor.execute(converted)

    def executemany(self, sql, params_list):
        converted = self._convert_sql(sql)
        if converted is None:
            return 0
        return self._cursor.executemany(converted, params_list)

    def fetchone(self):
        row = self._cursor.fetchone()
        return self._convert_datetime_values(row) if row else None

    def fetchall(self):
        rows = self._cursor.fetchall()
        return [self._convert_datetime_values(r) for r in rows]

    @property
    def lastrowid(self):
        return self._cursor.lastrowid

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def description(self):
        return self._cursor.description

    @staticmethod
    def _convert_datetime_values(row):
        """处理 pymysql DictCursor 返回的行,模拟 sqlite3.Row 行为:
        1) 列名归一化:LEFT JOIN 同名列冲突时,pymysql DictCursor 会把后出现的
           列用 'table.field' 作为独立 key 保留,而 sqlite3.Row 则是同名后
           覆盖前。这里把 'table.field' 的值无条件复制到 'field',让上层代码
           统一通过 'field' 访问,避免 SQLite/MySQL 双后端语义分裂。
        2) datetime → 字符串,与 SQLite 行为一致。
        """
        if row is None:
            return None
        from datetime import datetime as dt, date

        for key in list(row.keys()):
            if '.' in key:
                base = key.split('.', 1)[1]
                row[base] = row[key]

        converted = {}
        for key, val in row.items():
            if isinstance(val, dt):
                converted[key] = val.strftime('%Y-%m-%d %H:%M:%S')
            elif isinstance(val, date):
                converted[key] = val.strftime('%Y-%m-%d')
            else:
                converted[key] = val
        return converted


class MySQLConnectionWrapper:
    """包装 pymysql 连接（或 PooledDB 连接），提供和 sqlite3.Connection 一致的接口。

    连接池模式下，conn 是 PooledDB.connection() 返回的 PooledDedicatedDBConnection。
    该对象通过 __getattr__ 代理底层 SteadyDBConnection 的所有方法（cursor/commit/rollback），
    其 close() 方法会将连接归还到池中而非真正关闭。

    非连接池模式（回退）下，conn 是原始 pymysql 连接，close() 真正关闭。
    """

    def __init__(self, conn):
        self._conn = conn
        self._last_cursor = None
        self._closed = False
        self._steady_id = self._steady_identity()

    def _steady_identity(self):
        """返回底层物理连接（SteadyDBConnection）的稳定身份标识。

        DBUtils 会在连接达到 maxusage 或 ping 失败时重建物理连接，
        重建会 rollback 旧连接上未提交的事务。借用期间记录该身份，
        供 _assert_conn_stable() 检测是否发生了静默重建。
        非 DBUtils 环境（原始 pymysql 连接）返回 None，跳过校验。
        """
        try:
            return id(self._conn._con)
        except Exception:
            return None

    def _assert_conn_stable(self):
        """校验物理连接在借用期间未被 DBUtils 重建。

        若已重建，旧连接上的未提交事务已被回滚，继续执行会让
        调用方误以为写入成功——必须显式抛错，禁止静默丢数据。
        """
        if self._steady_id is None:
            return
        now = self._steady_identity()
        if now is not None and now != self._steady_id:
            raise RuntimeError(
                'MySQL 物理连接在借用期间被 DBUtils 重建，旧连接上未提交的事务已丢失。'
                '请检查连接池配置（maxusage/ping/setsession）'
            )

    def cursor(self):
        return MySQLCursorWrapper(self._conn, parent_wrapper=self)

    def _convert_sql(self, sql):
        """SQLite SQL → MySQL SQL 自动转换"""
        if sql.strip().upper().startswith('PRAGMA'):
            return None
        sql = sql.replace('?', '%s')
        if 'INSERT OR IGNORE INTO' in sql.upper():
            sql = sql.replace('INSERT OR IGNORE INTO', 'INSERT IGNORE INTO')
        if 'INSERT OR REPLACE INTO' in sql.upper():
            sql = self._convert_insert_or_replace(sql)
        return sql

    def _convert_insert_or_replace(self, sql):
        """
        INSERT OR REPLACE INTO table (c1, c2, ...) VALUES (%s, %s, ...)
        → INSERT INTO table (c1, c2, ...) VALUES (%s, %s, ...)
          ON DUPLICATE KEY UPDATE c1=VALUES(c1), c2=VALUES(c2), ...
        """
        import re
        sql = sql.replace('INSERT OR REPLACE INTO', 'INSERT INTO')
        m = re.search(r'INTO\s+\w+\s*\(([^)]+)\)', sql, re.IGNORECASE)
        if m:
            cols = [c.strip() for c in m.group(1).split(',')]
            skip_cols = {'task_id', 'sub_task_id', 'task_node_id', 'node_id', 'second'}
            update_cols = [c for c in cols if c not in skip_cols]
            if update_cols:
                update_clause = ', '.join([f'{c}=VALUES({c})' for c in update_cols])
                sql = sql.rstrip().rstrip(';') + f'\nON DUPLICATE KEY UPDATE {update_clause}'
        return sql

    def execute(self, sql, params=None):
        converted = self._convert_sql(sql)
        if converted is None:
            self._last_cursor = None
            return self
        self._assert_conn_stable()
        cursor = self._conn.cursor(pymysql.cursors.DictCursor)
        if params:
            cursor.execute(converted, params)
        else:
            cursor.execute(converted)
        self._last_cursor = cursor
        return self

    def executemany(self, sql, params_list):
        converted = self._convert_sql(sql)
        if converted is None:
            return self
        self._assert_conn_stable()
        cursor = self._conn.cursor(pymysql.cursors.DictCursor)
        cursor.executemany(converted, params_list)
        self._last_cursor = cursor
        return self

    def fetchone(self):
        if self._last_cursor:
            row = self._last_cursor.fetchone()
            return MySQLCursorWrapper._convert_datetime_values(row) if row else None
        return None

    def fetchall(self):
        if self._last_cursor:
            rows = self._last_cursor.fetchall()
            return [MySQLCursorWrapper._convert_datetime_values(r) for r in rows]
        return []

    def stream_query(self, sql, params=None, batch_size=5000):
        """流式查询生成器（SSDictCursor 服务端游标），逐批 yield dict 行。

        用于大表导出（iostat_samples/latency_samples），避免 fetchall 将
        全部结果集一次性加载到 Python 内存导致 OOM。

        约束（SSDictCursor）：
        - 结果集留在 MySQL 服务端，客户端按 batch_size 逐批 fetchmany
        - 生成器耗尽或 GC 前，同一连接不能执行其他查询（否则 Commands out of sync）
        - 调用方必须用完后耗尽生成器或 close() 连接，确保 cursor 释放

        Args:
            sql: SQL 语句（含 ? 占位符，自动转 %s）
            params: 参数
            batch_size: 每批拉取行数（默认 5000）
        Yields:
            dict 行（datetime 已转字符串，LEFT JOIN 列名已归一化）
        """
        converted = self._convert_sql(sql)
        if converted is None:
            return
        self._assert_conn_stable()
        ss_cursor = self._conn.cursor(pymysql.cursors.SSDictCursor)
        try:
            if params:
                ss_cursor.execute(converted, params)
            else:
                ss_cursor.execute(converted)
            while True:
                batch = ss_cursor.fetchmany(batch_size)
                if not batch:
                    break
                for row in batch:
                    yield MySQLCursorWrapper._convert_datetime_values(row)
        finally:
            try:
                ss_cursor.close()
            except Exception:
                pass

    @property
    def lastrowid(self):
        if self._last_cursor:
            return self._last_cursor.lastrowid
        return None

    @property
    def rowcount(self):
        if self._last_cursor:
            return self._last_cursor.rowcount
        return 0

    @property
    def description(self):
        if self._last_cursor:
            return self._last_cursor.description
        return None

    def commit(self):
        self._assert_conn_stable()
        self._conn.commit()

    def rollback(self):
        self._assert_conn_stable()
        self._conn.rollback()

    def close(self):
        """归还连接到连接池（连接池模式）或关闭物理连接（回退模式）。

        连接池模式下，PooledDedicatedDBConnection.close() 会将连接归还到池中。
        多次调用 close() 是安全的（幂等），不会重复归还。
        """
        if self._closed:
            return
        self._closed = True
        try:
            self._conn.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


def get_db_connection():
    """获取 MySQL 数据库连接（从连接池获取）。

    返回 MySQLConnectionWrapper 对象，调用方代码无需任何改动。
    连接使用完毕后调用 conn.close() 会将连接归还到池中。

    连接池参数见 _get_mysql_pool()。
    SET FOREIGN_KEY_CHECKS = 0 由 setsession 参数在每个新连接创建时自动执行。

    【stale 快照防护】连接池 autocommit=False，连接归还池时事务不自动结束。
    如果上一个使用者（如只读 API）只做了 SELECT 没有 commit/rollback，
    下一个使用者会继承 REPEATABLE READ 旧事务快照，看到过期数据。
    借出时 rollback() 清除残留事务，确保每次 SELECT 都拿到当前快照。
    用 rollback 而非 commit：若有未提交的写操作应丢弃而非误提交。
    """
    pool = _get_mysql_pool()
    conn = pool.connection()
    try:
        conn.rollback()
    except Exception:
        pass
    return MySQLConnectionWrapper(conn)
