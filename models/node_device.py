# -*- coding: utf-8 -*-
"""
节点设备主数据模型

设备是一等实体：每个 (node_id, device_path) 唯一。
数据来源：节点 SSH 连接成功后自动发现（lsblk），或从 task_nodes.devices 逗号串提取。
用户不直接操作此表——前端选节点后自动展示设备下拉列表。
"""
from .database import get_db_connection


class NodeDeviceModel:

    @staticmethod
    def ensure_table():
        conn = get_db_connection()
        conn.execute('''
            CREATE TABLE IF NOT EXISTS node_devices (
                id INT PRIMARY KEY AUTO_INCREMENT,
                node_id INT NOT NULL,
                device_path VARCHAR(255) NOT NULL,
                device_type VARCHAR(50) DEFAULT '',
                size_gb INT DEFAULT 0,
                scheduler VARCHAR(50) DEFAULT '',
                is_active INT DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (node_id) REFERENCES nodes(id),
                UNIQUE KEY uk_node_device (node_id, device_path)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
        ''')
        try:
            conn.execute('CREATE INDEX IF NOT EXISTS idx_node_devices_node ON node_devices(node_id)')
        except Exception:
            pass
        conn.commit()
        conn.close()

    @staticmethod
    def get_by_node_id(node_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT * FROM node_devices WHERE node_id = %s AND is_active = 1 ORDER BY device_path',
            (node_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_by_id(device_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM node_devices WHERE id = %s', (device_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_node_and_path(node_id, device_path):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT * FROM node_devices WHERE node_id = %s AND device_path = %s',
            (node_id, device_path))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def get_or_create(node_id, device_path, device_type='', size_gb=0, scheduler=''):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id FROM node_devices WHERE node_id = %s AND device_path = %s',
            (node_id, device_path))
        row = cursor.fetchone()
        if row:
            device_id = row[0]
        else:
            cursor.execute('''
                INSERT INTO node_devices (node_id, device_path, device_type, size_gb, scheduler)
                VALUES (%s, %s, %s, %s, %s)
            ''', (node_id, device_path, device_type, size_gb, scheduler))
            device_id = cursor.lastrowid
            conn.commit()
        conn.close()
        return device_id

    @staticmethod
    def upsert_from_discovery(node_id, devices_info):
        """从 SSH 发现的设备列表批量注册（已存在则更新类型/大小，不存在则插入）

        Args:
            node_id: 节点 ID
            devices_info: list of dict, 每个包含 device_path, device_type, size_gb, scheduler
        """
        conn = get_db_connection()
        for dev in devices_info:
            path = dev.get('device_path', '')
            if not path:
                continue
            cursor = conn.cursor()
            cursor.execute(
                'SELECT id FROM node_devices WHERE node_id = %s AND device_path = %s',
                (node_id, path))
            existing = cursor.fetchone()
            if existing:
                conn.execute('''
                    UPDATE node_devices SET device_type=%s, size_gb=%s, scheduler=%s, is_active=1
                    WHERE id=%s
                ''', (dev.get('device_type', ''), dev.get('size_gb', 0),
                      dev.get('scheduler', ''), existing[0]))
            else:
                conn.execute('''
                    INSERT INTO node_devices (node_id, device_path, device_type, size_gb, scheduler)
                    VALUES (%s, %s, %s, %s, %s)
                ''', (node_id, path, dev.get('device_type', ''),
                      dev.get('size_gb', 0), dev.get('scheduler', '')))
        conn.commit()
        conn.close()

    @staticmethod
    def set_inactive(node_id, device_paths_to_keep):
        """将节点上不在 keep 列表中的设备标记为 inactive"""
        conn = get_db_connection()
        conn.execute('''
            UPDATE node_devices SET is_active = 0
            WHERE node_id = %s AND device_path NOT IN ({})
        '''.format(','.join(['%s'] * len(device_paths_to_keep))),
            [node_id] + list(device_paths_to_keep))
        conn.commit()
        conn.close()
