# -*- coding: utf-8 -*-
"""
任务模板数据模型
"""
import json
from .database import get_db_connection


class TemplateModel:
    """任务模板模型"""

    @staticmethod
    def get_all():
        """获取所有模板"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM task_templates ORDER BY updated_at DESC')
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_by_id(template_id):
        """根据 ID 获取模板"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM task_templates WHERE id = %s', (template_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(name, description, config_json):
        """创建模板"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO task_templates (name, description, config_json)
            VALUES (%s, %s, %s)
        ''', (name, description, json.dumps(config_json, ensure_ascii=False)))
        conn.commit()
        template_id = cursor.lastrowid
        conn.close()
        return template_id

    @staticmethod
    def update(template_id, name, description, config_json):
        """更新模板（覆盖保存）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE task_templates
            SET name = %s, description = %s, config_json = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
        ''', (name, description, json.dumps(config_json, ensure_ascii=False), template_id))
        conn.commit()
        conn.close()

    @staticmethod
    def delete(template_id):
        """删除模板"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('DELETE FROM task_templates WHERE id = %s', (template_id,))
        conn.commit()
        conn.close()
