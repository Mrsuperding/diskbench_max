# -*- coding: utf-8 -*-
"""
流水线边（DAG 依赖关系）数据模型
"""
from .database import get_db_connection


class PipelineEdgeModel:

    @staticmethod
    def get_by_pipeline(pipeline_id):
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM pipeline_edges WHERE pipeline_id = ?',
                (pipeline_id,),
            )
            return [dict(r) for r in cursor.fetchall()]
        finally:
            conn.close()

    @staticmethod
    def create(pipeline_id, from_node_id, to_node_id, edge_type='serial'):
        conn = get_db_connection()
        try:
            cursor = conn.execute(
                'INSERT INTO pipeline_edges (pipeline_id, from_node_id, to_node_id, edge_type) VALUES (?, ?, ?, ?)',
                (pipeline_id, from_node_id, to_node_id, edge_type),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    @staticmethod
    def delete(edge_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM pipeline_edges WHERE id = %s', (edge_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete_by_pipeline(pipeline_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM pipeline_edges WHERE pipeline_id = %s', (pipeline_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def batch_create(pipeline_id, edges_data):
        conn = get_db_connection()
        try:
            for ed in edges_data:
                edge_type = ed.get('edge_type', 'serial')
                parallel_mode = ed.get('parallel_mode', 'all')
                conn.execute(
                    'INSERT INTO pipeline_edges (pipeline_id, from_node_id, to_node_id, edge_type, parallel_mode) VALUES (?, ?, ?, ?, ?)',
                    (pipeline_id, ed['from_node_id'], ed['to_node_id'], edge_type, parallel_mode),
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def has_cycle(pipeline_id):
        conn = get_db_connection()
        try:
            edges = conn.execute(
                'SELECT from_node_id, to_node_id FROM pipeline_edges WHERE pipeline_id = ?',
                (pipeline_id,),
            ).fetchall()
            adj = {}
            for e in edges:
                adj.setdefault(e['from_node_id'], []).append(e['to_node_id'])
            visited = set()
            in_stack = set()

            def dfs(node):
                visited.add(node)
                in_stack.add(node)
                for neighbor in adj.get(node, []):
                    if neighbor in in_stack:
                        return True
                    if neighbor not in visited and dfs(neighbor):
                        return True
                in_stack.remove(node)
                return False

            all_nodes = set()
            for e in edges:
                all_nodes.add(e['from_node_id'])
                all_nodes.add(e['to_node_id'])
            for n in all_nodes:
                if n not in visited and dfs(n):
                    return True
            return False
        finally:
            conn.close()

    @staticmethod
    def get_parallel_groups(pipeline_id):
        """返回 pipeline 下所有并行组（连通分量），每个 Set 是一组 node_id"""
        conn = get_db_connection()
        try:
            edges = conn.execute(
                'SELECT from_node_id, to_node_id FROM pipeline_edges WHERE pipeline_id = ? AND edge_type = ?',
                (pipeline_id, 'parallel'),
            ).fetchall()
            if not edges:
                return []
            parent = {}
            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x
            def union(a, b):
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[ra] = rb
            for e in edges:
                fn, tn = e['from_node_id'], e['to_node_id']
                if fn not in parent: parent[fn] = fn
                if tn not in parent: parent[tn] = tn
                union(fn, tn)
            groups = {}
            for n in parent:
                r = find(n)
                groups.setdefault(r, set()).add(n)
            return list(groups.values())
        finally:
            conn.close()

    @staticmethod
    def get_parallel_mode(pipeline_id, group_node_ids):
        """查询并行组的 parallel_mode，组内任一边为 race 则返回 'race'"""
        if not group_node_ids:
            return 'all'
        conn = get_db_connection()
        try:
            placeholders = ','.join('?' for _ in group_node_ids)
            rows = conn.execute(
                f'SELECT parallel_mode FROM pipeline_edges WHERE pipeline_id = ? AND edge_type = ? '
                f'AND from_node_id IN ({placeholders})',
                (pipeline_id, 'parallel', *group_node_ids),
            ).fetchall()
            for r in rows:
                if r['parallel_mode'] == 'race':
                    return 'race'
            return 'all'
        finally:
            conn.close()
