# -*- coding: utf-8 -*-
"""
脚本版本数据模型
"""
import json
import logging
from .database import get_db_connection

logger = logging.getLogger(__name__)


class ScriptVersionModel:
    """脚本版本 CRUD"""

    @staticmethod
    def create(script_id, file_path, content_hash, input_params, output_params):
        """创建版本记录

        Args:
            script_id: 脚本ID
            file_path: 服务端文件路径
            content_hash: SHA-256 哈希
            input_params: list 或 JSON 字符串
            output_params: list 或 JSON 字符串
        """
        if isinstance(input_params, (list, dict)):
            input_params = json.dumps(input_params, ensure_ascii=False)
        if isinstance(output_params, (list, dict)):
            output_params = json.dumps(output_params, ensure_ascii=False)

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            # 获取当前最大版本号
            cursor.execute(
                'SELECT MAX(version) as max_ver FROM script_versions WHERE script_id = ?',
                (script_id,)
            )
            row = cursor.fetchone()
            version = (row['max_ver'] or 0) + 1

            cursor.execute(
                'INSERT INTO script_versions (script_id, version, file_path, content_hash, input_params, output_params) VALUES (?, ?, ?, ?, ?, ?)',
                (script_id, version, file_path, content_hash, input_params, output_params)
            )
            version_id = cursor.lastrowid
            conn.commit()
            return {'id': version_id, 'version': version}
        finally:
            conn.close()

    @staticmethod
    def create_with_version(script_id, version, file_path, content_hash, input_params, output_params):
        """创建版本记录（指定版本号，用于克隆场景）

        与 create() 的区别：不使用 MAX(version)+1 自增，而是使用传入的 version 值。
        这确保克隆脚本的版本号与源脚本一一对应（v1→v1, v2→v2）。
        """
        if isinstance(input_params, (list, dict)):
            input_params = json.dumps(input_params, ensure_ascii=False)
        if isinstance(output_params, (list, dict)):
            output_params = json.dumps(output_params, ensure_ascii=False)

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO script_versions '
                '(script_id, version, file_path, content_hash, input_params, output_params) '
                'VALUES (?, ?, ?, ?, ?, ?)',
                (script_id, version, file_path, content_hash, input_params, output_params)
            )
            version_id = cursor.lastrowid
            conn.commit()
            return {'id': version_id, 'version': version}
        finally:
            conn.close()

    @staticmethod
    def get(script_id, version):
        """获取指定版本"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, script_id, version, file_path, content_hash, input_params, output_params, created_at FROM script_versions WHERE script_id = ? AND version = ?',
            (script_id, version)
        )
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None
        result = dict(row)
        result['input_params'] = json.loads(result.get('input_params', '[]'))
        result['output_params'] = json.loads(result.get('output_params', '[]'))
        return result

    @staticmethod
    def get_latest(script_id):
        """获取最新版本"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, script_id, version, file_path, content_hash, input_params, output_params, created_at FROM script_versions WHERE script_id = ? ORDER BY version DESC LIMIT 1',
            (script_id,)
        )
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None
        result = dict(row)
        result['input_params'] = json.loads(result.get('input_params', '[]'))
        result['output_params'] = json.loads(result.get('output_params', '[]'))
        return result

    @staticmethod
    def list_by_script(script_id):
        """列出脚本所有版本"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, script_id, version, file_path, content_hash, input_params, output_params, created_at FROM script_versions WHERE script_id = ? ORDER BY version DESC',
            (script_id,)
        )
        rows = cursor.fetchall()
        conn.close()
        results = []
        for r in rows:
            item = dict(r)
            item['input_params'] = json.loads(item.get('input_params', '[]'))
            item['output_params'] = json.loads(item.get('output_params', '[]'))
            results.append(item)
        return results

    @staticmethod
    def get_content(version_id):
        """读取版本脚本文件内容"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT file_path FROM script_versions WHERE id = ?',
            (version_id,)
        )
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None
        file_path = row['file_path']
        if not file_path:
            return None
        # 兼容 Windows 路径：提取 data/custom_scripts/... 部分，转为容器内绝对路径
        # file_path 可能是 D:\sofot\...\data\custom_scripts\250\v2.sh 或 /app/data/custom_scripts/250\v2.sh
        normalized = file_path.replace('\\', '/')
        if 'data/custom_scripts' in normalized:
            idx = normalized.index('data/custom_scripts')
            file_path = '/app/' + normalized[idx:]
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return f.read()
        except Exception as e:
            logger.warning(f'读取脚本文件失败: {file_path}, {e}')
            return None

    @staticmethod
    def get_by_id(version_id):
        """根据ID获取版本记录"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id, script_id, version, file_path, content_hash, input_params, output_params, created_at FROM script_versions WHERE id = ?',
            (version_id,)
        )
        row = cursor.fetchone()
        conn.close()
        if not row:
            return None
        result = dict(row)
        result['input_params'] = json.loads(result.get('input_params', '[]'))
        result['output_params'] = json.loads(result.get('output_params', '[]'))
        return result
