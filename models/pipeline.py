# -*- coding: utf-8 -*-
"""
流水线定义数据模型
"""
from .database import get_db_connection


class PipelineModel:

    @staticmethod
    def get_all():
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('''
                SELECT * FROM pipelines ORDER BY created_at DESC
            ''')
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_by_id(pipeline_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM pipelines WHERE id = %s', (pipeline_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def create(name, description='', tags='', created_by=''):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO pipelines (name, description, tags, created_by) VALUES (%s, %s, %s, %s)',
                (name, description, tags, created_by),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    @staticmethod
    def update(pipeline_id, **kwargs):
        allowed = {'name', 'description', 'tags', 'status'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = %s' for k in filtered)
        values = list(filtered.values()) + [pipeline_id]
        conn = get_db_connection()
        try:
            conn.execute(f'UPDATE pipelines SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = %s', values)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete(pipeline_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM pipeline_edges WHERE pipeline_id = %s', (pipeline_id,))
            conn.execute('DELETE FROM pipeline_nodes WHERE pipeline_id = %s', (pipeline_id,))
            conn.execute('DELETE FROM pipelines WHERE id = %s', (pipeline_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_stats():
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT COUNT(*) AS total FROM pipelines')
            row = cursor.fetchone()
            total = row['total'] if row else 0
            cursor.execute("""
                SELECT COUNT(*) AS cnt FROM pipeline_runs WHERE DATE(created_at) = CURDATE()
            """)
            today_runs = cursor.fetchone()
            cursor.execute("""
                SELECT COUNT(*) AS total, SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS success
                FROM pipeline_runs
            """)
            stats_row = cursor.fetchone()
            success_rate = (stats_row['success'] / stats_row['total'] * 100) if stats_row and stats_row['total'] else 0
            cursor.execute("SELECT COUNT(*) AS cnt FROM pipeline_runs WHERE status = 'running'")
            running = cursor.fetchone()
            return {
                'total_pipelines': total,
                'today_runs': today_runs['cnt'] if today_runs else 0,
                'success_rate': round(success_rate, 1),
                'running_count': running['cnt'] if running else 0,
            }
        finally:
            conn.close()
