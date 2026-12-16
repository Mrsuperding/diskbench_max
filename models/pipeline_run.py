# -*- coding: utf-8 -*-
"""
流水线运行实例数据模型
"""
from .database import get_db_connection


class PipelineRunModel:

    @staticmethod
    def get_by_pipeline(pipeline_id, limit=20):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                '''SELECT * FROM pipeline_runs
                   WHERE pipeline_id = ?
                   ORDER BY created_at DESC LIMIT ?''',
                (pipeline_id, limit),
            )
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_by_id(run_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM pipeline_runs WHERE id = %s', (run_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def create(pipeline_id, trigger_type='manual', triggered_by='', scheduled_at=None):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                '''INSERT INTO pipeline_runs (pipeline_id, trigger_type, triggered_by, status, scheduled_at)
                   VALUES (?, ?, ?, 'pending', ?)''',
                (pipeline_id, trigger_type, triggered_by, scheduled_at),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    @staticmethod
    def update_status(run_id, status, error_msg=None):
        conn = get_db_connection()
        try:
            if status == 'running':
                # resume 后重新运行：清掉 paused 时期写入的 finished_at
                conn.execute(
                    'UPDATE pipeline_runs SET status = ?, started_at = CURRENT_TIMESTAMP, finished_at = NULL WHERE id = ?',
                    (status, run_id),
                )
            elif status in ('success', 'failed', 'cancelled', 'partial', 'force_stopped', 'paused'):
                conn.execute(
                    'UPDATE pipeline_runs SET status = ?, finished_at = CURRENT_TIMESTAMP, error_msg = COALESCE(?, error_msg) WHERE id = ?',
                    (status, error_msg, run_id),
                )
            else:
                conn.execute(
                    'UPDATE pipeline_runs SET status = ? WHERE id = ?',
                    (status, run_id),
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_running_by_pipeline(pipeline_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM pipeline_runs WHERE pipeline_id = ? AND status = 'running'",
                (pipeline_id,),
            )
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def cancel_running(pipeline_id):
        conn = get_db_connection()
        try:
            conn.execute(
                "UPDATE pipeline_runs SET status = 'cancelled', finished_at = CURRENT_TIMESTAMP WHERE pipeline_id = ? AND status = 'running'",
                (pipeline_id,),
            )
            conn.commit()
        finally:
            conn.close()
