# -*- coding: utf-8 -*-
"""
环境信息数据模型
"""
from .database import get_db_connection


class EnvironmentModel:
    """环境信息数据操作类"""

    @staticmethod
    def get_by_task_id(task_id):
        """获取任务的环境信息"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM environments WHERE task_id = %s', (task_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(task_id, version, cluster_info, pool_config, notes):
        """创建环境信息"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO environments (task_id, version, cluster_info, pool_config, notes)
            VALUES (%s, %s, %s, %s, %s)
        ''', (task_id, version, cluster_info, pool_config, notes))
        env_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return env_id

    @staticmethod
    def update(task_id, version, cluster_info, pool_config, notes):
        """更新环境信息"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE environments SET version = %s, cluster_info = %s, pool_config = %s, notes = %s
            WHERE task_id = %s
        ''', (version, cluster_info, pool_config, notes, task_id))
        conn.commit()
        conn.close()