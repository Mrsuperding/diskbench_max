# -*- coding: utf-8 -*-
"""
流水线节点数据模型
"""
from .database import get_db_connection


class PipelineNodeModel:

    @staticmethod
    def get_by_pipeline(pipeline_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM pipeline_nodes WHERE pipeline_id = ? ORDER BY id',
                (pipeline_id,),
            )
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def get_by_id(node_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT * FROM pipeline_nodes WHERE id = %s', (node_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    @staticmethod
    def create(pipeline_id, name, task_type='fio_test', task_config='{}',
               timeout_seconds=3600, retry_count=0, failure_strategy='abort'):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                '''INSERT INTO pipeline_nodes
                   (pipeline_id, name, task_type, task_config, timeout_seconds, retry_count, failure_strategy)
                   VALUES (?, ?, ?, ?, ?, ?, ?)''',
                (pipeline_id, name, task_type, task_config, timeout_seconds, retry_count, failure_strategy),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    @staticmethod
    def update(node_id, **kwargs):
        allowed = {'name', 'task_type', 'task_config', 'timeout_seconds', 'retry_count', 'failure_strategy'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = ?' for k in filtered)
        values = list(filtered.values()) + [node_id]
        conn = get_db_connection()
        try:
            conn.execute(f'UPDATE pipeline_nodes SET {set_clause} WHERE id = %s', values)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete(node_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM pipeline_edges WHERE from_node_id = %s OR to_node_id = %s', (node_id, node_id))
            conn.execute('DELETE FROM pipeline_nodes WHERE id = %s', (node_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete_by_pipeline(pipeline_id):
        conn = get_db_connection()
        try:
            node_ids = [r['id'] for r in conn.execute(
                'SELECT id FROM pipeline_nodes WHERE pipeline_id = ?', (pipeline_id,)
            ).fetchall()]
            if node_ids:
                placeholders = ','.join(['%s'] * len(node_ids))
                conn.execute(
                    f'DELETE FROM pipeline_edges WHERE from_node_id IN ({placeholders}) OR to_node_id IN ({placeholders})',
                    node_ids + node_ids,
                )
            conn.execute('DELETE FROM pipeline_nodes WHERE pipeline_id = %s', (pipeline_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def batch_create(pipeline_id, nodes_data):
        conn = get_db_connection()
        try:
            id_map = {}
            for nd in nodes_data:
                cursor = conn.execute(
                    '''INSERT INTO pipeline_nodes
                       (pipeline_id, name, task_type, task_config, timeout_seconds, retry_count, failure_strategy)
                       VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    (pipeline_id, nd['name'], nd.get('task_type', 'fio_test'),
                     nd.get('task_config', '{}'), nd.get('timeout_seconds', 3600),
                     nd.get('retry_count', 0), nd.get('failure_strategy', 'abort')),
                )
                id_map[nd.get('temp_id', nd['name'])] = cursor.lastrowid
            conn.commit()
            return id_map
        finally:
            conn.close()
