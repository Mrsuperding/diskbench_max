# -*- coding: utf-8 -*-
"""
测试结果数据模型
"""
from .database import get_db_connection


class ResultModel:
    """测试结果数据操作类"""

    @staticmethod
    def get_by_task_id(task_id):
        """获取任务的所有结果"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT r.*, n.name as node_name, n.host,
                   st.fio_bs, st.fio_rw, st.fio_iodepth
            FROM results r
            LEFT JOIN nodes n ON r.node_id = n.id
            LEFT JOIN task_nodes st ON r.sub_task_id = st.id
            WHERE r.task_id = %s
            ORDER BY n.name, r.device, r.sub_task_id
        ''', (task_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def create(task_id, node_id, device, iops, bw, lat_avg, lat_99, lat_999, lat_9999, lat_max, fio_json, sub_task_id=None):
        """创建测试结果"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO results (task_id, node_id, device, sub_task_id, iops, bw, lat_avg, lat_99, lat_999, lat_9999, lat_max, fio_json)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (task_id, node_id, device, sub_task_id, iops, bw, lat_avg, lat_99, lat_999, lat_9999, lat_max, fio_json))
        result_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return result_id

    @staticmethod
    def delete_by_task_id(task_id):
        """删除任务的所有结果"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM results WHERE task_id = %s', (task_id,))
        conn.commit()
        conn.close()