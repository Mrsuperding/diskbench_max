# -*- coding: utf-8 -*-
"""
基线数据模型
"""
from .database import get_db_connection


class BaselineModel:
    """基线数据操作类"""

    @staticmethod
    def get_all():
        """获取所有基线"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT b.*, s.name as scenario_name, t.name as task_name
            FROM baselines b
            LEFT JOIN scenarios s ON b.scenario_id = s.id
            LEFT JOIN tasks t ON b.task_id = t.id
        ''')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def get_by_scenario_id(scenario_id):
        """获取某场景的生效基线"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT b.*, s.name as scenario_name, t.name as task_name
            FROM baselines b
            LEFT JOIN scenarios s ON b.scenario_id = s.id
            LEFT JOIN tasks t ON b.task_id = t.id
            WHERE b.scenario_id = %s AND b.is_active = 1
        ''', (scenario_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_id(baseline_id):
        """根据ID获取基线"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT b.*, s.name as scenario_name, t.name as task_name
            FROM baselines b
            LEFT JOIN scenarios s ON b.scenario_id = s.id
            LEFT JOIN tasks t ON b.task_id = t.id
            WHERE b.id = %s
        ''', (baseline_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(scenario_id, task_id, description, category_id=None, version_id=None, env_id=None):
        """创建新基线"""
        conn = get_db_connection()
        cursor = conn.cursor()

        # 确保 baselines 表有 category_id/version_id/env_id 列（兼容 MySQL/SQLite）
        try:
            cursor.execute('SHOW COLUMNS FROM baselines')
            existing = {r['Field'] if isinstance(r, dict) else r[0] for r in cursor.fetchall()}
        except Exception:
            existing = {r[1] for r in conn.execute('PRAGMA table_info(baselines)').fetchall()}

        new_cols = {
            'category_id': 'INT',
            'version_id': 'INT',
            'env_id': 'INT',
        }
        for col, typ in new_cols.items():
            if col not in existing:
                try:
                    conn.execute(f'ALTER TABLE baselines ADD COLUMN {col} {typ}')
                except Exception:
                    pass  # 列可能已被其他进程添加
        conn.commit()

        # 先将该场景的其他基线设为非激活
        cursor.execute('UPDATE baselines SET is_active = 0 WHERE scenario_id = %s', (scenario_id,))

        # 创建新基线
        cursor.execute('''
            INSERT INTO baselines (scenario_id, task_id, description, is_active, category_id, version_id, env_id)
            VALUES (%s, %s, %s, 1, %s, %s, %s)
        ''', (scenario_id, task_id, description, category_id, version_id, env_id))
        baseline_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return baseline_id

    @staticmethod
    def set_active(baseline_id, scenario_id):
        """设置激活基线"""
        conn = get_db_connection()
        cursor = conn.cursor()
        # 先禁用该场景的所有基线
        cursor.execute('UPDATE baselines SET is_active = 0 WHERE scenario_id = %s', (scenario_id,))
        # 激活指定基线
        cursor.execute('UPDATE baselines SET is_active = 1 WHERE id = %s', (baseline_id,))
        conn.commit()
        conn.close()

    @staticmethod
    def delete(baseline_id):
        """删除基线"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM baselines WHERE id = %s', (baseline_id,))
        conn.commit()
        conn.close()

    @staticmethod
    def get_baseline_task(scenario_id):
        """获取场景基线对应的任务数据（排除自身）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT t.* FROM baselines b JOIN tasks t ON t.id = b.task_id
            WHERE b.scenario_id = %s ORDER BY b.id DESC LIMIT 1
        ''', (scenario_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None