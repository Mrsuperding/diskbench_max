# -*- coding: utf-8 -*-
"""
工作空间数据模型
"""
from .database import get_db_connection


class WorkspaceModel:

    @staticmethod
    def get_by_id(workspace_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                '''SELECT w.*, COUNT(DISTINCT t.id) as task_count,
                          (SELECT COUNT(*) FROM custom_scripts cs WHERE cs.workspace_id = w.id) as script_count
                   FROM workspaces w
                   LEFT JOIN tasks t ON t.workspace_id = w.id AND (t.is_deleted=0 OR t.is_deleted IS NULL)
                   WHERE w.id = ?
                   GROUP BY w.id''',
                (workspace_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def get_all_with_count():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT w.*, COUNT(DISTINCT t.id) as task_count,
                   (SELECT COUNT(*) FROM custom_scripts cs WHERE cs.workspace_id = w.id) as script_count
            FROM workspaces w
            LEFT JOIN tasks t ON t.workspace_id = w.id AND (t.is_deleted=0 OR t.is_deleted IS NULL)
            GROUP BY w.id
            ORDER BY w.created_at DESC
        ''')
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def create(name, description='', color=''):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                'INSERT INTO workspaces (name, description, color) VALUES (?, ?, ?)',
                (name, description, color),
            )
            conn.commit()
            workspace_id = cursor.lastrowid
            return workspace_id
        finally:
            conn.close()

    @staticmethod
    def update(workspace_id, name, description='', color=''):
        conn = get_db_connection()
        try:
            conn.execute(
                'UPDATE workspaces SET name=?, description=?, color=? WHERE id=?',
                (name, description, color, workspace_id),
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete(workspace_id):
        conn = get_db_connection()
        try:
            conn.execute('UPDATE tasks SET workspace_id = NULL WHERE workspace_id = %s', (workspace_id,))
            conn.execute('DELETE FROM workspaces WHERE id = %s', (workspace_id,))
            conn.commit()
        finally:
            conn.close()
