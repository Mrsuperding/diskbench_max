# -*- coding: utf-8 -*-
"""
测试主机配置模型

参照 Diskbench TestHostConfig：定义"哪些主机参与测试"以及"每台主机的设备"，
可跨任务复用，与 TestCase 正交组合。
"""
from .database import get_db_connection


class TestHostConfigModel:

    @staticmethod
    def get_all():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT thc.*, n.name as node_name, n.host, n.username, n.port
            FROM test_host_configs thc
            LEFT JOIN nodes n ON thc.node_id = n.id
            ORDER BY thc.created_at DESC
        ''')
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_by_id(config_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT thc.*, n.name as node_name, n.host, n.username, n.port
            FROM test_host_configs thc
            LEFT JOIN nodes n ON thc.node_id = n.id
            WHERE thc.id = %s
        ''', (config_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(name, description, node_id, devices, is_pressure=0):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO test_host_configs (name, description, node_id, devices, is_pressure)
            VALUES (%s, %s, %s, %s, %s)
        ''', (name, description, node_id, devices, is_pressure))
        config_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return config_id

    @staticmethod
    def update(config_id, **kwargs):
        allowed = {'name', 'description', 'node_id', 'devices', 'is_pressure'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = %s' for k in filtered)
        values = list(filtered.values()) + [config_id]
        conn = get_db_connection()
        conn.execute(f'UPDATE test_host_configs SET {set_clause} WHERE id = %s', values)
        conn.commit()
        conn.close()

    @staticmethod
    def delete(config_id):
        conn = get_db_connection()
        conn.execute('DELETE FROM test_host_configs WHERE id = %s', (config_id,))
        conn.commit()
        conn.close()
