# -*- coding: utf-8 -*-
"""
脚本执行数据模型
"""
import json
import logging
from datetime import datetime
from .database import get_db_connection

logger = logging.getLogger(__name__)


class ScriptExecutionModel:
    """脚本执行 CRUD"""

    @staticmethod
    def create(name, script_id, script_version, timeout, input_values, execution_mode='parallel', upload_fio=False, fio_version=''):
        """创建执行记录"""
        if isinstance(input_values, dict):
            input_values = json.dumps(input_values, ensure_ascii=False)

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO script_executions (name, script_id, script_version, timeout, input_values, execution_mode, upload_fio, fio_version, status, progress_log) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (name, script_id, script_version, timeout, input_values, execution_mode, 1 if upload_fio else 0, fio_version, 'pending', '')
            )
            execution_id = cursor.lastrowid
            conn.commit()
            return execution_id
        finally:
            conn.close()

    @staticmethod
    def get_by_id(execution_id):
        """获取执行详情"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, name, script_id, script_version, status, timeout, execution_mode, input_values, output_values, exit_code, started_at, finished_at, error_msg, progress_log, upload_fio, fio_version, ext_meta, created_at FROM script_executions WHERE id = ?',
            (execution_id,)
        )
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None
        result = dict(row)
        result['input_values'] = json.loads(result.get('input_values', '{}'))
        if result.get('output_values'):
            result['output_values'] = json.loads(result['output_values'])
        else:
            result['output_values'] = {}
        result['upload_fio'] = bool(result.get('upload_fio', 0))
        if result.get('ext_meta') and isinstance(result['ext_meta'], str):
            try:
                result['ext_meta'] = json.loads(result['ext_meta'])
            except (json.JSONDecodeError, TypeError):
                result['ext_meta'] = {}
        elif not result.get('ext_meta'):
            result['ext_meta'] = {}
        return result

    @staticmethod
    def list_all(script_id=None, status=None, from_date=None, to_date=None, page=1, per_page=20):
        """执行列表（支持筛选+分页，含关联字段 script_name/node_count）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        conditions = []
        params = []
        if script_id is not None:
            conditions.append('se.script_id = ?')
            params.append(script_id)
        if status:
            conditions.append('se.status = ?')
            params.append(status)
        if from_date:
            conditions.append('se.created_at >= ?')
            params.append(from_date)
        if to_date:
            conditions.append('se.created_at <= ?')
            params.append(to_date)

        where_clause = (' WHERE ' + ' AND '.join(conditions)) if conditions else ''
        offset = (page - 1) * per_page

        cursor.execute(
            f'''SELECT se.id, se.name, se.script_id, se.script_version, se.status,
                       se.timeout, se.started_at, se.finished_at, se.created_at,
                       cs.name AS script_name,
                       (SELECT COUNT(*) FROM execution_nodes en WHERE en.execution_id = se.id) AS node_count
                FROM script_executions se
                LEFT JOIN custom_scripts cs ON se.script_id = cs.id
                {where_clause}
                ORDER BY se.created_at DESC
                LIMIT ? OFFSET ?''',
            params + [per_page, offset]
        )
        rows = cursor.fetchall()

        cursor.execute(
            f'SELECT COUNT(*) as cnt FROM script_executions se{where_clause}',
            params
        )
        total = cursor.fetchone()['cnt']
        conn.close()
        return {'executions': [dict(r) for r in rows], 'total': total}

    @staticmethod
    def update_status(execution_id, status, error_msg=None):
        """更新执行状态"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            if status == 'running':
                cursor.execute(
                    "UPDATE script_executions SET status = ?, started_at = NOW() WHERE id = ?",
                    (status, execution_id)
                )
            elif status in ('completed', 'failed', 'timeout', 'cancelled', 'collect_failed', 'partial_failed', 'force_stopped'):
                error_val = error_msg if error_msg else ''
                cursor.execute(
                    "UPDATE script_executions SET status = ?, finished_at = NOW(), error_msg = ? WHERE id = ?",
                    (status, error_val, execution_id)
                )
            else:
                cursor.execute(
                    'UPDATE script_executions SET status = ? WHERE id = ?',
                    (status, execution_id)
                )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_output_values(execution_id, output_values):
        """更新输出参数解析结果"""
        if isinstance(output_values, dict):
            output_values = json.dumps(output_values, ensure_ascii=False)

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE script_executions SET output_values = ? WHERE id = ?',
                (output_values, execution_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_exit_code(execution_id, exit_code):
        """更新退出码"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE script_executions SET exit_code = ? WHERE id = ?',
                (exit_code, execution_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_pending_config(execution_id, execution_mode=None, upload_fio=None):
        """更新待执行配置（仅 pending 状态可用）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT status FROM script_executions WHERE id = %s', (execution_id,))
            row = cursor.fetchone()
            if not row or row['status'] != 'pending':
                return False
            sets = []
            params = []
            if execution_mode is not None:
                sets.append('execution_mode = ?')
                params.append(execution_mode)
            if upload_fio is not None:
                sets.append('upload_fio = ?')
                params.append(1 if upload_fio else 0)
            if sets:
                params.append(execution_id)
                cursor.execute(f"UPDATE script_executions SET {', '.join(sets)} WHERE id = %s", params)
                conn.commit()
            return True
        finally:
            conn.close()

    @staticmethod
    def append_progress_log(execution_id, message):
        """追加进度日志（带时间戳前缀）"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_entry = f'[{timestamp}] {message}'
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT progress_log FROM script_executions WHERE id = ?',
                (execution_id,)
            )
            row = cursor.fetchone()
            existing = row['progress_log'] if row else ''
            new_log = (existing + '\n' + log_entry).strip() if existing else log_entry
            cursor.execute(
                'UPDATE script_executions SET progress_log = ? WHERE id = ?',
                (new_log, execution_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_by_script(script_id):
        """获取脚本的所有执行"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, name, script_id, script_version, status, timeout, started_at, finished_at, created_at FROM script_executions WHERE script_id = ? ORDER BY created_at DESC',
            (script_id,)
        )
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def update_name(execution_id, new_name):
        """更新执行记录名称（所有状态均允许修改）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('UPDATE script_executions SET name = %s WHERE id = %s', (new_name, execution_id))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    @staticmethod
    def update_ext_meta(execution_id, updates):
        """合并更新 ext_meta（merge 模式，不覆盖已有 key）"""
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute('SELECT ext_meta FROM script_executions WHERE id = %s', (execution_id,))
            row = cursor.fetchone()
            current = {}
            if row and row['ext_meta']:
                try:
                    current = json.loads(row['ext_meta'])
                except (json.JSONDecodeError, TypeError):
                    current = {}
            if not isinstance(current, dict):
                current = {}
            current.update(updates)
            cursor.execute(
                'UPDATE script_executions SET ext_meta = %s WHERE id = %s',
                (json.dumps(current, ensure_ascii=False), execution_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def batch_delete(execution_ids):
        """批量删除执行记录（running/pending 状态跳过）"""
        deleted = 0
        skipped = 0
        errors = []
        for eid in execution_ids:
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute('SELECT id, status FROM script_executions WHERE id = %s', (eid,))
                row = cursor.fetchone()
                if not row:
                    skipped += 1
                    errors.append(f'ID={eid}: 记录不存在')
                    continue
                if row['status'] in ('running', 'pending'):
                    skipped += 1
                    errors.append(f'ID={eid}: 状态为 {row["status"]}，无法删除')
                    continue
                cursor.execute('DELETE FROM execution_nodes WHERE execution_id = %s', (eid,))
                cursor.execute('DELETE FROM script_executions WHERE id = %s', (eid,))
                conn.commit()
                deleted += 1
            except Exception as e:
                errors.append(f'ID={eid}: {e}')
                skipped += 1
            finally:
                conn.close()
        return {'deleted': deleted, 'skipped': skipped, 'errors': errors}
