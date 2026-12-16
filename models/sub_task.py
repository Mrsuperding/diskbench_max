# -*- coding: utf-8 -*-
"""
子任务数据模型
"""
from .database import get_db_connection


class SubTaskModel:
    """子任务模型（支持多场景串行/并行执行）"""

    @staticmethod
    def create(task_id, scenario_id, node_id, device, exec_order=0, runtime=0,
               fio_bs='', fio_rw='', fio_iodepth=0, start_delay=0,
               numjobs=1, rwmixread=70, size='', offset='', direct=1, time_based=1, extra_opts=''):
        """创建子任务"""
        conn = get_db_connection()
        cursor = conn.execute('''
            INSERT INTO sub_tasks (task_id, scenario_id, node_id, device, exec_order, runtime, start_delay,
                                   fio_bs, fio_rw, fio_iodepth, numjobs, rwmixread, size, offset,
                                   direct, time_based, extra_opts)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (task_id, scenario_id, node_id, device, exec_order, runtime, start_delay,
              fio_bs, fio_rw, fio_iodepth, numjobs, rwmixread, size, offset,
              direct, time_based, extra_opts))
        conn.commit()
        sub_task_id = cursor.lastrowid
        conn.close()
        return sub_task_id

    LITE_FIELDS = """
        st.id, st.status, st.device, st.scenario_id, st.node_id, st.exec_order,
        st.iops, st.bw, st.bw_read, st.bw_write,
        st.iops_read, st.iops_write, st.read_lat, st.write_lat,
        st.lat_avg, st.lat_99, st.lat_999, st.lat_9999, st.lat_max,
        st.started_at, st.finished_at, st.fio_exit_code, st.error_msg,
        st.fio_bs, st.fio_rw, st.fio_iodepth, st.numjobs,
        st.runtime, st.effective_runtime,
        st.data_quality_status, st.data_quality_msg, st.parser_version,
        st.fio_version, st.fio_path,
        COALESCE(NULLIF(st.effective_runtime, 0), NULLIF(st.runtime, 0), s.runtime) AS display_runtime,
        s.name as scenario_name,
        s.iodepth AS scenario_iodepth,
        s.numjobs AS scenario_numjobs,
        s.rwmixread AS rwmixread,
        n.name as node_name, n.host as node_host
    """

    @staticmethod
    def get_by_task_id(task_id):
        """获取任务的所有子任务（带场景和节点信息，含 SSH 凭证——仅供执行侧使用）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT st.*,
                   COALESCE(NULLIF(st.effective_runtime, 0), NULLIF(st.runtime, 0), s.runtime) AS display_runtime,
                   s.name as scenario_name, s.description as scenario_description,
                   s.bs AS scenario_bs, s.rw AS scenario_rw, s.iodepth AS scenario_iodepth,
                   s.numjobs AS scenario_numjobs, s.runtime AS scenario_runtime,
                   s.extra_opts AS scenario_extra_opts, s.test_model AS scenario_test_model,
                   s.precondition AS scenario_precondition, s.precondition_bs AS scenario_precondition_bs,
                   s.precondition_passes AS scenario_precondition_passes,
                    s.warmup_rounds AS scenario_warmup_rounds,
                    s.rwmixread AS scenario_rwmixread,
                    s.think_time AS scenario_think_time,
                   n.name as node_name, n.host, n.port, n.username, n.password,
                   n.auth_type, n.key_file_path, n.key_passphrase,
                   n.need_ssh2nano, n.root_method, n.root_password,
                   n.jump_host_id
            FROM sub_tasks st
            LEFT JOIN scenarios s ON st.scenario_id = s.id
            LEFT JOIN nodes n ON st.node_id = n.id
            WHERE st.task_id = %s
            ORDER BY st.exec_order, st.id
        ''', (task_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_by_task_id_lite(task_id):
        """获取任务的所有子任务（精简字段，仅供展示侧使用——不含 SSH 凭证，体积减少 60%+）
        
        1331 个 subtask 时：全量 ~1400KB，精简 ~500KB
        """
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT {SubTaskModel.LITE_FIELDS}
            FROM sub_tasks st
            LEFT JOIN scenarios s ON st.scenario_id = s.id
            LEFT JOIN nodes n ON st.node_id = n.id
            WHERE st.task_id = %s
            ORDER BY st.exec_order, st.id
        ''', (task_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def update_status(sub_task_id, status, **kwargs):
        """更新子任务状态和结果"""
        conn = get_db_connection()
        fields = ['status = %s']
        values = [status]
        for key in ['iops', 'bw', 'lat_avg', 'lat_99', 'lat_999', 'lat_9999', 'lat_max',
                    'iops_read', 'iops_write', 'read_lat', 'write_lat',
                    'bw_read', 'bw_write', 'fio_version', 'fio_exit_code',
                    'fio_output', 'started_at', 'finished_at', 'error_msg']:
            if key in kwargs:
                fields.append(f'{key} = %s')
                values.append(kwargs[key])
        values.append(sub_task_id)
        conn.execute(f'UPDATE sub_tasks SET {", ".join(fields)} WHERE id = %s', values)
        conn.commit()
        conn.close()

    @staticmethod
    def update_exit_code(sub_task_id, exit_code):
        """更新子任务的FIO退出码"""
        conn = get_db_connection()
        conn.execute('UPDATE sub_tasks SET fio_exit_code = %s WHERE id = %s',
                    (exit_code, sub_task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_effective_runtime(sub_task_id, effective_runtime):
        """更新子任务的有效runtime（下发给FIO的实际秒数）"""
        conn = get_db_connection()
        conn.execute('UPDATE sub_tasks SET effective_runtime = %s WHERE id = %s',
                    (effective_runtime, sub_task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_quality_result(sub_task_id, quality_status, quality_msg, parser_version='latency_delta_v2'):
        """更新子任务的数据质量检查结果"""
        conn = get_db_connection()
        conn.execute('''UPDATE sub_tasks
                        SET data_quality_status = %s, data_quality_msg = %s, parser_version = %s
                        WHERE id = %s''',
                    (quality_status, quality_msg, parser_version, sub_task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_remote_cleanup(sub_task_id, value):
        """更新子任务的远端清理标记"""
        conn = get_db_connection()
        conn.execute('UPDATE sub_tasks SET remote_cleanup = %s WHERE id = %s',
                    (value, sub_task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_remote_debug_dir(sub_task_id, dir_path):
        """更新子任务的远端调试目录路径"""
        conn = get_db_connection()
        conn.execute('UPDATE sub_tasks SET remote_debug_dir = %s WHERE id = %s',
                    (dir_path, sub_task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def get_by_id(sub_task_id):
        """获取单个子任务"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM sub_tasks WHERE id = %s', (sub_task_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def delete_by_task_id(task_id):
        """删除任务的所有子任务及其关联数据"""
        conn = get_db_connection()
        # 先删除子任务关联的采样点
        conn.execute('''DELETE FROM latency_samples
                        WHERE sub_task_id IN
                        (SELECT id FROM sub_tasks WHERE task_id = %s)''', (task_id,))
        conn.execute('DELETE FROM sub_tasks WHERE task_id = %s', (task_id,))
        conn.commit()
        conn.close()

    @staticmethod
    def get_exec_orders(task_id):
        """获取任务的所有执行组号（去重排序）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT DISTINCT exec_order FROM sub_tasks WHERE task_id = %s ORDER BY exec_order', (task_id,))
        orders = [row['exec_order'] for row in cursor.fetchall()]
        conn.close()
        return orders

    @staticmethod
    def get_running_conflicts(node_id, device, exclude_task_id):
        """查找同节点+同设备的正在运行的子任务"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT st.device, t.id as task_id, t.name as task_name, t.status,
                   s.runtime, t.started_at, n.host
            FROM sub_tasks st
            INNER JOIN tasks t ON t.id = st.task_id
            LEFT JOIN scenarios s ON s.id = st.scenario_id
            INNER JOIN nodes n ON n.id = st.node_id
            WHERE n.host = (SELECT host FROM nodes WHERE id = %s)
            AND t.status IN ('running', 'checking', 'pending')
            AND t.id != %s
            AND st.device = %s
        ''', (node_id, exclude_task_id, device))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_same_node_running(node_id, exclude_task_id, exclude_device=None):
        """查找同节点上正在运行的其他子任务（可指定排除特定设备）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        if exclude_device:
            cursor.execute('''
                SELECT st.device, t.id as task_id, t.name as task_name, t.status,
                       s.runtime, t.started_at, n.host
                FROM sub_tasks st
                INNER JOIN tasks t ON t.id = st.task_id
                LEFT JOIN scenarios s ON s.id = st.scenario_id
                INNER JOIN nodes n ON n.id = st.node_id
                WHERE n.host = (SELECT host FROM nodes WHERE id = %s)
                AND t.status IN ('running', 'checking', 'pending')
                AND t.id != %s
                AND st.device != %s
            ''', (node_id, exclude_task_id, exclude_device))
        else:
            cursor.execute('''
                SELECT st.device, t.id as task_id, t.name as task_name, t.status,
                       s.runtime, t.started_at, n.host
                FROM sub_tasks st
                INNER JOIN tasks t ON t.id = st.task_id
                LEFT JOIN scenarios s ON s.id = st.scenario_id
                INNER JOIN nodes n ON n.id = st.node_id
                WHERE n.host = (SELECT host FROM nodes WHERE id = %s)
                AND t.status IN ('running', 'checking', 'pending')
                AND t.id != %s
            ''', (node_id, exclude_task_id))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def delete_by_id(sub_task_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE sub_task_id=%s', (sub_task_id,))
            conn.execute('DELETE FROM sub_tasks WHERE id=%s', (sub_task_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def get_max_exec_order(task_id):
        conn = get_db_connection()
        row = conn.execute(
            'SELECT COALESCE(MAX(exec_order), -1) + 1 AS next_order FROM sub_tasks WHERE task_id=%s',
            (task_id,),
        ).fetchone()
        conn.close()
        return row['next_order'] if row else 0

    @staticmethod
    def get_status_by_id(sub_task_id, task_id=None):
        conn = get_db_connection()
        if task_id:
            row = conn.execute(
                'SELECT status FROM sub_tasks WHERE id=%s AND task_id=%s',
                (sub_task_id, task_id),
            ).fetchone()
        else:
            row = conn.execute(
                'SELECT status FROM sub_tasks WHERE id=%s',
                (sub_task_id,),
            ).fetchone()
        conn.close()
        return row['status'] if row else None

    @staticmethod
    def get_by_task_id_and_statuses(task_id, statuses):
        if not statuses:
            return []
        conn = get_db_connection()
        placeholders = ','.join(['%s'] * len(statuses))
        rows = conn.execute(
            f'SELECT * FROM sub_tasks WHERE task_id=%s AND status IN ({placeholders})',
            (task_id,) + tuple(statuses),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def update_fields(sub_task_id, **kwargs):
        allowed = {'exec_order', 'fio_bs', 'fio_rw', 'fio_iodepth', 'runtime', 'device',
                   'numjobs', 'size', 'offset', 'direct', 'time_based', 'rwmixread',
                   'extra_opts', 'start_delay'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = %s' for k in filtered)
        values = list(filtered.values()) + [sub_task_id]
        conn = get_db_connection()
        try:
            conn.execute(f'UPDATE sub_tasks SET {set_clause} WHERE id=%s', values)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def rerun_cleanup(task_id, sub_task_id, device):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE task_id=%s AND sub_task_id=%s',
                         (task_id, sub_task_id))
            conn.execute('DELETE FROM results WHERE task_id=%s AND device=%s',
                         (task_id, device))
            conn.commit()
        finally:
            conn.close()
