# -*- coding: utf-8 -*-
"""
节点管理数据模型
"""
import os
from .database import get_db_connection


class NodeModel:
    """节点数据操作类"""

    @staticmethod
    def get_all(keyword=None):
        """获取所有节点（支持按名称或IP搜索）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        if keyword:
            cursor.execute('''
                SELECT id, name, host, port, auth_type, username, password,
                       key_file_path, key_passphrase, need_ssh2nano,
                       root_method, root_password, jump_host_id,
                       ssh_status, ssh_fail_count, last_ssh_check_at,
                       last_ssh_success_at, last_ssh_error, status, created_at
                FROM nodes WHERE name LIKE %s OR host LIKE %s
            ''', (f'%{keyword}%', f'%{keyword}%'))
        else:
            cursor.execute('''
                SELECT id, name, host, port, auth_type, username, password,
                       key_file_path, key_passphrase, need_ssh2nano,
                       root_method, root_password, jump_host_id,
                       ssh_status, ssh_fail_count, last_ssh_check_at,
                       last_ssh_success_at, last_ssh_error, status, created_at
                FROM nodes
            ''')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def get_by_id(node_id):
        """根据ID获取节点"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, name, host, port, auth_type, username, password,
                   key_file_path, key_passphrase, need_ssh2nano,
                   root_method, root_password, jump_host_id,
                   ssh_status, ssh_fail_count, last_ssh_check_at,
                   last_ssh_success_at, last_ssh_error, status, created_at
            FROM nodes WHERE id = %s
        ''', (node_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_host(host):
        """根据 host 查询节点（检查重复）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT id, name, host FROM nodes WHERE host = %s', (host,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(name, host, port, auth_type, username, password,
               key_file_path, key_passphrase, need_ssh2nano,
               root_method, root_password, jump_host_id=None):
        """创建新节点（name 唯一，host 可重复）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT id FROM nodes WHERE name = %s', (name,))
            if cursor.fetchone():
                raise ValueError(f"节点名称 '{name}' 已存在")
            cursor.execute('''
                INSERT INTO nodes (name, host, port, auth_type, username, password,
                                  key_file_path, key_passphrase, need_ssh2nano,
                                  root_method, root_password, jump_host_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ''', (name, host, port, auth_type, username, password,
                  key_file_path, key_passphrase, need_ssh2nano,
                  root_method, root_password, jump_host_id))
            node_id = cursor.lastrowid
            conn.commit()
            return node_id
        finally:
            conn.close()

    @staticmethod
    def update(node_id, name, host, port, auth_type, username, password,
               key_file_path, key_passphrase, need_ssh2nano,
               root_method, root_password, jump_host_id=None):
        """更新节点信息"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE nodes SET name = %s, host = %s, port = %s, auth_type = %s,
                            username = %s, password = %s, key_file_path = %s,
                            key_passphrase = %s, need_ssh2nano = %s,
                            root_method = %s, root_password = %s, jump_host_id = %s
            WHERE id = %s
        ''', (name, host, port, auth_type, username, password,
              key_file_path, key_passphrase, need_ssh2nano,
              root_method, root_password, jump_host_id, node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_status(node_id, status):
        """更新节点状态"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('UPDATE nodes SET status = %s WHERE id = %s', (status, node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def delete(node_id):
        """删除节点（包含密钥文件清理）"""
        # 先获取节点信息，清理密钥文件
        node = NodeModel.get_by_id(node_id)
        if node and node.get('key_file_path'):
            key_path = node['key_file_path']
            if os.path.exists(key_path):
                try:
                    os.remove(key_path)
                except Exception:
                    pass

        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM nodes WHERE id = %s', (node_id,))
        conn.commit()
        conn.close()