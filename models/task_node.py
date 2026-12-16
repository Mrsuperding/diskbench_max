# -*- coding: utf-8 -*-
"""
任务节点执行单元模型

一个 task_node = 一个节点 + 一个设备 + 一个场景 = 最小执行单元。
参照 diskbench_pro 的 task_nodes 设计：自带 status/指标/IO 参数。

旧模型中 sub_tasks 的全部功能已合并到此表。
"""
from .database import get_db_connection


class TaskNodeModel:

    # ---------- 查询 ----------

    @staticmethod
    def get_by_task_id(task_id):
        """获取任务的所有执行单元（带节点+设备+场景信息）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT tn.*,
                   COALESCE(NULLIF(tn.effective_runtime, 0), NULLIF(tn.runtime, 0), s.runtime) AS display_runtime,
                   COALESCE(NULLIF(tn.devices, ''), nd.device_path) AS device,
                   nd.device_path,
                   s.name as scenario_name, s.description as scenario_description,
                   s.bs AS scenario_bs, s.rw AS scenario_rw, s.iodepth AS scenario_iodepth,
                   s.numjobs AS scenario_numjobs, s.runtime AS scenario_runtime,
                   s.extra_opts AS scenario_extra_opts, s.test_model AS scenario_test_model,
                   s.precondition AS scenario_precondition, s.precondition_bs AS scenario_precondition_bs,
                   s.precondition_passes AS scenario_precondition_passes,
                   s.warmup_rounds AS scenario_warmup_rounds,
                   s.rwmixread AS scenario_rwmixread,
                   s.think_time AS scenario_think_time,
                   s.data_consistency_check AS scenario_data_consistency_check,
                   nd.device_path,
                   n.name as node_name, n.host, n.port, n.username, n.password,
                   n.auth_type, n.key_file_path, n.key_passphrase,
                   n.need_ssh2nano, n.root_method, n.root_password,
                   n.jump_host_id
            FROM task_nodes tn
            LEFT JOIN scenarios s ON tn.scenario_id = s.id
            LEFT JOIN node_devices nd ON tn.device_id = nd.id
            LEFT JOIN nodes n ON tn.node_id = n.id
            WHERE tn.task_id = %s
            ORDER BY tn.exec_order, tn.id
        ''', (task_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_exec_rows_by_task_id(task_id):
        """获取任务的执行行（仅 scenario_id!=0，排除注册行）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT tn.*,
                   COALESCE(NULLIF(tn.effective_runtime, 0), NULLIF(tn.runtime, 0), s.runtime) AS display_runtime,
                   COALESCE(NULLIF(tn.devices, ''), nd.device_path) AS device,
                   nd.device_path,
                   s.name as scenario_name, s.description as scenario_description,
                   s.bs AS scenario_bs, s.rw AS scenario_rw, s.iodepth AS scenario_iodepth,
                   s.numjobs AS scenario_numjobs, s.runtime AS scenario_runtime,
                   s.extra_opts AS scenario_extra_opts, s.test_model AS scenario_test_model,
                   s.precondition AS scenario_precondition, s.precondition_bs AS scenario_precondition_bs,
                   s.precondition_passes AS scenario_precondition_passes,
                   s.warmup_rounds AS scenario_warmup_rounds,
                   s.rwmixread AS scenario_rwmixread,
                   s.think_time AS scenario_think_time,
                   s.data_consistency_check AS scenario_data_consistency_check,
                   nd.device_path,
                   n.name as node_name, n.host, n.port, n.username, n.password,
                   n.auth_type, n.key_file_path, n.key_passphrase,
                   n.need_ssh2nano, n.root_method, n.root_password,
                   n.jump_host_id
            FROM task_nodes tn
            LEFT JOIN scenarios s ON tn.scenario_id = s.id
            LEFT JOIN node_devices nd ON tn.device_id = nd.id
            LEFT JOIN nodes n ON tn.node_id = n.id
            WHERE tn.task_id = %s AND (tn.scenario_id != 0 OR tn.fio_bs != '')
            ORDER BY tn.exec_order, tn.id
        ''', (task_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_by_task_id_lite(task_id):
        """获取任务的所有执行单元（精简字段，用于前端展示）"""
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT tn.id, tn.status, tn.device_id, tn.scenario_id, tn.node_id, tn.exec_order,
                   tn.iops, tn.bw, tn.bw_read, tn.bw_write,
                   tn.iops_read, tn.iops_write, tn.read_lat, tn.write_lat,
                   tn.lat_avg, tn.lat_99, tn.lat_999, tn.lat_9999, tn.lat_max,
                   tn.started_at, tn.finished_at, tn.fio_exit_code, tn.error_msg,
                   tn.fio_bs, tn.fio_rw, tn.fio_iodepth, tn.numjobs, tn.rwmixread,
                   tn.runtime, tn.effective_runtime, tn.start_delay,
                   tn.size, tn.offset, tn.direct, tn.time_based, tn.extra_opts,
                   tn.data_quality_status, tn.data_quality_msg, tn.parser_version,
                   tn.fio_version, tn.fio_path,
                   COALESCE(NULLIF(tn.effective_runtime, 0), NULLIF(tn.runtime, 0), s.runtime) AS display_runtime,
                   COALESCE(NULLIF(tn.devices, ''), nd.device_path) AS device,
                   s.name as scenario_name,
                   s.iodepth AS scenario_iodepth,
                   s.numjobs AS scenario_numjobs,
                   nd.device_path,
                   n.name as node_name, n.host as node_host
            FROM task_nodes tn
            LEFT JOIN scenarios s ON tn.scenario_id = s.id
            LEFT JOIN node_devices nd ON tn.device_id = nd.id
            LEFT JOIN nodes n ON tn.node_id = n.id
            WHERE tn.task_id = %s AND (tn.scenario_id != 0 OR tn.fio_bs != '')
            ORDER BY tn.exec_order, tn.id
        ''', (task_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_by_id(task_node_id, task_id=None):
        conn = get_db_connection()
        if task_id:
            row = conn.execute(
                'SELECT * FROM task_nodes WHERE id=%s AND task_id=%s',
                (task_node_id, task_id)).fetchone()
        else:
            row = conn.execute(
                'SELECT * FROM task_nodes WHERE id=%s',
                (task_node_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    @staticmethod
    def get_status_by_id(task_node_id, task_id=None):
        conn = get_db_connection()
        if task_id:
            row = conn.execute(
                'SELECT status FROM task_nodes WHERE id=%s AND task_id=%s',
                (task_node_id, task_id)).fetchone()
        else:
            row = conn.execute(
                'SELECT status FROM task_nodes WHERE id=%s',
                (task_node_id,)).fetchone()
        conn.close()
        return row['status'] if row else None

    @staticmethod
    def get_by_task_id_and_statuses(task_id, statuses):
        if not statuses:
            return []
        conn = get_db_connection()
        placeholders = ','.join(['%s'] * len(statuses))
        rows = conn.execute(
            f'SELECT * FROM task_nodes WHERE task_id=%s AND status IN ({placeholders})',
            (task_id,) + tuple(statuses)).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @staticmethod
    def get_exec_orders(task_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT DISTINCT exec_order FROM task_nodes WHERE task_id = %s ORDER BY exec_order',
            (task_id,))
        orders = [row['exec_order'] for row in cursor.fetchall()]
        conn.close()
        return orders

    @staticmethod
    def get_max_exec_order(task_id):
        conn = get_db_connection()
        row = conn.execute(
            'SELECT COALESCE(MAX(exec_order), -1) + 1 AS next_order FROM task_nodes WHERE task_id=%s',
            (task_id,)).fetchone()
        conn.close()
        return row['next_order'] if row else 0

    @staticmethod
    def get_running_conflicts(node_id, device, exclude_task_id):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT COALESCE(NULLIF(tn.devices, ''), nd.device_path) AS device, t.id as task_id, t.name as task_name, t.status,
                   t.started_at, n.host
            FROM task_nodes tn
            INNER JOIN tasks t ON t.id = tn.task_id
            INNER JOIN nodes n ON n.id = tn.node_id
            LEFT JOIN node_devices nd ON tn.device_id = nd.id
            WHERE tn.node_id = %s AND COALESCE(nd.device_path, tn.devices) = %s
            AND t.status IN ('running', 'checking', 'pending')
            AND t.id != %s
        ''', (node_id, device, exclude_task_id))
        rows = [dict(r) for r in cursor.fetchall()]
        conn.close()
        return rows

    @staticmethod
    def get_same_node_running(node_id, exclude_task_id, exclude_device=None):
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT COALESCE(NULLIF(tn.devices, ''), nd.device_path) AS device, t.id as task_id, t.name as task_name, t.status,
                   t.started_at, tn.runtime, n.host
            FROM task_nodes tn
            INNER JOIN tasks t ON t.id = tn.task_id
            INNER JOIN nodes n ON n.id = tn.node_id
            LEFT JOIN node_devices nd ON tn.device_id = nd.id
            WHERE tn.node_id = %s AND t.status IN ('running', 'checking', 'pending')
            AND t.id != %s
        ''', (node_id, exclude_task_id))
        rows = [dict(r) for r in cursor.fetchall()]
        if exclude_device:
            rows = [r for r in rows if r['device'] != exclude_device]
        conn.close()
        return rows

    # ---------- 创建 ----------

    @staticmethod
    def create(task_id, scenario_id, node_id, device, exec_order=0, runtime=0,
               fio_bs='', fio_rw='', fio_iodepth=0, start_delay=0,
               numjobs=1, rwmixread=70, size='', offset='', direct=1,
               time_based=1, extra_opts='', start_delay_alt=None):
        """创建一个执行单元

        Args:
            device: 设备路径字符串（如 /dev/sdb），用于兼容旧调用方
                    内部尝试从 node_devices 表解析 device_id，失败则写入 devices 列
        """
        from models.node_device import NodeDeviceModel

        device_id = 0
        devices_str = ''
        if device:
            nd = NodeDeviceModel.get_by_node_and_path(node_id, device)
            if nd:
                device_id = nd['id']
            else:
                devices_str = device

        actual_start_delay = start_delay_alt if start_delay_alt is not None else start_delay
        conn = get_db_connection()
        cursor = conn.execute('''
            INSERT INTO task_nodes (
                task_id, node_id, devices, device_id, scenario_id,
                exec_order, runtime, start_delay,
                fio_bs, fio_rw, fio_iodepth, numjobs, rwmixread,
                size, offset, direct, time_based, extra_opts
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (task_id, node_id, devices_str, device_id, scenario_id,
              exec_order, runtime, actual_start_delay,
              fio_bs, fio_rw, fio_iodepth, numjobs, rwmixread,
              size, offset, direct, time_based, extra_opts))
        conn.commit()
        task_node_id = cursor.lastrowid
        conn.close()
        return task_node_id

    @staticmethod
    def bulk_create(rows):
        """批量创建执行单元

        Args:
            rows: list of dict，每个 dict 包含 create() 的参数
        Returns:
            list of int: 创建的 task_node_id 列表
        """
        from models.node_device import NodeDeviceModel
        if not rows:
            return []

        # 预加载所有涉及节点的设备映射（避免循环中逐个开 DB 连接）
        node_ids = set(r.get('node_id', 0) for r in rows)
        dev_map = {}
        if node_ids:
            conn_dev = get_db_connection()
            cursor_dev = conn_dev.cursor()
            placeholders = ','.join(['%s'] * len(node_ids))
            cursor_dev.execute(
                f'SELECT id, node_id, device_path FROM node_devices WHERE node_id IN ({placeholders})',
                tuple(node_ids))
            for row in cursor_dev.fetchall():
                dev_map[(row['node_id'], row['device_path'])] = row['id']
            conn_dev.close()

        prepared = []
        for r in rows:
            device = r.get('device', '')
            node_id = r.get('node_id', 0)
            device_id = 0
            devices_str = ''
            if device:
                device_id = dev_map.get((node_id, device), 0)
                if not device_id:
                    devices_str = device
            actual_start_delay = r.get('start_delay_alt') if r.get('start_delay_alt') is not None else r.get('start_delay', 0)
            prepared.append((
                r.get('task_id', 0), r.get('node_id', 0), devices_str, device_id,
                r.get('scenario_id', 0), r.get('exec_order', 0), r.get('runtime', 0),
                actual_start_delay,
                r.get('fio_bs', ''), r.get('fio_rw', ''), r.get('fio_iodepth', 0),
                r.get('numjobs', 1), r.get('rwmixread', 70),
                r.get('size', ''), r.get('offset', ''), r.get('direct', 1),
                r.get('time_based', 1), r.get('extra_opts', ''),
            ))

        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.executemany('''
                INSERT INTO task_nodes (
                    task_id, node_id, devices, device_id, scenario_id,
                    exec_order, runtime, start_delay,
                    fio_bs, fio_rw, fio_iodepth, numjobs, rwmixread,
                    size, offset, direct, time_based, extra_opts
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ''', prepared)
            conn.commit()
            first_id = cursor.lastrowid - len(prepared) + 1
            return list(range(first_id, first_id + len(prepared)))
        finally:
            conn.close()

    # ---------- 更新 ----------

    @staticmethod
    def update_status(task_node_id, status, **kwargs):
        conn = get_db_connection()
        fields = ['status = %s']
        values = [status]
        for key in ['iops', 'bw', 'lat_avg', 'lat_99', 'lat_999', 'lat_9999', 'lat_max',
                    'iops_read', 'iops_write', 'read_lat', 'write_lat',
                    'bw_read', 'bw_write', 'fio_version', 'fio_exit_code',
                    'started_at', 'finished_at', 'error_msg',
                    'effective_runtime', 'fio_path']:
            if key in kwargs:
                fields.append(f'{key} = %s')
                values.append(kwargs[key])
        values.append(task_node_id)
        conn.execute(f'UPDATE task_nodes SET {", ".join(fields)} WHERE id = %s', values)
        conn.commit()
        conn.close()

    @staticmethod
    def update_exit_code(task_node_id, exit_code):
        conn = get_db_connection()
        conn.execute('UPDATE task_nodes SET fio_exit_code = %s WHERE id = %s',
                     (exit_code, task_node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_effective_runtime(task_node_id, effective_runtime):
        conn = get_db_connection()
        conn.execute('UPDATE task_nodes SET effective_runtime = %s WHERE id = %s',
                     (effective_runtime, task_node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_quality_result(task_node_id, quality_status, quality_msg, parser_version=''):
        conn = get_db_connection()
        conn.execute('''UPDATE task_nodes
                        SET data_quality_status = %s, data_quality_msg = %s, parser_version = %s
                        WHERE id = %s''',
                     (quality_status, quality_msg, parser_version, task_node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_remote_cleanup(task_node_id, value):
        conn = get_db_connection()
        conn.execute('UPDATE task_nodes SET remote_cleanup = %s WHERE id = %s',
                     (value, task_node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_remote_debug_dir(task_node_id, dir_path):
        conn = get_db_connection()
        conn.execute('UPDATE task_nodes SET remote_debug_dir = %s WHERE id = %s',
                     (dir_path, task_node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def update_fields(task_node_id, **kwargs):
        allowed = {'exec_order', 'fio_bs', 'fio_rw', 'fio_iodepth', 'runtime',
                   'device_id', 'numjobs', 'size', 'offset', 'direct',
                   'time_based', 'rwmixread', 'extra_opts', 'start_delay',
                   'scenario_id', 'devices'}
        filtered = {k: v for k, v in kwargs.items() if k in allowed}
        if not filtered:
            return
        set_clause = ', '.join(f'{k} = %s' for k in filtered)
        values = list(filtered.values()) + [task_node_id]
        conn = get_db_connection()
        try:
            conn.execute(f'UPDATE task_nodes SET {set_clause} WHERE id=%s', values)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def update_devices(task_node_id, devices):
        conn = get_db_connection()
        try:
            conn.execute('UPDATE task_nodes SET devices=%s WHERE id=%s', (devices, task_node_id))
            conn.commit()
        finally:
            conn.close()

    # ---------- 删除 ----------

    @staticmethod
    def delete(task_node_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE sub_task_id IN '
                         '(SELECT old_sub_task_id FROM task_nodes WHERE id=%s)', (task_node_id,))
            conn.execute('DELETE FROM latency_samples WHERE task_node_id=%s', (task_node_id,))
            conn.execute('DELETE FROM task_nodes WHERE id=%s', (task_node_id,))
            conn.commit()
        finally:
            conn.close()

    # Alias — 4 call sites use delete_by_id (orchestrator, task_subtask, task_nodes)
    delete_by_id = delete

    @staticmethod
    def delete_by_task_id_and_scenario_id(task_id, scenario_id):
        """批量删除指定任务+场景的所有子任务（单次连接，单次 commit）"""
        conn = get_db_connection()
        try:
            rows = conn.execute(
                'SELECT id FROM task_nodes WHERE task_id=%s AND scenario_id=%s',
                (task_id, scenario_id)).fetchall()
            ids = [r['id'] for r in rows]
            if ids:
                placeholders = ','.join(['%s'] * len(ids))
                conn.execute(f'DELETE FROM latency_samples WHERE sub_task_id IN ({placeholders})', ids)
                conn.execute(f'DELETE FROM latency_samples WHERE task_node_id IN ({placeholders})', ids)
                conn.execute(f'DELETE FROM task_nodes WHERE id IN ({placeholders})', ids)
            conn.commit()
            return len(ids)
        finally:
            conn.close()

    @staticmethod
    def delete_by_task_id(task_id):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE task_id=%s', (task_id,))
            conn.execute('DELETE FROM iostat_samples WHERE task_id=%s', (task_id,))
            conn.execute('DELETE FROM task_nodes WHERE task_id=%s', (task_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def delete_by_task_id_and_node_id(task_id, node_id, exclude_id=None):
        """删除指定任务+节点的所有展开执行行（scenario_id!=0）
        
        删除注册行时同步清理该节点的执行行。exclude_id 排除已单独删除的注册行。
        """
        conn = get_db_connection()
        try:
            # 先找出要删除的执行行 ID，用于清理 latency_samples
            if exclude_id:
                rows = conn.execute(
                    'SELECT id FROM task_nodes WHERE task_id=%s AND node_id=%s AND scenario_id != 0 AND id != %s',
                    (task_id, node_id, exclude_id)).fetchall()
            else:
                rows = conn.execute(
                    'SELECT id FROM task_nodes WHERE task_id=%s AND node_id=%s AND scenario_id != 0',
                    (task_id, node_id)).fetchall()
            ids = [r['id'] for r in rows]
            if ids:
                placeholders = ','.join(['%s'] * len(ids))
                conn.execute(f'DELETE FROM latency_samples WHERE sub_task_id IN ({placeholders})', ids)
                conn.execute(f'DELETE FROM latency_samples WHERE task_node_id IN ({placeholders})', ids)
                conn.execute(f'DELETE FROM task_nodes WHERE id IN ({placeholders})', ids)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def abandon_by_task_id_and_scenario_id(task_id, scenario_id):
        """软删除：标记指定场景的所有执行行为 abandoned，保留性能数据

        与 delete_by_task_id_and_scenario_id 不同，不删除 latency_samples，
        旧性能数据保留可查。
        """
        conn = get_db_connection()
        try:
            conn.execute(
                'UPDATE task_nodes SET status = %s WHERE task_id = %s AND scenario_id = %s',
                ('abandoned', task_id, scenario_id))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def abandon_by_task_id_and_node_id(task_id, node_id, exclude_id=None):
        """软删除：标记指定任务+节点的所有执行行为 abandoned，保留性能数据
        """
        conn = get_db_connection()
        try:
            if exclude_id:
                conn.execute(
                    'UPDATE task_nodes SET status = %s WHERE task_id = %s AND node_id = %s AND scenario_id != 0 AND id != %s',
                    ('abandoned', task_id, node_id, exclude_id))
            else:
                conn.execute(
                    'UPDATE task_nodes SET status = %s WHERE task_id = %s AND node_id = %s AND scenario_id != 0',
                    ('abandoned', task_id, node_id))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def rerun_cleanup(task_id, task_node_id, device_path):
        conn = get_db_connection()
        try:
            conn.execute('DELETE FROM latency_samples WHERE task_id=%s AND task_node_id=%s',
                         (task_id, task_node_id))
            conn.execute('DELETE FROM results WHERE task_id=%s AND device=%s',
                         (task_id, device_path))
            conn.execute('''
                UPDATE task_nodes SET
                    fio_exit_code = -1, error_msg = NULL,
                    iops = NULL, iops_read = NULL, iops_write = NULL,
                    lat_avg = NULL, lat_99 = NULL, lat_999 = NULL, lat_9999 = NULL, lat_max = NULL,
                    read_lat = NULL, write_lat = NULL,
                    bw = NULL, bw_read = NULL, bw_write = NULL,
                    started_at = NULL, finished_at = NULL,
                    fio_version = NULL, parser_version = NULL,
                    effective_runtime = 0,
                    data_quality_status = 'not_checked', data_quality_msg = NULL,
                    ch_sync_status = 'pending', ch_row_count = 0,
                    remote_cleanup = 0, remote_debug_dir = NULL
                WHERE id = %s
            ''', (task_node_id,))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def clear_scenario_override(task_id, scenario_id):
        """清除指定场景下所有执行单元的 IO 参数覆盖值

        将 fio_bs/fio_rw/fio_iodepth 等字段设为 NULL，
        让 orchestrator 运行时回退读取 scenario_* 字段（JOIN scenarios 表得到）。

        必须用 NULL 而不是 ''/0（修复"场景编辑保存后再进入显示没变"）：
        状态接口 api_task_status 的回退是 COALESCE(tn.x, s.x)——只识别 NULL。
        清成 ''/0 时 COALESCE 取到空值不回退，编辑对话框回显的就是空/默认值，
        看起来"保存没生效"。

        runtime 单独保留（task_nodes.runtime 是执行参数，清 0 后前端显示 0
        会被误以为修改没生效；由调用方从 scenarios 同步）。
        """
        conn = get_db_connection()
        try:
            conn.execute('''
                UPDATE task_nodes SET
                    fio_bs = NULL, fio_rw = NULL, fio_iodepth = NULL,
                    numjobs = NULL, rwmixread = NULL, size = NULL, offset = NULL,
                    direct = NULL, time_based = NULL, extra_opts = NULL, start_delay = NULL
                WHERE task_id = %s AND scenario_id = %s
            ''', (task_id, scenario_id))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def reset_scenario_exec_rows(task_id, scenario_id):
        """重置指定场景下所有执行行的执行状态（保留性能数据）

        场景参数变更后调用：将 status 重置为 pending 以便重新执行，
        但保留 latency_samples 和汇总数据（iops/bw/lat 等），
        使用户在重新运行前仍能查看历史性能数据。
        重新运行时 FioV3Collector 会 DELETE + INSERT 覆盖旧数据。
        """
        conn = get_db_connection()
        try:
            # 只重置执行状态，不清空性能结果数据和 latency_samples
            conn.execute('''
                UPDATE task_nodes SET
                    status = 'pending',
                    fio_exit_code = -1, error_msg = NULL
                WHERE task_id = %s AND scenario_id = %s AND scenario_id != 0
            ''', (task_id, scenario_id))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def migrate_latency_samples(old_task_nodes, new_task_nodes):
        """将旧 task_nodes 的 latency_samples 迁移到新 task_nodes（按 bs+rw+iodepth+device 匹配）

        场景参数变更导致 combo_count 变化时，旧 task_nodes 被删除前调用此方法，
        将已完成的 latency_samples 数据迁移到匹配的新 task_nodes，避免数据丢失。
        """
        if not old_task_nodes or not new_task_nodes:
            return 0

        # 构建 old -> new 的映射：按 (bs, rw, iodepth, device) 匹配
        old_by_key = {}
        for tn in old_task_nodes:
            if tn.get('status') not in ('completed', 'stopped'):
                continue
            key = (tn.get('fio_bs'), tn.get('fio_rw'), tn.get('fio_iodepth'), tn.get('device'))
            old_by_key[key] = tn

        migrated = 0
        conn = get_db_connection()
        try:
            for new_tn in new_task_nodes:
                key = (new_tn.get('fio_bs'), new_tn.get('fio_rw'), new_tn.get('fio_iodepth'), new_tn.get('device'))
                old_tn = old_by_key.get(key)
                if not old_tn:
                    continue

                old_id = old_tn['id']
                new_id = new_tn['id']

                # 迁移 latency_samples
                cursor = conn.execute(
                    'UPDATE latency_samples SET task_node_id = %s WHERE task_node_id = %s',
                    (new_id, old_id)
                )
                if hasattr(cursor, 'rowcount'):
                    migrated += cursor.rowcount

                # 迁移汇总数据
                conn.execute('''
                    UPDATE task_nodes SET
                        status = %s,
                        started_at = %s, finished_at = %s,
                        fio_exit_code = %s,
                        iops = %s, iops_read = %s, iops_write = %s,
                        lat_avg = %s, lat_99 = %s, lat_999 = %s, lat_9999 = %s, lat_max = %s,
                        read_lat = %s, write_lat = %s,
                        bw = %s, bw_read = %s, bw_write = %s,
                        fio_version = %s, parser_version = %s,
                        effective_runtime = %s
                    WHERE id = %s
                ''', (
                    old_tn.get('status'), old_tn.get('started_at'), old_tn.get('finished_at'),
                    old_tn.get('fio_exit_code'),
                    old_tn.get('iops'), old_tn.get('iops_read'), old_tn.get('iops_write'),
                    old_tn.get('lat_avg'), old_tn.get('lat_99'), old_tn.get('lat_999'),
                    old_tn.get('lat_9999'), old_tn.get('lat_max'),
                    old_tn.get('read_lat'), old_tn.get('write_lat'),
                    old_tn.get('bw'), old_tn.get('bw_read'), old_tn.get('bw_write'),
                    old_tn.get('fio_version'), old_tn.get('parser_version'),
                    old_tn.get('effective_runtime'),
                    new_id
                ))
            conn.commit()
        finally:
            conn.close()
        return migrated

    @staticmethod
    def get_started_at(task_node_id):
        """获取执行单元的开始时间"""
        conn = get_db_connection()
        row = conn.execute('SELECT started_at FROM task_nodes WHERE id=%s', (task_node_id,)).fetchone()
        conn.close()
        return row['started_at'] if row else None

    @staticmethod
    def update_ch_sync(task_node_id, sync_status, row_count=None):
        """更新 ClickHouse 同步状态"""
        conn = get_db_connection()
        if row_count is not None:
            conn.execute('UPDATE task_nodes SET ch_sync_status = %s, ch_row_count = %s WHERE id = %s',
                         (sync_status, row_count, task_node_id))
        else:
            conn.execute('UPDATE task_nodes SET ch_sync_status = %s WHERE id = %s',
                         (sync_status, task_node_id))
        conn.commit()
        conn.close()

    @staticmethod
    def cancel_by_task_and_ids(task_id, ids):
        """取消指定 ID 列表中的 pending 执行单元"""
        if not ids:
            return
        placeholders = ','.join(['%s'] * len(ids))
        conn = get_db_connection()
        conn.execute(
            f"UPDATE task_nodes SET status = 'cancelled' WHERE task_id = %s AND id IN ({placeholders}) AND status = 'pending'",
            [task_id] + list(ids))
        conn.commit()
        conn.close()

    @staticmethod
    def cancel_running(task_id, now_str):
        """取消任务中所有运行中的执行单元"""
        conn = get_db_connection()
        conn.execute(
            "UPDATE task_nodes SET status = 'cancelled', finished_at = %s WHERE task_id = %s AND status IN ('pending', 'checking', 'running')",
            (now_str, task_id))
        conn.commit()
        conn.close()

    @staticmethod
    def reset_running_to_pending(task_id):
        """将 running/checking 的执行单元恢复为 pending"""
        conn = get_db_connection()
        conn.execute(
            "UPDATE task_nodes SET status = 'pending' WHERE task_id = %s AND status IN ('running', 'checking')",
            (task_id,))
        conn.commit()
        conn.close()

    @staticmethod
    def rerun_reset_all_by_task(task_id, conn=None):
        """重新运行时批量重置该任务下所有执行单元（scenario_id != 0）的状态和结果字段

        保留配置字段（fio_bs/fio_rw/fio_iodepth/runtime 等），仅重置运行结果字段。
        如果传入 conn，则在该连接上执行（由调用方控制事务），否则自建连接。
        """
        sql = '''
            UPDATE task_nodes SET
                status = 'pending',
                started_at = NULL, finished_at = NULL,
                fio_exit_code = -1, error_msg = NULL,
                iops = NULL, iops_read = NULL, iops_write = NULL,
                lat_avg = NULL, lat_99 = NULL, lat_999 = NULL, lat_9999 = NULL, lat_max = NULL,
                read_lat = NULL, write_lat = NULL,
                bw = NULL, bw_read = NULL, bw_write = NULL,
                fio_version = NULL, parser_version = NULL,
                effective_runtime = 0,
                data_quality_status = 'not_checked', data_quality_msg = NULL,
                ch_sync_status = 'pending', ch_row_count = 0,
                remote_cleanup = 0, remote_debug_dir = NULL
            WHERE task_id = %s AND scenario_id != 0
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
    def rerun_reset_by_ids(task_id, task_node_ids, conn=None):
        """继续运行时批量重置指定 ID 列表的执行单元

        如果传入 conn，则在该连接上执行（由调用方控制事务），否则自建连接。
        """
        if not task_node_ids:
            return
        placeholders = ','.join(['%s'] * len(task_node_ids))
        sql = f'''
            UPDATE task_nodes SET
                status = 'pending',
                started_at = NULL, finished_at = NULL,
                fio_exit_code = -1, error_msg = NULL,
                iops = NULL, iops_read = NULL, iops_write = NULL,
                lat_avg = NULL, lat_99 = NULL, lat_999 = NULL, lat_9999 = NULL, lat_max = NULL,
                read_lat = NULL, write_lat = NULL,
                bw = NULL, bw_read = NULL, bw_write = NULL,
                fio_version = NULL, parser_version = NULL,
                effective_runtime = 0,
                data_quality_status = 'not_checked', data_quality_msg = NULL,
                ch_sync_status = 'pending', ch_row_count = 0,
                remote_cleanup = 0, remote_debug_dir = NULL
            WHERE task_id = %s AND id IN ({placeholders})
        '''
        params = [task_id] + list(task_node_ids)
        if conn:
            conn.execute(sql, params)
        else:
            c = get_db_connection()
            try:
                c.execute(sql, params)
                c.commit()
            finally:
                c.close()

    # ---------- 兼容旧代码 ----------

    @staticmethod
    def exists(task_id, node_id):
        """检查节点是否已注册（只看 scenario_id=0 的注册行）"""
        conn = get_db_connection()
        row = conn.execute(
            'SELECT id FROM task_nodes WHERE task_id=%s AND node_id=%s AND scenario_id = 0',
            (task_id, node_id)).fetchone()
        conn.close()
        return dict(row) if row else None
