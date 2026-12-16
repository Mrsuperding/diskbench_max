# -*- coding: utf-8 -*-
"""
任务日志归档模型
"""
from datetime import datetime
from .database import get_db_connection


class TaskLogArchiveModel:

    @staticmethod
    def create(task_id, file_path, file_size=0, file_count=0, status='pending'):
        conn = get_db_connection()
        try:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            cursor = conn.execute('''
                INSERT INTO task_log_archives (task_id, file_path, file_size, file_count, status, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
            ''', (task_id, file_path, file_size, file_count, status, now))
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    @staticmethod
    def get_by_task_id(task_id):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                'SELECT * FROM task_log_archives WHERE task_id=%s ORDER BY id DESC LIMIT 1',
                (task_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def get_by_id(archive_id):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                'SELECT * FROM task_log_archives WHERE id=%s',
                (archive_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def update_status(archive_id, status, file_size=None, file_count=None, error_msg=None):
        conn = get_db_connection()
        try:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            if status in ('completed', 'failed'):
                conn.execute('''
                    UPDATE task_log_archives
                    SET status=%s, file_size=COALESCE(%s, file_size),
                        file_count=COALESCE(%s, file_count),
                        error_msg=COALESCE(%s, error_msg), completed_at=%s
                    WHERE id=%s
                ''', (status, file_size, file_count, error_msg, now, archive_id))
            else:
                conn.execute('''
                    UPDATE task_log_archives
                    SET status=%s, error_msg=COALESCE(%s, error_msg)
                    WHERE id=%s
                ''', (status, error_msg, archive_id))
            conn.commit()
        finally:
            conn.close()


class TaskNodeLogModel:

    @staticmethod
    def create(task_node_id, task_id, status='pending'):
        conn = get_db_connection()
        try:
            conn.execute('''
                INSERT INTO task_node_logs (task_node_id, task_id, status)
                VALUES (%s, %s, %s)
            ''', (task_node_id, task_id, status))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_status(task_node_id, task_id, status, remote_file_count=None, remote_file_list=None, error_msg=None):
        conn = get_db_connection()
        try:
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            sets = ['status=%s']
            params = [status]
            if remote_file_count is not None:
                sets.append('remote_file_count=%s')
                params.append(remote_file_count)
            if remote_file_list is not None:
                sets.append('remote_file_list=%s')
                params.append(remote_file_list)
            if error_msg is not None:
                sets.append('error_msg=%s')
                params.append(error_msg)
            if status in ('completed', 'failed'):
                sets.append('completed_at=%s')
                params.append(now)
            elif status == 'collecting':
                sets.append('started_at=%s')
                params.append(now)
            sets_str = ', '.join(sets)
            params.extend([task_node_id, task_id])
            conn.execute(f'''
                UPDATE task_node_logs SET {sets_str}
                WHERE task_node_id=%s AND task_id=%s
            ''', params)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_by_task_id(task_id):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                'SELECT * FROM task_node_logs WHERE task_id=%s',
                (task_id,))
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_collection_progress(task_id):
        conn = get_db_connection()
        try:
            cursor = conn.execute('''
                SELECT
                    COUNT(*) as total,
                    SUM(CASE WHEN status IN ('completed','skipped') THEN 1 ELSE 0 END) as collected,
                    SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) as failed
                FROM task_node_logs WHERE task_id=%s
            ''', (task_id,))
            row = cursor.fetchone()
            return dict(row) if row else {'total': 0, 'collected': 0, 'failed': 0}
        finally:
            conn.close()
