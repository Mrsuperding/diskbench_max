# -*- coding: utf-8 -*-
"""
执行节点数据模型
"""
import json
from .database import get_db_connection


def _deserialize_output_values(rows):
    """对查询结果列表中的 output_values 和 input_values 做 JSON 反序列化"""
    for row_dict in rows:
        if row_dict.get('output_values') and isinstance(row_dict['output_values'], str):
            try:
                row_dict['output_values'] = json.loads(row_dict['output_values'])
            except (json.JSONDecodeError, TypeError):
                row_dict['output_values'] = {}
        elif not row_dict.get('output_values'):
            row_dict['output_values'] = {}
        if row_dict.get('input_values') and isinstance(row_dict['input_values'], str):
            try:
                row_dict['input_values'] = json.loads(row_dict['input_values'])
            except (json.JSONDecodeError, TypeError):
                row_dict['input_values'] = {}
        elif row_dict.get('input_values') is None:
            pass
    return rows

_SENTINEL = object()


class ExecutionNodeModel:
    """执行节点 CRUD"""

    @staticmethod
    def create(execution_id, node_id, script_id=None, input_values=None, upload_fio=None, sort_order=None):
        """创建节点执行记录（支持节点级配置覆盖 + 排序）"""
        if isinstance(input_values, dict):
            input_values = json.dumps(input_values, ensure_ascii=False)
        if sort_order is None:
            sort_order = ExecutionNodeModel.get_max_sort_order(execution_id) + 10
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO execution_nodes (execution_id, node_id, status, script_id, input_values, upload_fio, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)',
                (execution_id, node_id, 'pending', script_id, input_values, upload_fio, sort_order)
            )
            node_exec_id = cursor.lastrowid
            conn.commit()
            return node_exec_id
        finally:
            conn.close()

    @staticmethod
    def get_by_execution(execution_id):
        """获取执行的所有节点记录（含 output_values + ext_meta + 节点级配置 + sort_order）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT en.id, en.execution_id, en.node_id, en.status, en.pid, en.exit_code, '
            'en.stdout_path, en.stderr_path, en.error_msg, en.started_at, en.finished_at, '
            'en.output_values, en.ext_meta, '
            'en.script_id, en.input_values, en.upload_fio, en.sort_order, '
            'n.name as node_name, n.host as node_host '
            'FROM execution_nodes en LEFT JOIN nodes n ON en.node_id = n.id '
            'WHERE en.execution_id = ? ORDER BY en.sort_order ASC, en.id ASC',
            (execution_id,)
        )
        rows = cursor.fetchall()
        conn.close()
        result = [dict(r) for r in rows]
        return _deserialize_output_values(result)

    @staticmethod
    def get_by_id(node_exec_id):
        """根据ID获取节点执行记录（含 output_values + ext_meta + 节点级配置）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, execution_id, node_id, status, pid, exit_code, stdout_path, '
            'stderr_path, error_msg, started_at, finished_at, output_values, ext_meta, '
            'script_id, input_values, upload_fio, sort_order '
            'FROM execution_nodes WHERE id = ?',
            (node_exec_id,)
        )
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None
        result = dict(row)
        if result.get('output_values') and isinstance(result['output_values'], str):
            try:
                result['output_values'] = json.loads(result['output_values'])
            except (json.JSONDecodeError, TypeError):
                result['output_values'] = {}
        elif not result.get('output_values'):
            result['output_values'] = {}
        if result.get('input_values') and isinstance(result['input_values'], str):
            try:
                result['input_values'] = json.loads(result['input_values'])
            except (json.JSONDecodeError, TypeError):
                result['input_values'] = {}
        return result

    @staticmethod
    def update_running(node_exec_id, pid, ext_meta=None):
        """更新为 running 状态（可选 ext_meta）"""
        ext_meta_str = json.dumps(ext_meta, ensure_ascii=False) if ext_meta else None
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE execution_nodes SET status = 'running', pid = ?, started_at = NOW(), ext_meta = ? WHERE id = ?",
                (pid, ext_meta_str, node_exec_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_completed(node_exec_id, exit_code, stdout_path, stderr_path, output_values=None):
        """更新为 completed（含节点级输出参数）"""
        ov = json.dumps(output_values, ensure_ascii=False) if output_values else None
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE execution_nodes SET status = 'completed', exit_code = ?, stdout_path = ?, stderr_path = ?, output_values = ?, finished_at = NOW() WHERE id = ?",
                (exit_code, stdout_path, stderr_path, ov, node_exec_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_failed(node_exec_id, error_msg, stdout_path=None, stderr_path=None):
        """更新为 failed（可附带日志路径）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            if stdout_path or stderr_path:
                cursor.execute(
                    "UPDATE execution_nodes SET status = 'failed', error_msg = ?, stdout_path = ?, stderr_path = ?, finished_at = NOW() WHERE id = ?",
                    (error_msg, stdout_path, stderr_path, node_exec_id)
                )
            else:
                cursor.execute(
                    "UPDATE execution_nodes SET status = 'failed', error_msg = ?, finished_at = NOW() WHERE id = ?",
                    (error_msg, node_exec_id)
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_timeout(node_exec_id, exit_code, stdout_path, stderr_path, output_values=None):
        """更新为 timeout（含节点级输出参数）"""
        ov = json.dumps(output_values, ensure_ascii=False) if output_values else None
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE execution_nodes SET status = 'timeout', exit_code = ?, stdout_path = ?, stderr_path = ?, output_values = ?, finished_at = NOW() WHERE id = ?",
                (exit_code, stdout_path, stderr_path, ov, node_exec_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_log_paths(node_exec_id, stdout_path=None, stderr_path=None):
        """更新日志文件路径（增量采集时使用，不改变状态）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            updates = []
            params = []
            if stdout_path:
                updates.append("stdout_path = ?")
                params.append(stdout_path)
            if stderr_path:
                updates.append("stderr_path = ?")
                params.append(stderr_path)
            if not updates:
                return
            params.append(node_exec_id)
            cursor.execute(
                f"UPDATE execution_nodes SET {', '.join(updates)} WHERE id = ?",
                params
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_cancelled(node_exec_id):
        """更新为 cancelled"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE execution_nodes SET status = 'cancelled', finished_at = NOW() WHERE id = ?",
                (node_exec_id,)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_collect_failed(node_exec_id, error_msg):
        """更新为 collect_failed"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE execution_nodes SET status = 'collect_failed', error_msg = ?, finished_at = NOW() WHERE id = ?",
                (error_msg, node_exec_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def has_running_by_node(node_id):
        """检查节点是否有正在运行的自定义脚本（冲突检查）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) as cnt FROM execution_nodes WHERE node_id = ? AND status IN ('pending', 'running')",
            (node_id,)
        )
        row = cursor.fetchone()
        conn.close()
        cnt = row['cnt'] if row else 0
        return cnt > 0

    @staticmethod
    def get_running_by_node(node_id):
        """获取节点上所有 running 状态的执行记录"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT en.id, en.execution_id, en.pid, en.status FROM execution_nodes en WHERE en.node_id = ? AND en.status = 'running'",
            (node_id,)
        )
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def get_ext_meta(node_exec_id):
        """获取扩展元数据（解析 JSON）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT ext_meta FROM execution_nodes WHERE id = %s', (node_exec_id,))
        row = cursor.fetchone()
        conn.close()
        if not row or not row['ext_meta']:
            return None
        try:
            return json.loads(row['ext_meta'])
        except (json.JSONDecodeError, TypeError):
            return None

    @staticmethod
    def update_ext_meta(node_exec_id, updates):
        """部分更新扩展元数据（merge 模式，不覆盖已有字段）"""
        current = ExecutionNodeModel.get_ext_meta(node_exec_id) or {}
        current.update(updates)
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE execution_nodes SET ext_meta = ? WHERE id = ?',
                (json.dumps(current, ensure_ascii=False), node_exec_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_node_config(node_exec_id, script_id=_SENTINEL, input_values=_SENTINEL, upload_fio=_SENTINEL, node_id=_SENTINEL):
        """更新节点级配置覆盖（仅 pending 状态可用，_SENTINEL=不修改，None=清空覆盖）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT status FROM execution_nodes WHERE id = %s', (node_exec_id,))
            row = cursor.fetchone()
            if not row or row['status'] != 'pending':
                return False
            sets = []
            params = []
            if script_id is not _SENTINEL:
                sets.append('script_id = ?')
                params.append(script_id)
            if input_values is not _SENTINEL:
                if isinstance(input_values, dict):
                    input_values = json.dumps(input_values, ensure_ascii=False)
                sets.append('input_values = ?')
                params.append(input_values)
            if upload_fio is not _SENTINEL:
                sets.append('upload_fio = ?')
                params.append(upload_fio)
            if node_id is not _SENTINEL:
                sets.append('node_id = ?')
                params.append(node_id)
            if sets:
                params.append(node_exec_id)
                cursor.execute(f"UPDATE execution_nodes SET {', '.join(sets)} WHERE id = %s", params)
                conn.commit()
            return True
        finally:
            conn.close()

    @staticmethod
    def get_max_sort_order(execution_id):
        """获取指定执行记录中最大的 sort_order"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT MAX(sort_order) as max_so FROM execution_nodes WHERE execution_id = %s', (execution_id,))
        row = cursor.fetchone()
        conn.close()
        return row['max_so'] if row and row['max_so'] is not None else 0

    @staticmethod
    def batch_update_sort_order(execution_id, node_exec_ids):
        """批量更新排序（仅 pending 状态节点）
        
        Args:
            execution_id: 执行ID
            node_exec_ids: 按新顺序排列的节点执行ID列表
        
        Returns:
            True=成功, False=校验失败（节点列表不完整或状态已变更）
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT id FROM execution_nodes WHERE execution_id = ? AND status = ?',
                (execution_id, 'pending')
            )
            pending_ids = {row['id'] for row in cursor.fetchall()}
            if set(node_exec_ids) != pending_ids:
                return False
            for idx, ne_id in enumerate(node_exec_ids):
                cursor.execute(
                    'UPDATE execution_nodes SET sort_order = ? WHERE id = ? AND status = ?',
                    ((idx + 1) * 10, ne_id, 'pending')
                )
            conn.commit()
            return True
        finally:
            conn.close()
