# -*- coding: utf-8 -*-
"""
测试场景数据模型
"""
from .database import get_db_connection


class ScenarioModel:
    """测试场景数据操作类"""

    @staticmethod
    def ensure_table():
        """确保 scenarios 表包含所有必要列（MySQL: 用 INFORMATION_SCHEMA 检查列）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        from config import MYSQL_DATABASE
        cursor.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'scenarios'",
            (MYSQL_DATABASE,)
        )
        existing_cols = {row['COLUMN_NAME'] for row in cursor.fetchall()}
        migrations = [
            ("size", "VARCHAR(50) DEFAULT ''"),
            ("offset", "VARCHAR(50) DEFAULT ''"),
            ("direct", "INT DEFAULT 1"),
            ("time_based", "INT DEFAULT 1"),
            ("ramp_time", "INT DEFAULT 0"),
            ("data_consistency_check", "INT DEFAULT 0"),
        ]
        col_type_migrations = [
            ("iodepth", "VARCHAR(100) NOT NULL DEFAULT '1'"),
        ]
        for col_name, col_type in migrations:
            if col_name not in existing_cols:
                cursor.execute(f'ALTER TABLE scenarios ADD COLUMN {col_name} {col_type}')
        for col_name, col_type in col_type_migrations:
            if col_name not in existing_cols:
                cursor.execute(f'ALTER TABLE scenarios ADD COLUMN {col_name} {col_type}')
            else:
                cursor.execute(
                    "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'scenarios' AND COLUMN_NAME = %s",
                    (MYSQL_DATABASE, col_name)
                )
                row = cursor.fetchone()
                if row and 'int' in row['COLUMN_TYPE'].lower():
                    cursor.execute(f'ALTER TABLE scenarios MODIFY COLUMN {col_name} {col_type}')
        conn.commit()
        conn.close()

    @staticmethod
    def get_all(keyword=None):
        """获取所有场景（支持按名称搜索）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        if keyword:
            cursor.execute('SELECT * FROM scenarios WHERE name LIKE %s ORDER BY created_at DESC', (f'%{keyword}%',))
        else:
            cursor.execute('SELECT * FROM scenarios ORDER BY created_at DESC')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def get_by_id(scenario_id):
        """根据ID获取场景"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM scenarios WHERE id = %s', (scenario_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(name, description, bs, rw, iodepth, numjobs, runtime, extra_opts, test_model,
               rwmixread=70, precondition=0, precondition_bs='1M', precondition_passes=1,
               warmup_rounds=0, think_time=0, size='', offset='', direct=1, time_based=1,
               ramp_time=0, data_consistency_check=0):
        """创建新场景"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO scenarios (name, description, bs, rw, iodepth, numjobs, runtime, extra_opts, test_model,
                                   rwmixread, precondition, precondition_bs, precondition_passes, warmup_rounds,
                                   think_time, size, offset, direct, time_based, ramp_time, data_consistency_check)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (name, description, bs, rw, iodepth, numjobs, runtime, extra_opts, test_model,
              rwmixread, precondition, precondition_bs, precondition_passes, warmup_rounds,
              think_time, size, offset, direct, time_based, ramp_time, data_consistency_check))
        scenario_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return scenario_id

    @staticmethod
    def update_io_params(scenario_id, **kwargs):
        """仅更新场景的 IO 参数字段（bs/rw/iodepth 等），不改 name/description"""
        allowed = {'bs', 'rw', 'iodepth', 'numjobs', 'runtime', 'extra_opts',
                   'rwmixread', 'size', 'offset', 'direct', 'time_based', 'ramp_time',
                   'precondition', 'precondition_bs', 'precondition_passes',
                   'warmup_rounds', 'think_time', 'test_model', 'data_consistency_check'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = %s' for k in filtered)
        values = list(filtered.values()) + [scenario_id]
        conn = get_db_connection()
        try:
            conn.execute(f'UPDATE scenarios SET {set_clause} WHERE id = %s', values)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete(scenario_id):
        """删除场景及其关联数据"""
        conn = get_db_connection()
        try:
            # 先删除引用该场景的关联数据
            conn.execute('DELETE FROM task_scenarios WHERE scenario_id = %s', (scenario_id,))
            conn.execute('DELETE FROM baselines WHERE scenario_id = %s', (scenario_id,))
            # task_nodes 和 sub_tasks 只清除 scenario_id 引用，不删记录
            conn.execute('UPDATE task_nodes SET scenario_id = 0 WHERE scenario_id = %s', (scenario_id,))
            conn.execute('UPDATE sub_tasks SET scenario_id = NULL WHERE scenario_id = %s', (scenario_id,))
            conn.execute('DELETE FROM scenarios WHERE id = %s', (scenario_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update(scenario_id, name, description, bs, rw, iodepth, numjobs, runtime, extra_opts, test_model,
               rwmixread=70, precondition=0, precondition_bs='1M', precondition_passes=1,
               warmup_rounds=0, think_time=0, size='', offset='', direct=1, time_based=1,
               ramp_time=0, data_consistency_check=0):
        """更新场景"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE scenarios SET name=%s, description=%s, bs=%s, rw=%s, iodepth=%s, numjobs=%s,
            runtime=%s, extra_opts=%s, test_model=%s, rwmixread=%s,
            precondition=%s, precondition_bs=%s, precondition_passes=%s, warmup_rounds=%s, think_time=%s,
            size=%s, offset=%s, direct=%s, time_based=%s, ramp_time=%s, data_consistency_check=%s
            WHERE id=%s
        ''', (name, description, bs, rw, iodepth, numjobs, runtime, extra_opts, test_model, rwmixread,
              precondition, precondition_bs, precondition_passes, warmup_rounds, think_time,
              size, offset, direct, time_based, ramp_time, data_consistency_check, scenario_id))
        conn.commit()
        conn.close()
