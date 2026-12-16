# -*- coding: utf-8 -*-
"""
跳板机数据模型
"""
from .database import get_db_connection


class JumpHostModel:
    """跳板机数据操作类"""

    @staticmethod
    def create(name, host, port, username, password, auth_type='password',
               key_file_path='', key_passphrase='', description='',
               max_concurrent_sessions=20):
        """创建跳板机，返回 id"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO jump_hosts (name, host, port, username, password,
                                    auth_type, key_file_path, key_passphrase,
                                    description, max_concurrent_sessions)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (name, host, port, username, password, auth_type,
              key_file_path, key_passphrase, description, max_concurrent_sessions))
        jh_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return jh_id

    @staticmethod
    def get_all():
        """获取所有跳板机（不含密码），供 API 返回用"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, name, host, port, username, auth_type,
                   key_file_path, key_passphrase, description,
                   status, max_concurrent_sessions, is_active,
                   last_check_at, last_error, created_at, updated_at
            FROM jump_hosts ORDER BY id
        ''')
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_all_brief():
        """获取所有跳板机简要信息（id, name, host），供下拉选择用"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT id, name, host FROM jump_hosts ORDER BY id')
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows


    @staticmethod
    def update(jump_host_id, **kwargs):
        """更新跳板机信息。kwargs 中有值的字段才更新。
        password 为空字符串时不更新（防止编辑时清空密码）。
        updated_at 自动设为当前时间。"""
        fields = []
        values = []

        for key in ['name', 'host', 'port', 'username', 'auth_type',
                     'key_file_path', 'description', 'max_concurrent_sessions',
                     'is_active']:
            if key in kwargs and kwargs[key] is not None:
                fields.append(f'{key} = ?')
                values.append(kwargs[key])

        # password 特殊处理：空字符串不更新
        if 'password' in kwargs and kwargs['password']:
            fields.append('password = ?')
            values.append(kwargs['password'])

        if 'key_passphrase' in kwargs and kwargs['key_passphrase']:
            fields.append('key_passphrase = ?')
            values.append(kwargs['key_passphrase'])

        if 'status' in kwargs:
            fields.append('status = ?')
            values.append(kwargs['status'])

        if 'last_check_at' in kwargs:
            fields.append('last_check_at = ?')
            values.append(kwargs['last_check_at'])

        if 'last_error' in kwargs:
            fields.append('last_error = ?')
            values.append(kwargs['last_error'])

        fields.append("updated_at = CURRENT_TIMESTAMP")
        values.append(jump_host_id)

        conn = get_db_connection()
        conn.execute(f'UPDATE jump_hosts SET {", ".join(fields)} WHERE id = %s', values)
        conn.commit()
        conn.close()

    @staticmethod
    def delete(jump_host_id):
        """删除跳板机。如果有节点关联则拒绝删除，返回 (success, message)"""
        count = JumpHostModel.get_associated_node_count(jump_host_id)
        if count > 0:
            return False, f'该跳板机下还有 {count} 个关联节点，无法删除'

        conn = get_db_connection()
        conn.execute('DELETE FROM jump_hosts WHERE id = %s', (jump_host_id,))
        conn.commit()
        conn.close()
        return True, ''

    @staticmethod
    def get_associated_node_count(jump_host_id):
        """获取关联的节点数量"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) as cnt FROM nodes WHERE jump_host_id = %s', (jump_host_id,))
        row = cursor.fetchone()
        conn.close()
        return row['cnt'] if row else 0

    @staticmethod
    def update_status(jump_host_id, status, last_error=None):
        """更新状态和最近错误"""
        conn = get_db_connection()
        if last_error:
            conn.execute('''UPDATE jump_hosts SET status = %s, last_error = %s, last_check_at = CURRENT_TIMESTAMP
                            WHERE id = %s''', (status, last_error, jump_host_id))
        else:
            conn.execute('''UPDATE jump_hosts SET status = %s, last_check_at = CURRENT_TIMESTAMP
                            WHERE id = %s''', (status, jump_host_id))
        conn.commit()
        conn.close()

    @staticmethod
    def get_credentials(jump_host_id):
        """获取包含密码的完整信息（仅供 SSHService 内部使用）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT id, name, host, port, username, password, auth_type,
                   key_file_path, key_passphrase, description, status,
                   max_concurrent_sessions, is_active, last_check_at, last_error
            FROM jump_hosts
            WHERE id = %s
        ''', (jump_host_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None
