# -*- coding: utf-8 -*-
"""
测试用例模型

参照 Diskbench TestCase：定义"测什么"（IO参数 + 基线阈值 + 通过/失败标准），
用例在所有 TestHostConfig 上执行，两层配置正交组合。
"""
from .database import get_db_connection


class TestCaseModel:

    @staticmethod
    def get_all():
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM test_cases ORDER BY exec_order, id')
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_by_id(case_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM test_cases WHERE id = %s', (case_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(name, description, bs, rw, iodepth, numjobs=1, runtime=60,
               rwmixread=70, extra_opts='', exec_order=0,
               baseline_iops=None, baseline_bw=None, baseline_lat=None):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO test_cases (name, description, bs, rw, iodepth, numjobs, runtime,
                                    rwmixread, extra_opts, exec_order,
                                    baseline_iops, baseline_bw, baseline_lat)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (name, description, bs, rw, iodepth, numjobs, runtime,
              rwmixread, extra_opts, exec_order,
              baseline_iops, baseline_bw, baseline_lat))
        case_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return case_id

    @staticmethod
    def update(case_id, **kwargs):
        allowed = {'name', 'description', 'bs', 'rw', 'iodepth', 'numjobs', 'runtime',
                   'rwmixread', 'extra_opts', 'exec_order',
                   'baseline_iops', 'baseline_bw', 'baseline_lat'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = %s' for k in filtered)
        values = list(filtered.values()) + [case_id]
        conn = get_db_connection()
        conn.execute(f'UPDATE test_cases SET {set_clause} WHERE id = %s', values)
        conn.commit()
        conn.close()

    @staticmethod
    def delete(case_id):
        conn = get_db_connection()
        conn.execute('DELETE FROM test_cases WHERE id = %s', (case_id,))
        conn.commit()
        conn.close()

    @staticmethod
    def judge_result(case_id, actual_iops, actual_bw, actual_lat):
        """用例级别的 pass/fail/warn 判定（参照 Diskbench TestCase 预期阈值）"""
        case = TestCaseModel.get_by_id(case_id)
        if not case:
            return 'unknown', '用例不存在'

        verdicts = []
        if case.get('baseline_iops') and case['baseline_iops'] > 0:
            if actual_iops < case['baseline_iops'] * 0.9:
                verdicts.append(f'IOPS={actual_iops:.1f} < 基线{case["baseline_iops"]:.1f}*0.9')
        if case.get('baseline_bw') and case['baseline_bw'] > 0:
            if actual_bw < case['baseline_bw'] * 0.9:
                verdicts.append(f'BW={actual_bw:.1f} < 基线{case["baseline_bw"]:.1f}*0.9')
        if case.get('baseline_lat') and case['baseline_lat'] > 0:
            if actual_lat > case['baseline_lat'] * 1.1:
                verdicts.append(f'LAT={actual_lat:.1f} > 基线{case["baseline_lat"]:.1f}*1.1')

        if not verdicts:
            return 'pass', ''
        return 'fail', '; '.join(verdicts)
