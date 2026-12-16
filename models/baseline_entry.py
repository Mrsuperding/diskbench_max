# -*- coding: utf-8 -*-
"""
基线录入数据操作模型

封装基线库四级表（baseline_categories → baseline_versions → baseline_environments
→ baseline_perf_data）的录入/更新操作，以及 baseline_entry_logs 审计日志。
"""
import json
import logging

from models.database import get_db_connection

logger = logging.getLogger(__name__)


class BaselineEntryModel:
    """基线录入数据操作类"""

    # ------------------------------------------------------------------
    # 表结构初始化
    # ------------------------------------------------------------------

    @staticmethod
    def ensure_source_column():
        """确保 baseline_perf_data 表有 source 列（兼容 MySQL/SQLite）"""
        conn = get_db_connection()
        try:
            try:
                cursor = conn.cursor()
                cursor.execute('SHOW COLUMNS FROM baseline_perf_data')
                existing = {r['Field'] if isinstance(r, dict) else r[0]
                            for r in cursor.fetchall()}
            except Exception:
                existing = {r[1] for r in
                            conn.execute('PRAGMA table_info(baseline_perf_data)')}

            if 'source' not in existing:
                try:
                    conn.execute(
                        "ALTER TABLE baseline_perf_data "
                        "ADD COLUMN source VARCHAR(50) DEFAULT 'xlsx_import'"
                    )
                    conn.commit()
                    logger.info("baseline_perf_data.source 列已添加")
                except Exception:
                    pass
        finally:
            conn.close()

    @staticmethod
    def ensure_audit_table():
        """确保 baseline_entry_logs 审计日志表存在"""
        conn = get_db_connection()
        try:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS baseline_entry_logs (
                    id INT PRIMARY KEY AUTO_INCREMENT,
                    operator VARCHAR(255) NOT NULL,
                    task_id INT,
                    category_name VARCHAR(255) NOT NULL,
                    version_name VARCHAR(255) NOT NULL,
                    env_name VARCHAR(255) NOT NULL,
                    new_categories INT NOT NULL DEFAULT 0,
                    new_versions INT NOT NULL DEFAULT 0,
                    new_envs INT NOT NULL DEFAULT 0,
                    new_entries INT NOT NULL DEFAULT 0,
                    updated_entries INT NOT NULL DEFAULT 0,
                    entry_summary TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            conn.commit()
            try:
                conn.execute(
                    'CREATE INDEX idx_baseline_entry_logs_time '
                    'ON baseline_entry_logs(created_at)'
                )
                conn.execute(
                    'CREATE INDEX idx_baseline_entry_logs_operator '
                    'ON baseline_entry_logs(operator)'
                )
                conn.commit()
            except Exception:
                pass
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 归属查询 / 新建
    # ------------------------------------------------------------------

    @staticmethod
    def _ensure_category(conn, name):
        """查询或新建分类，返回 (category_id, is_new)"""
        row = conn.execute(
            'SELECT id FROM baseline_categories WHERE name = ?', (name,)
        ).fetchone()
        if row:
            return (row['id'], False)
        try:
            cursor = conn.execute(
                'INSERT INTO baseline_categories (name, display_name) VALUES (?, ?)',
                (name, name)
            )
            return (cursor.lastrowid, True)
        except Exception:
            row = conn.execute(
                'SELECT id FROM baseline_categories WHERE name = ?', (name,)
            ).fetchone()
            if row:
                return (row['id'], False)
            raise

    @staticmethod
    def _ensure_version(conn, category_id, version):
        """查询或新建版本，返回 (version_id, is_new)"""
        row = conn.execute(
            'SELECT id FROM baseline_versions WHERE category_id = ? AND version = ?',
            (category_id, version)
        ).fetchone()
        if row:
            return (row['id'], False)
        try:
            cursor = conn.execute(
                'INSERT INTO baseline_versions (category_id, version) VALUES (?, ?)',
                (category_id, version)
            )
            return (cursor.lastrowid, True)
        except Exception:
            row = conn.execute(
                'SELECT id FROM baseline_versions WHERE category_id = ? AND version = ?',
                (category_id, version)
            ).fetchone()
            if row:
                return (row['id'], False)
            raise

    @staticmethod
    def _ensure_environment(conn, version_id, env_name):
        """查询或新建环境，返回 (env_id, is_new)"""
        row = conn.execute(
            'SELECT id FROM baseline_environments WHERE version_id = ? AND env_name = ?',
            (version_id, env_name)
        ).fetchone()
        if row:
            return (row['id'], False)
        try:
            cursor = conn.execute(
                'INSERT INTO baseline_environments '
                '(version_id, env_name, source_file, env_info) VALUES (?, ?, ?, ?)',
                (version_id, env_name, 'perf_detail_entry', '{}')
            )
            return (cursor.lastrowid, True)
        except Exception:
            row = conn.execute(
                'SELECT id FROM baseline_environments '
                'WHERE version_id = ? AND env_name = ?',
                (version_id, env_name)
            ).fetchone()
            if row:
                return (row['id'], False)
            raise

    # ------------------------------------------------------------------
    # 性能数据 upsert
    # ------------------------------------------------------------------

    @staticmethod
    def _upsert_perf_data(conn, env_id, entry, cursor=None):
        """
        插入或更新单条性能数据。

        匹配键: (env_id, test_case)
        - 已存在 → UPDATE 仅非空字段（source='perf_detail_entry'）
        - 不存在 → INSERT 新条目

        返回: 'created' 或 'updated'

        注意: cursor 参数必须传入，因为 MySQLConnectionWrapper.execute() 每次
        创建新 cursor，在 InnoDB REPEATABLE READ 下，新 cursor 的 SELECT
        看不到同一事务中前面 INSERT 的数据，导致 upsert 失效。
        """
        test_case = entry.get('test_case', '')

        if cursor:
            row = cursor.execute(
                'SELECT id FROM baseline_perf_data WHERE env_id = ? AND test_case = ?',
                (env_id, test_case)
            )
            row = cursor.fetchone() if row else None
        else:
            row = conn.execute(
                'SELECT id FROM baseline_perf_data WHERE env_id = ? AND test_case = ?',
                (env_id, test_case)
            ).fetchone()

        allowed_fields = [
            'iops', 'bw_mbs', 'lat_ms', 'lat_99_ms', 'lat_999_ms', 'lat_max_ms',
            'read_iops', 'read_bw_mbs', 'write_iops', 'write_bw_mbs',
            'lat_p9999_ms', 'iodepth', 'perf_level', 'extra_data',
        ]

        if row:
            updates = ['source = ?']
            params = ['perf_detail_entry']
            for field in allowed_fields:
                if field in entry and entry[field] is not None:
                    updates.append(f'{field} = ?')
                    params.append(entry[field])
            params.append(row['id'])
            sql = (
                f"UPDATE baseline_perf_data SET {', '.join(updates)} "
                f"WHERE id = ?"
            )
            if cursor:
                cursor.execute(sql, params)
            else:
                conn.execute(sql, params)
            return 'updated'
        else:
            from datetime import datetime
            cols = ['env_id', 'test_case', 'sheet_name', 'source', 'created_at']
            vals = [env_id, test_case, 'perf_detail_entry', 'perf_detail_entry',
                    datetime.now().strftime('%Y-%m-%d %H:%M:%S')]
            for field in allowed_fields:
                if field in entry and entry[field] is not None:
                    cols.append(field)
                    vals.append(entry[field])
            placeholders = ', '.join(['?'] * len(cols))
            col_names = ', '.join(cols)
            sql = (
                f"INSERT INTO baseline_perf_data ({col_names}) "
                f"VALUES ({placeholders})"
            )
            if cursor:
                cursor.execute(sql, vals)
            else:
                conn.execute(sql, vals)
            return 'created'

    # ------------------------------------------------------------------
    # 检查已存在条目
    # ------------------------------------------------------------------

    @staticmethod
    def check_existing(category, version, env_name, test_cases):
        """
        检查目标归属信息下哪些 test_case 已存在。

        返回: [{"test_case": str, "id": int}, ...]
        """
        conn = get_db_connection()
        try:
            row = conn.execute(
                'SELECT id FROM baseline_categories WHERE name = ?',
                (category,)
            ).fetchone()
            if not row:
                return []
            category_id = row['id']

            row = conn.execute(
                'SELECT id FROM baseline_versions '
                'WHERE category_id = ? AND version = ?',
                (category_id, version)
            ).fetchone()
            if not row:
                return []
            version_id = row['id']

            row = conn.execute(
                'SELECT id FROM baseline_environments '
                'WHERE version_id = ? AND env_name = ?',
                (version_id, env_name)
            ).fetchone()
            if not row:
                return []
            env_id = row['id']

            if not test_cases:
                return []

            placeholders = ', '.join(['?'] * len(test_cases))
            sql = (
                f"SELECT id, test_case FROM baseline_perf_data "
                f"WHERE env_id = ? AND test_case IN ({placeholders})"
            )
            rows = conn.execute(
                sql, [env_id] + list(test_cases)
            ).fetchall()
            return [{'test_case': r['test_case'], 'id': r['id']} for r in rows]
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 事务性录入
    # ------------------------------------------------------------------

    @staticmethod
    def enter_from_task(task_id, category, version, env_name,
                        entries, operator):
        """
        执行基线录入（事务性操作）。

        流程:
          1. 查询/新建 baseline_categories
          2. 查询/新建 baseline_versions
          3. 查询/新建 baseline_environments
          4. 逐条查询/插入/更新 baseline_perf_data
          5. 写入 baseline_entry_logs 审计日志
          6. COMMIT 或 ROLLBACK

        返回: {
            "new_categories": int,
            "new_versions": int,
            "new_envs": int,
            "new_entries": int,
            "updated_entries": int,
            "env_id": int
        }
        """
        BaselineEntryModel.ensure_source_column()
        BaselineEntryModel.ensure_audit_table()

        conn = get_db_connection()
        try:
            category_id, cat_is_new = BaselineEntryModel._ensure_category(
                conn, category
            )
            version_id, ver_is_new = BaselineEntryModel._ensure_version(
                conn, category_id, version
            )
            env_id, env_is_new = BaselineEntryModel._ensure_environment(
                conn, version_id, env_name
            )

            new_entries = 0
            updated_entries = 0
            entry_summary = []

            # 使用单一 cursor 贯穿整个事务，避免 MySQLConnectionWrapper.execute()
            # 每次创建新 cursor 导致 InnoDB REPEATABLE READ 下 SELECT 看不到
            # 同一事务中前面 INSERT 的数据（教训 #49 的变体）
            cursor = conn.cursor()

            for entry in entries:
                result = BaselineEntryModel._upsert_perf_data(
                    conn, env_id, entry, cursor=cursor
                )
                if result == 'created':
                    new_entries += 1
                    entry_summary.append({
                        'test_case': entry.get('test_case', ''),
                        'action': 'created'
                    })
                else:
                    updated_entries += 1
                    entry_summary.append({
                        'test_case': entry.get('test_case', ''),
                        'action': 'updated'
                    })

            from datetime import datetime
            cursor.execute('''
                INSERT INTO baseline_entry_logs
                    (operator, task_id, category_name, version_name, env_name,
                     new_categories, new_versions, new_envs,
                     new_entries, updated_entries, entry_summary, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                operator, task_id, category, version, env_name,
                1 if cat_is_new else 0,
                1 if ver_is_new else 0,
                1 if env_is_new else 0,
                new_entries, updated_entries,
                json.dumps(entry_summary, ensure_ascii=False),
                datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            ))

            conn.commit()

            result = {
                'new_categories': 1 if cat_is_new else 0,
                'new_versions': 1 if ver_is_new else 0,
                'new_envs': 1 if env_is_new else 0,
                'new_entries': new_entries,
                'updated_entries': updated_entries,
                'env_id': env_id,
            }
            logger.info(
                "基线录入完成: operator=%s, task_id=%s, category=%s, "
                "version=%s, env=%s, new_entries=%d, updated_entries=%d",
                operator, task_id, category, version, env_name,
                new_entries, updated_entries
            )
            return result
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(
                "基线录入失败，已回滚: operator=%s, task_id=%s, "
                "category=%s, version=%s, env=%s, error=%s",
                operator, task_id, category, version, env_name, e
            )
            raise
        finally:
            conn.close()
