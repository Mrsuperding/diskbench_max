# -*- coding: utf-8 -*-
"""
测试任务数据模型
"""
from .database import get_db_connection


class TaskModel:
    """测试任务数据操作类"""

    @staticmethod
    def get_all():
        """获取所有任务"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT t.*, s.name as scenario_name, s.description as scenario_description
            FROM tasks t
            LEFT JOIN scenarios s ON t.scenario_id = s.id
            ORDER BY t.created_at DESC
        ''')
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def get_by_id(task_id):
        """根据ID获取任务"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT t.*, s.name as scenario_name, s.description as scenario_description,
                   s.bs, s.rw, s.iodepth, s.test_model
            FROM tasks t
            LEFT JOIN scenarios s ON t.scenario_id = s.id
            WHERE t.id = %s
        ''', (task_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def create(name, scenario_id):
        """创建新任务"""
        from datetime import datetime
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO tasks (name, scenario_id, status, created_at)
            VALUES (%s, %s, 'pending', %s)
        ''', (name, scenario_id, now))
        task_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return task_id

    @staticmethod
    def update_status(task_id, status, error_msg=None, finished_at=None, started_at=None):
        """更新任务状态（支持同时设置 finished_at/started_at）"""
        from datetime import datetime
        conn = get_db_connection()
        cursor = conn.cursor()
        fields = ['status = %s']
        values = [status]
        if error_msg is not None:
            fields.append('error_msg = %s')
            values.append(error_msg)
        if finished_at is not None:
            fields.append('finished_at = %s')
            values.append(finished_at)
        elif status in ('completed', 'failed', 'cancelled', 'stopped', 'partial_failed', 'timeout', 'collect_failed'):
            fields.append('finished_at = %s')
            values.append(datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        if started_at is not None:
            fields.append('started_at = %s')
            values.append(started_at)
        elif status == 'running':
            fields.append('started_at = %s')
            values.append(datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        elif status in ('completed', 'failed', 'cancelled', 'stopped', 'partial_failed', 'timeout', 'collect_failed'):
            fields.append('started_at = COALESCE(started_at, %s)')
            values.append(datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        values.append(task_id)
        cursor.execute(f'UPDATE tasks SET {", ".join(fields)} WHERE id = %s', values)
        conn.commit()
        conn.close()

    @staticmethod
    def get_progress_log(task_id):
        """获取任务进度日志"""
        conn = get_db_connection()
        row = conn.execute('SELECT progress_log FROM tasks WHERE id = %s', (task_id,)).fetchone()
        conn.close()
        return row['progress_log'] if row else None

    @staticmethod
    def update_progress_log(task_id, log):
        """更新任务进度日志"""
        conn = get_db_connection()
        conn.execute('UPDATE tasks SET progress_log = %s WHERE id = %s', (log, task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def get_think_time(task_id):
        """获取任务的 think_time 参数"""
        conn = get_db_connection()
        row = conn.execute('SELECT think_time FROM tasks WHERE id = %s', (task_id,)).fetchone()
        conn.close()
        return row['think_time'] if row else None

    @staticmethod
    def pause_task(task_id):
        """暂停任务"""
        from datetime import datetime
        conn = get_db_connection()
        cursor = conn.cursor()

        # 更新任务状态为 paused
        cursor.execute('UPDATE tasks SET status = %s, paused_at = %s WHERE id = %s',
                      ('paused', datetime.now().strftime('%Y-%m-%d %H:%M:%S'), task_id))

        # 更新所有 running 状态的子任务为 paused
        cursor.execute('UPDATE task_nodes SET status = %s WHERE task_id = %s AND status = %s',
                      ('paused', task_id, 'running'))

        conn.commit()
        conn.close()
        return True

    @staticmethod
    def resume_task(task_id):
        """恢复任务"""
        from datetime import datetime
        conn = get_db_connection()
        cursor = conn.cursor()

        # 更新任务状态为 pending
        cursor.execute('UPDATE tasks SET status = %s, resumed_at = %s WHERE id = %s',
                      ('pending', datetime.now().strftime('%Y-%m-%d %H:%M:%S'), task_id))

        # 更新所有 paused 状态的子任务为 pending
        cursor.execute('UPDATE task_nodes SET status = %s WHERE task_id = %s AND status = %s',
                      ('pending', task_id, 'paused'))

        conn.commit()
        conn.close()
        return True

    @staticmethod
    def stop_task(task_id):
        """强制停止任务"""
        from datetime import datetime
        conn = get_db_connection()
        cursor = conn.cursor()

        # 更新任务状态为 stopped
        cursor.execute('UPDATE tasks SET status = %s, finished_at = %s, error_msg = %s WHERE id = %s',
                    ('stopped', datetime.now().strftime('%Y-%m-%d %H:%M:%S'), '任务被手动暂停', task_id))
        conn.commit()

        # 更新所有 running 状态的子任务为 stopped
        cursor.execute('UPDATE task_nodes SET status = %s WHERE task_id = %s AND status = %s', ('stopped', task_id, 'running'))
        conn.commit()

        cursor.execute('UPDATE task_nodes SET status = %s, stopped_at = %s WHERE task_id = %s AND status = %s', ('stopped', datetime.now().strftime('%Y-%m-%d %H:%M:%S'), task_id, 'running'))
        conn.commit()
        conn.close()
        return True

    @staticmethod
    def force_stop_task(task_id):
        """强制停止任务（包括异常状态下的任务）"""
        from datetime import datetime

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('UPDATE tasks SET status = %s, error_msg = %s WHERE id = %s',
                    ('failed', f'任务被手动停止 - {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}', task_id))
        conn.commit()

        cursor.execute('UPDATE task_nodes SET status = %s, stopped_at = %s WHERE task_id = %s AND status NOT IN (%s, %s, %s, %s)',
                    ('stopped', datetime.now().strftime('%Y-%m-%d %H:%M:%S'), task_id,
                     'completed', 'failed', 'cancelled', 'stopped'))
        conn.commit()
        conn.close()

    @staticmethod
    def update_started(task_id):
        """更新任务开始时间"""
        from datetime import datetime
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('UPDATE tasks SET started_at = %s WHERE id = %s', (now, task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_finished(task_id):
        """更新任务完成时间"""
        from datetime import datetime
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('UPDATE tasks SET finished_at = %s WHERE id = %s', (now, task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_summary(task_id, total_iops, total_bw, avg_lat, avg_lat_99,
                       avg_lat_999=None, avg_lat_9999=None, avg_lat_max=None):
        """更新任务汇总结果"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE tasks SET total_iops = %s, total_bw = %s, avg_lat = %s, avg_lat_99 = %s,
                             avg_lat_999 = %s, avg_lat_9999 = %s, avg_lat_max = %s
            WHERE id = %s
        ''', (total_iops, total_bw, avg_lat, avg_lat_99,
              avg_lat_999, avg_lat_9999, avg_lat_max, task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def delete(task_id):
        """删除任务及其所有关联数据"""
        conn = get_db_connection()
        cursor = conn.cursor()

        # 1. 删 latency_samples（task_id 覆盖所有 sub_task_id）
        conn.execute('DELETE FROM latency_samples WHERE task_id = %s', (task_id,))

        # 2. 删 task_nodes
        conn.execute('DELETE FROM task_nodes WHERE task_id = %s', (task_id,))

        # 3. 删其他关联表
        conn.execute('DELETE FROM results WHERE task_id = %s', (task_id,))
        conn.execute('DELETE FROM environments WHERE task_id = %s', (task_id,))
        conn.execute('DELETE FROM baselines WHERE task_id = %s', (task_id,))
        conn.execute('DELETE FROM iostat_samples WHERE task_id = %s', (task_id,))
        conn.execute('DELETE FROM task_scenarios WHERE task_id = %s', (task_id,))

        # 4. 删 sub_tasks
        conn.execute('DELETE FROM sub_tasks WHERE task_id = %s', (task_id,))

        # 5. 删 tasks
        conn.execute('DELETE FROM tasks WHERE id = %s', (task_id,))
        conn.commit()
        conn.close()

    @staticmethod
    def add_node(task_id, node_id, devices):
        """为任务添加节点"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO task_nodes (task_id, node_id, devices)
            VALUES (%s, %s, %s)
        ''', (task_id, node_id, devices))
        conn.commit()
        conn.close()

    @staticmethod
    def get_task_nodes(task_id):
        """获取任务关联的节点（含注册行和展开执行行，用于 orchestrator 等内部逻辑）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT tn.*, n.name as node_name, n.host, n.username, n.password
            FROM task_nodes tn
            LEFT JOIN nodes n ON tn.node_id = n.id
            WHERE tn.task_id = %s
        ''', (task_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def get_registered_nodes(task_id):
        """获取任务的注册节点（仅 scenario_id=0 且无 fio_bs 的注册行，每节点 1 行，用于前端"测试节点"tab）

        修复：此前只按 scenario_id=0 过滤，矩阵模式（advanced）的执行行也是
        scenario_id=0 且带 fio_bs，导致 N 个 IO 模型行全部被误显示为重复
        节点+IP（任务 2136 出现 136 行相同 26.209.95.146 的根因）。
        注册行的判定标准：scenario_id=0 且 fio_bs 为空（无 IO 模型参数）。
        """
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT tn.*, n.name as node_name, n.host, n.username, n.password
            FROM task_nodes tn
            LEFT JOIN nodes n ON tn.node_id = n.id
            WHERE tn.task_id = %s AND tn.scenario_id = 0
              AND (tn.fio_bs IS NULL OR tn.fio_bs = '')
        ''', (task_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(row) for row in rows]

    @staticmethod
    def get_status_by_id(task_id):
        conn = get_db_connection()
        row = conn.execute('SELECT status FROM tasks WHERE id=%s', (task_id,)).fetchone()
        conn.close()
        return row['status'] if row else None

    @staticmethod
    def update_fields(task_id, **kwargs):
        allowed = {'workspace_id', 'scheduled_at', 'name', 'parent_task_id', 'status'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = %s' for k in filtered)
        values = list(filtered.values()) + [task_id]
        conn = get_db_connection()
        try:
            conn.execute(f'UPDATE tasks SET {set_clause} WHERE id = %s', values)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_scenario_ids_in(scenario_ids):
        if not scenario_ids:
            return []
        conn = get_db_connection()
        placeholders = ','.join(['%s'] * len(scenario_ids))
        rows = conn.execute(
            f'SELECT DISTINCT scenario_id FROM tasks WHERE scenario_id IN ({placeholders})',
            tuple(scenario_ids),
        ).fetchall()
        conn.close()
        return [row['scenario_id'] for row in rows]

    @staticmethod
    def update_parent_task_id(task_id, parent_task_id):
        conn = get_db_connection()
        try:
            conn.execute('UPDATE tasks SET parent_task_id = %s WHERE id = %s', (parent_task_id, task_id))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_by_parent_task_id(parent_task_id, statuses):
        if not statuses:
            return None
        conn = get_db_connection()
        placeholders = ','.join(['%s'] * len(statuses))
        row = conn.execute(
            f'SELECT id FROM tasks WHERE parent_task_id=%s AND status IN ({placeholders})',
            (parent_task_id,) + tuple(statuses),
        ).fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def reset_for_rerun(task_id, conn=None):
        """重新运行时重置任务级别字段

        清空汇总指标和进度日志，保留 started_at 历史值。
        如果传入 conn，则在该连接上执行（由调用方控制事务），否则自建连接。
        """
        sql = '''
            UPDATE tasks SET
                status = 'pending',
                finished_at = NULL,
                error_msg = NULL,
                total_iops = NULL, total_bw = NULL,
                avg_lat = NULL, avg_lat_99 = NULL,
                avg_lat_999 = NULL, avg_lat_9999 = NULL,
                avg_lat_max = NULL,
                progress_log = ''
            WHERE id = %s
        '''
        if conn:
            conn.execute(sql, (task_id,))
        else:
            c = get_db_connection()
            try:
                c.execute(sql, (task_id,))
                c.commit()
            finally:
                c.close()

    @staticmethod
    def reset_for_resume(task_id, conn=None):
        """继续运行时重置任务级别字段

        仅重置状态字段，保留 started_at、汇总指标和 progress_log。
        如果传入 conn，则在该连接上执行（由调用方控制事务），否则自建连接。
        """
        sql = '''
            UPDATE tasks SET
                status = 'pending',
                finished_at = NULL,
                error_msg = NULL
            WHERE id = %s
        '''
        if conn:
            conn.execute(sql, (task_id,))
        else:
            c = get_db_connection()
            try:
                c.execute(sql, (task_id,))
                c.commit()
            finally:
                c.close()

    @staticmethod
    def get_paged_list(page=1, per_page=20, search='', status_filter='', workspace_id=None):
        page = max(1, page)
        per_page = max(1, min(100, per_page))
        conditions = ["(t.is_deleted=0 OR t.is_deleted IS NULL)"]
        params = []

        if search:
            conditions.append("(t.name LIKE %s OR s.name LIKE %s)")
            params.extend([f'%{search}%', f'%{search}%'])

        if status_filter:
            conditions.append("t.status = %s")
            params.append(status_filter)

        if workspace_id:
            conditions.append("t.workspace_id = %s")
            params.append(workspace_id)

        where_clause = "WHERE " + " AND ".join(conditions)
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute(f'SELECT COUNT(*) as count FROM tasks t LEFT JOIN scenarios s ON t.scenario_id = s.id {where_clause}', tuple(params))
        total = cursor.fetchone()['count']

        offset = (page - 1) * per_page
        all_params = tuple(params) + (per_page, offset)
        cursor.execute(
            f'SELECT t.id, t.name, t.status, t.created_at, t.started_at, t.finished_at, '
            f't.error_msg, t.workspace_id, t.scheduled_at, t.scenario_id, '
            f't.is_deleted, t.parent_task_id, '
            f's.name as scenario_name, '
            f'w.name as workspace_name, '
            f'tn_stats.total_nodes, tn_stats.done_nodes '
            f'FROM tasks t '
            f'LEFT JOIN scenarios s ON t.scenario_id = s.id '
            f'LEFT JOIN workspaces w ON t.workspace_id = w.id '
            f'LEFT JOIN ('
            f'  SELECT task_id, COUNT(*) as total_nodes,'
            f'    SUM(CASE WHEN status IN ("completed","failed","cancelled","stopped","partial_failed","timeout","collect_failed","abandoned") THEN 1 ELSE 0 END) as done_nodes'
            f'  FROM task_nodes WHERE scenario_id != 0 GROUP BY task_id'
            f') tn_stats ON tn_stats.task_id = t.id '
            f'{where_clause} ORDER BY t.created_at DESC, t.id DESC LIMIT %s OFFSET %s',
            all_params,
        )
        tasks = [dict(row) for row in cursor.fetchall()]
        for t in tasks:
            total_n = t.pop('total_nodes') or 0
            done_n = t.pop('done_nodes') or 0
            t['progress'] = int(done_n / total_n * 100) if total_n > 0 else 0
        conn.close()

        total_pages = (total + per_page - 1) // per_page
        return tasks, total, total_pages