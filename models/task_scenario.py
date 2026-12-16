# -*- coding: utf-8 -*-
"""
任务-场景关联模型
解耦 IO 用例与测试节点：删除节点只删 sub_tasks，不删 task_scenarios 关联，
使 IO 用例 tab 的数据源独立于 sub_tasks 聚合。
"""
from .database import get_db_connection


class TaskScenarioModel:
    """任务-场景关联操作类"""

    @staticmethod
    def ensure_table():
        """确保 task_scenarios 表存在，并从已有 task_nodes 补充历史关联"""
        conn = get_db_connection()
        conn.execute('''
            CREATE TABLE IF NOT EXISTS task_scenarios (
                id INT PRIMARY KEY AUTO_INCREMENT,
                task_id INT NOT NULL,
                scenario_id INT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY uk_task_scenario (task_id, scenario_id),
                FOREIGN KEY (task_id) REFERENCES tasks(id),
                FOREIGN KEY (scenario_id) REFERENCES scenarios(id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 ROW_FORMAT=DYNAMIC
        ''')
        conn.commit()
        # 数据迁移：从已有 task_nodes 补充 task_scenarios 关联
        try:
            conn.execute('''
                INSERT IGNORE INTO task_scenarios (task_id, scenario_id)
                SELECT DISTINCT task_id, scenario_id FROM task_nodes
                WHERE scenario_id IS NOT NULL AND scenario_id != 0
            ''')
            conn.commit()
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"task_scenarios migration skipped: {e}")
        conn.close()

    @staticmethod
    def get_by_task_id(task_id):
        """获取任务关联的所有场景（含场景详情，排除已删除的场景）
        按 task_nodes.exec_order 的最小值排序，支持前端 moveScenario 上移/下移。

        如果 task_scenarios 表为空但 task_nodes 中有 scenario_id!=0 的行，
        自动从 task_nodes 补充关联（兼容旧数据/克隆任务未写关联表的情况）。
        """
        conn = get_db_connection()
        cursor = conn.cursor()

        # 先检查 task_scenarios 是否有数据
        cursor.execute(
            'SELECT COUNT(*) AS cnt FROM task_scenarios WHERE task_id = %s',
            (task_id,))
        cnt = cursor.fetchone()['cnt']

        if cnt == 0:
            # fallback: 从 task_nodes 中提取 distinct scenario_id 补充关联
            cursor.execute('''
                INSERT IGNORE INTO task_scenarios (task_id, scenario_id)
                SELECT DISTINCT task_id, scenario_id FROM task_nodes
                WHERE task_id = %s AND scenario_id IS NOT NULL AND scenario_id != 0
            ''', (task_id,))
            conn.commit()

        cursor.execute('''
            SELECT ts.id, ts.task_id, ts.scenario_id, ts.exec_order,
                   s.name as scenario_name, s.description as scenario_description,
                   s.bs, s.rw, s.iodepth, s.numjobs, s.runtime,
                   s.extra_opts, s.test_model, s.rwmixread,
                   s.precondition, s.precondition_bs, s.precondition_passes,
                   s.warmup_rounds, s.think_time,
                   (SELECT MIN(exec_order) FROM task_nodes WHERE task_id = ts.task_id AND scenario_id = ts.scenario_id) AS min_exec_order
            FROM task_scenarios ts
            INNER JOIN scenarios s ON ts.scenario_id = s.id
            WHERE ts.task_id = %s
            ORDER BY COALESCE(ts.exec_order, min_exec_order, ts.id), ts.id
        ''', (task_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        # 清理孤儿关联（场景已被删除但关联还在）
        orphan_cursor = conn.cursor()
        orphan_cursor.execute('''
            DELETE FROM task_scenarios
            WHERE task_id = %s AND scenario_id NOT IN (SELECT id FROM scenarios)
        ''', (task_id,))
        conn.commit()
        conn.close()
        return rows

    @staticmethod
    def add(task_id, scenario_id):
        """添加任务-场景关联（忽略重复）"""
        conn = get_db_connection()
        try:
            conn.execute(
                'INSERT IGNORE INTO task_scenarios (task_id, scenario_id) VALUES (%s, %s)',
                (task_id, scenario_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def remove(task_id, scenario_id):
        """删除任务-场景关联"""
        conn = get_db_connection()
        try:
            conn.execute(
                'DELETE FROM task_scenarios WHERE task_id = %s AND scenario_id = %s',
                (task_id, scenario_id)
            )
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def remove_by_task_id(task_id):
        """删除任务的所有场景关联"""
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM task_scenarios WHERE task_id = %s', (task_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def exists(task_id, scenario_id):
        """检查任务-场景关联是否存在"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT 1 FROM task_scenarios WHERE task_id = %s AND scenario_id = %s',
            (task_id, scenario_id)
        )
        row = cursor.fetchone()
        conn.close()
        return row is not None
