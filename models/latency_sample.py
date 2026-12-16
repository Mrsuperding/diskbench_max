# -*- coding: utf-8 -*-
"""
延迟采样数据模型
"""
from .database import get_db_connection


class LatencySampleModel:

    @staticmethod
    def delete_by_task_and_subtask(task_id, sub_task_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE task_id=%s AND sub_task_id=%s',
                         (task_id, sub_task_id))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete_by_task_and_node(task_id, task_node_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE task_id=%s AND task_node_id=%s',
                         (task_id, task_node_id))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete_by_subtask(sub_task_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE sub_task_id=%s', (sub_task_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete_by_task(task_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE task_id=%s', (task_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def insert_or_replace(samples):
        """批量插入或替换延迟采样数据

        Args:
            samples: list of dict，每个 dict 包含 latency_samples 的列值
        """
        if not samples:
            return
        conn = get_db_connection()
        try:
            for s in samples:
                conn.execute('''
                    INSERT OR REPLACE INTO latency_samples (
                        task_id, sub_task_id, task_node_id, second, timestamp,
                        iops, iops_read, iops_write, bw, bw_read, bw_write,
                        lat_avg, lat_p99, lat_p999, lat_p9999, lat_max,
                        read_lat, write_lat
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ''', (
                    s.get('task_id'), s.get('sub_task_id'), s.get('task_node_id'),
                    s.get('second'), s.get('timestamp'),
                    s.get('iops'), s.get('iops_read'), s.get('iops_write'),
                    s.get('bw'), s.get('bw_read'), s.get('bw_write'),
                    s.get('lat_avg'), s.get('lat_p99'), s.get('lat_p999'),
                    s.get('lat_p9999'), s.get('lat_max'),
                    s.get('read_lat'), s.get('write_lat'),
                ))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def count_by_task(task_id, sub_task_id=None):
        conn = get_db_connection()
        if sub_task_id:
            row = conn.execute(
                'SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id=%s AND task_node_id=%s',
                (task_id, sub_task_id),
            ).fetchone()
            cnt = row['cnt'] if row else 0
            if cnt == 0:
                row = conn.execute(
                    'SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id=%s AND sub_task_id=%s',
                    (task_id, sub_task_id),
                ).fetchone()
                cnt = row['cnt'] if row else 0
        else:
            row = conn.execute(
                'SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id=%s',
                (task_id,),
            ).fetchone()
            cnt = row['cnt'] if row else 0
        conn.close()
        return cnt

    @staticmethod
    def get_samples_by_task(task_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT sub_task_id, second, timestamp, iops, bw, lat_avg,
                   lat_p99, lat_p999, lat_p9999, lat_max
            FROM latency_samples
            WHERE task_id = %s
            ORDER BY sub_task_id, second
        ''', (task_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def delete_by_task_node_ids(task_id, task_node_ids, conn=None):
        """按 task_node_id 列表批量删除采样数据

        如果传入 conn，则在该连接上执行（由调用方控制事务），否则自建连接。
        """
        if not task_node_ids:
            return
        placeholders = ','.join(['%s'] * len(task_node_ids))
        sql = f'DELETE FROM latency_samples WHERE task_id = %s AND task_node_id IN ({placeholders})'
        params = [task_id] + list(task_node_ids)
        if conn:
            conn.execute(sql, params)
        else:
            c = get_db_connection()
            try:
                c.execute(sql, params)
                c.commit()
            finally:
                c.close()

    @staticmethod
    def get_samples_by_subtask(task_id, sub_task_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT second, timestamp, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max,
                   iops, iops_read, iops_write, bw, bw_read, bw_write, read_lat, write_lat
            FROM latency_samples
            WHERE task_id=%s AND sub_task_id=%s
            ORDER BY second
        ''', (task_id, sub_task_id))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_samples_by_task_node(task_id, task_node_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT task_node_id as sub_task_id, second, timestamp, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max,
                   iops, iops_read, iops_write, bw, bw_read, bw_write, read_lat, write_lat
            FROM latency_samples
            WHERE task_id=%s AND task_node_id=%s
            ORDER BY second
        ''', (task_id, task_node_id))
        rows = [dict(r) for r in cursor.fetchall()]
        if not rows:
            cursor.execute('''
                SELECT sub_task_id, second, timestamp, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max,
                       iops, iops_read, iops_write, bw, bw_read, bw_write, read_lat, write_lat
                FROM latency_samples
                WHERE task_id=%s AND sub_task_id=%s
                ORDER BY second
            ''', (task_id, task_node_id))
            rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows
