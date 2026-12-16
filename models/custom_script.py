# -*- coding: utf-8 -*-
"""
自定义脚本数据模型
"""
from .database import get_db_connection


class CustomScriptModel:
    """自定义脚本 CRUD"""

    @staticmethod
    def create(name, description='', workspace_id=None):
        """创建脚本记录"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO custom_scripts (name, description, workspace_id) VALUES (?, ?, ?)',
                (name, description, workspace_id)
            )
            script_id = cursor.lastrowid
            conn.commit()
            return script_id
        finally:
            conn.close()

    @staticmethod
    def get_by_id(script_id):
        """获取脚本详情"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, name, description, current_version, workspace_id, created_at, updated_at FROM custom_scripts WHERE id = ?',
            (script_id,)
        )
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def get_by_name(name):
        """按名称查询（唯一性校验）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, name, description, current_version, workspace_id, created_at, updated_at FROM custom_scripts WHERE name = ?',
            (name,)
        )
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def list_all(page=1, per_page=20, workspace_id=None, keyword=None):
        """分页列表（支持按空间过滤和关键字搜索）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        offset = (page - 1) * per_page

        conditions = []
        params = []
        if workspace_id is not None:
            conditions.append('workspace_id = %s')
            params.append(workspace_id)
        if keyword:
            conditions.append('name LIKE %s')
            params.append(f'%{keyword}%')

        where_clause = (' WHERE ' + ' AND '.join(conditions)) if conditions else ''

        cursor.execute(
            f'SELECT id, name, description, current_version, workspace_id, created_at, updated_at FROM custom_scripts{where_clause} ORDER BY updated_at DESC LIMIT %s OFFSET %s',
            params + [per_page, offset]
        )
        rows = cursor.fetchall()
        cursor.execute(f'SELECT COUNT(*) as cnt FROM custom_scripts{where_clause}', params)
        total_row = cursor.fetchone()
        total = total_row['cnt'] if total_row else 0
        conn.close()
        return {'scripts': [dict(r) for r in rows], 'total': total}

    @staticmethod
    def update(script_id, description=None, workspace_id=None, name=None):
        """更新元数据"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            if name is not None:
                cursor.execute(
                    "UPDATE custom_scripts SET name = ?, updated_at = NOW() WHERE id = ?",
                    (name, script_id)
                )
            if description is not None:
                cursor.execute(
                    "UPDATE custom_scripts SET description = ?, updated_at = NOW() WHERE id = ?",
                    (description, script_id)
                )
            if workspace_id is not None:
                cursor.execute(
                    "UPDATE custom_scripts SET workspace_id = ?, updated_at = NOW() WHERE id = ?",
                    (workspace_id, script_id)
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def increment_version(script_id):
        """版本号+1"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE custom_scripts SET current_version = current_version + 1, updated_at = NOW() WHERE id = ?",
                (script_id,)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def set_current_version(script_id, version):
        """直接设置当前版本号（用于克隆场景，非自增）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE custom_scripts SET current_version = ?, "
                "updated_at = NOW() "
                "WHERE id = ?",
                (version, script_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete(script_id):
        """删除脚本"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM custom_scripts WHERE id = %s', (script_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def has_running_executions(script_id):
        """检查是否有 running 状态的执行（删除保护，仅保护正在执行的）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) as cnt FROM script_executions WHERE script_id = ? AND status = 'running'",
            (script_id,)
        )
        row = cursor.fetchone()
        conn.close()
        cnt = row['cnt'] if row else 0
        return cnt > 0
