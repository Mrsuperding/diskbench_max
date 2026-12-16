# -*- coding: utf-8 -*-
"""图表和监控数据路由"""
import math
from flask import jsonify, request
from models import get_db_connection
from models.task_node import TaskNodeModel
from services.ssh.service import SSHService
from services.analytics.clickhouse_client import get_clickhouse_client
from services.monitoring.device_lock import get_device_lock_manager
from services.task_engine.orchestrator import TaskEngine
from services.fio.config import IOSTAT_INTERVAL
import config
from . import tasks_bp


def _downsample(rows, max_points):
    """时间窗口降采样：avg用于IOPS/BW/lat_avg，max用于P99/P999/P9999/lat_max"""
    if not rows or len(rows) <= max_points:
        return rows

    step = math.ceil(len(rows) / max_points)
    result = []
    for i in range(0, len(rows), step):
        result.append(rows[i])

    if result[-1] != rows[-1]:
        result.append(rows[-1])

    if len(result) > max_points:
        result = result[:max_points-1] + [result[-1]]

    return result


def _calc_resolution(total, resolution, time_span=None):
    """根据数据总量自动计算合适的分辨率

    优先级：显式 resolution > 时间跨度 > 记录总数。
    当用户放大（有 time_span）时，按时间跨度计算，避免多子任务膨胀 total 导致分辨率过高。
    """
    if resolution > 0:
        return resolution
    if time_span is not None and time_span > 0:
        if time_span <= 3600:
            return 1
        elif time_span <= 7200:
            return 5
        elif time_span <= 21600:
            return 30
        else:
            return 300
    if total <= 3600:
        return 1
    elif total <= 7200:
        return 5
    elif total <= 21600:
        return 30
    else:
        return 300


def _fetch_iostat_for_merge(cursor, task_id, sub_task_id=None, sub_task_ids=None,
                             resolution=1, time_clause='', time_params=None,
                             device_name=None):
    """从 iostat_samples 查询 IOPS/BW 数据，按 second 直接映射（不做 timestamp 对齐）。

    新方案：iostat 和 latency_samples 各自维护独立的 second 时间轴，
    不再做 timestamp 对齐。iostat 的 second 已经通过 wallclock_to_relative_second
    统一到"相对测试开始的整数秒"，与 FIO 的 second 在同一时间轴上。

    Args:
        device_name: 当 task_node_id 无法关联时，按设备名过滤 iostat 数据

    Returns:
        当 sub_task_id 不为 None（单子任务）：{second: iostat_dict}
        当 sub_task_ids 不为 None（多子任务）：{(sub_task_id, second): iostat_dict}
        当两者都为 None（整个 task）：{second: iostat_dict}
        如果 iostat 无数据则返回空 dict。
    """
    time_params = list(time_params) if time_params else []
    multi_sub = sub_task_ids is not None and len(sub_task_ids) > 0

    # 确定 iostat 查询的 id 列：优先 task_node_id，fallback sub_task_id
    if sub_task_id is not None:
        cursor.execute(
            'SELECT COUNT(*) as cnt FROM iostat_samples '
            'WHERE task_id = ? AND task_node_id = ?',
            (task_id, sub_task_id))
        io_count = cursor.fetchone()['cnt']
        if io_count > 0:
            io_id_col = 'task_node_id'
            io_id_val = sub_task_id
        else:
            cursor.execute(
                'SELECT COUNT(*) as cnt FROM iostat_samples '
                'WHERE task_id = ? AND sub_task_id = ?',
                (task_id, sub_task_id))
            io_count = cursor.fetchone()['cnt']
            io_id_col = 'sub_task_id'
            io_id_val = sub_task_id

        if io_count == 0:
            return {}

        dev_clause = ' AND device = ?' if device_name else ''
        dev_params = [device_name] if device_name else []
        if resolution > 1:
            sql = (
                'SELECT MIN(FLOOR(second / ?) * ?) as second,'
                ' AVG(tps) as tps, AVG(r_iops) as r_iops, AVG(w_iops) as w_iops,'
                ' AVG(r_bw_kbs) as r_bw_kbs, AVG(w_bw_kbs) as w_bw_kbs, is_valid'
                ' FROM iostat_samples'
                ' WHERE task_id = ? AND %s = ?%s%s'
                ' GROUP BY FLOOR(second / ?), is_valid' % (io_id_col, time_clause, dev_clause))
            params = [resolution, resolution, task_id, io_id_val] + time_params + dev_params + [resolution]
        else:
            sql = (
                'SELECT second, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, is_valid'
                ' FROM iostat_samples'
                ' WHERE task_id = ? AND %s = ?%s%s'
                ' ORDER BY second' % (io_id_col, time_clause, dev_clause))
            params = [task_id, io_id_val] + time_params + dev_params

    elif multi_sub:
        placeholders = ','.join(['?'] * len(sub_task_ids))
        cursor.execute(
            'SELECT COUNT(*) as cnt FROM iostat_samples '
            'WHERE task_id = ? AND task_node_id IN (%s)' % placeholders,
            [task_id] + list(sub_task_ids))
        io_count = cursor.fetchone()['cnt']
        if io_count > 0:
            io_id_col = 'task_node_id'
        else:
            cursor.execute(
                'SELECT COUNT(*) as cnt FROM iostat_samples '
                'WHERE task_id = ? AND sub_task_id IN (%s)' % placeholders,
                [task_id] + list(sub_task_ids))
            io_count = cursor.fetchone()['cnt']
            io_id_col = 'sub_task_id'

        if io_count == 0:
            return {}

        if resolution > 1:
            sql = (
                'SELECT %s as sub_task_id, MIN(FLOOR(second / ?) * ?) as second,'
                ' AVG(tps) as tps, AVG(r_iops) as r_iops, AVG(w_iops) as w_iops,'
                ' AVG(r_bw_kbs) as r_bw_kbs, AVG(w_bw_kbs) as w_bw_kbs, is_valid'
                ' FROM iostat_samples'
                ' WHERE task_id = ? AND %s IN (%s)%s'
                ' GROUP BY %s, FLOOR(second / ?), is_valid' % (io_id_col, io_id_col, placeholders, time_clause, io_id_col))
            params = [resolution, resolution, task_id] + list(sub_task_ids) + time_params + [resolution]
        else:
            sql = (
                'SELECT second, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, is_valid, %s as sub_task_id'
                ' FROM iostat_samples'
                ' WHERE task_id = ? AND %s IN (%s)%s'
                ' ORDER BY second' % (io_id_col, io_id_col, placeholders, time_clause))
            params = [task_id] + list(sub_task_ids) + time_params

    else:
        cursor.execute(
            'SELECT COUNT(*) as cnt FROM iostat_samples WHERE task_id = ?',
            (task_id,))
        io_count = cursor.fetchone()['cnt']
        if io_count == 0:
            return {}

        if resolution > 1:
            sql = (
                'SELECT MIN(FLOOR(second / ?) * ?) as second,'
                ' AVG(tps) as tps, AVG(r_iops) as r_iops, AVG(w_iops) as w_iops,'
                ' AVG(r_bw_kbs) as r_bw_kbs, AVG(w_bw_kbs) as w_bw_kbs, is_valid'
                ' FROM iostat_samples'
                ' WHERE task_id = ?%s'
                ' GROUP BY FLOOR(second / ?), is_valid' % time_clause)
            params = [resolution, resolution, task_id] + time_params + [resolution]
        else:
            sql = (
                'SELECT second, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, is_valid'
                ' FROM iostat_samples'
                ' WHERE task_id = ?%s'
                ' ORDER BY second' % time_clause)
            params = [task_id] + time_params

    cursor.execute(sql, params)
    io_rows = [dict(r) for r in cursor.fetchall()]

    if not io_rows:
        return {}

    # 直接按 second 构建 映射（不做 timestamp 对齐）
    result = {}
    for r in io_rows:
        sec = r.get('second')
        if sec is None:
            continue
        # 用 is_valid 标记判断，不用数值本身
        is_valid = r.get('is_valid')
        if is_valid is not None and int(is_valid) == 0:
            continue
        # fallback: 旧数据没有 is_valid 列
        r_iops = r.get('r_iops') or 0
        w_iops = r.get('w_iops') or 0
        tps_val = r.get('tps') or 0
        raw_iops = tps_val if tps_val > 0 else (r_iops + w_iops)
        if raw_iops == 0 and (r.get('r_bw_kbs') or 0) == 0 and (r.get('w_bw_kbs') or 0) == 0:
            continue
        r_bw = r.get('r_bw_kbs') or 0
        w_bw = r.get('w_bw_kbs') or 0
        io_data = {
            'iops': tps_val if tps_val > 0 else (r_iops + w_iops),
            'iops_read': r_iops,
            'iops_write': w_iops,
            'bw': (r_bw + w_bw) / 1024,
            'bw_read': r_bw / 1024,
            'bw_write': w_bw / 1024,
            'is_valid': True,
        }
        if multi_sub:
            sub_id = r.get('sub_task_id')
            result[(sub_id, sec)] = io_data
        else:
            result[sec] = io_data

    return result


def _merge_iostat_into_rows(rows, iostat_map, multi_sub=False):
    """将 iostat 数据合并到 latency_samples 行中。

    策略：iostat 作为 IOPS/BW 的主数据源（OS 层真实值），覆盖 FIO status-interval JSON。
    - 用 is_valid 标记判断数据有效性，不用数值本身
    - iostat is_valid=True → 覆盖（OS 层真实值优先于 FIO JSON）
    - iostat is_valid=False 或无数据 → 保留 latency_samples 原值（fallback）

    Args:
        rows: latency_samples 查询结果列表（dict 列表）
        iostat_map: _fetch_iostat_for_merge 返回的映射
        multi_sub: 是否多子任务模式（key 为 (sub_task_id, second) 元组）
    """
    if not iostat_map:
        return rows

    for row in rows:
        sec = row.get('second')
        if sec is None:
            continue

        if multi_sub:
            key = (row.get('sub_task_id'), sec)
        else:
            key = sec
        if key in iostat_map:
            io = iostat_map[key]
            # 用 is_valid 标记判断，不用数值本身
            if not io.get('is_valid', False):
                continue
            # iostat 有效数据 → 覆盖（OS 层真实值优先于 FIO JSON）
            row['iops'] = io['iops']
            row['iops_read'] = io['iops_read']
            row['iops_write'] = io['iops_write']
            row['bw'] = io['bw']
            row['bw_read'] = io['bw_read']
            row['bw_write'] = io['bw_write']
    return rows


@tasks_bp.route('/api/tasks/<int:task_id>/status', endpoint='api_task_status')
def api_task_status(task_id):
    """轻量级任务状态查询（供前端轮询）
    ?lite=1 只返回状态/进度/日志，不返回 subtasks（轮询用）
    """
    lite = request.args.get('lite', '0') == '1'
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute("""SELECT id, name, status, started_at, finished_at, created_at,
                     total_iops, error_msg, RIGHT(progress_log, 10000) as progress_log,
                     workspace_id, scheduled_at
                     FROM tasks WHERE id=?""", (task_id,))
        task = c.fetchone()
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404

        log_text = task['progress_log'] or ''
        recent_logs = log_text.strip().split('\n')[-10:] if log_text else []

        result = {
            'success': True,
            'task_id': task_id,
            'name': task['name'],
            'status': task['status'],
            'started_at': task['started_at'],
            'finished_at': task['finished_at'],
            'created_at': task['created_at'],
            'total_iops': task['total_iops'],
            'error_msg': task['error_msg'],
            'recent_logs': recent_logs,
            'workspace_id': task['workspace_id'],
            'scheduled_at': task['scheduled_at'],
        }

        if not lite:
            c.execute("""SELECT tn.id, tn.status, COALESCE(nd.device_path, tn.devices) AS device, s.name as scenario_name,
                         tn.iops, tn.bw, tn.bw_read, tn.bw_write,
                         tn.lat_avg, tn.lat_99, tn.lat_999, tn.lat_9999, tn.lat_max,
                         tn.started_at, tn.finished_at,
                         tn.fio_bs, tn.fio_rw, tn.fio_iodepth, tn.runtime, tn.exec_order,
                         tn.scenario_id, tn.node_id,
                         CASE WHEN tn.fio_bs IS NOT NULL AND tn.fio_bs != '' THEN tn.fio_bs ELSE s.bs END as bs,
                         CASE WHEN tn.fio_rw IS NOT NULL AND tn.fio_rw != '' THEN tn.fio_rw ELSE s.rw END as rw,
                         CASE WHEN tn.fio_iodepth IS NOT NULL AND tn.fio_iodepth > 0 THEN tn.fio_iodepth ELSE s.iodepth END as iodepth,
                         CASE WHEN tn.numjobs IS NOT NULL AND tn.numjobs > 0 THEN tn.numjobs ELSE COALESCE(s.numjobs, 1) END as numjobs,
                         CASE WHEN tn.rwmixread IS NOT NULL AND tn.rwmixread > 0 THEN tn.rwmixread ELSE COALESCE(s.rwmixread, 70) END as rwmixread,
                         CASE WHEN tn.size IS NOT NULL AND tn.size != '' THEN tn.size ELSE COALESCE(s.size, '') END as size,
                         CASE WHEN tn.offset IS NOT NULL AND tn.offset != '' THEN tn.offset ELSE COALESCE(s.offset, '') END as offset,
                         COALESCE(tn.direct, s.direct, 1) as direct,
                         COALESCE(tn.time_based, s.time_based, 1) as time_based,
                         CASE WHEN tn.extra_opts IS NOT NULL AND tn.extra_opts != '' THEN tn.extra_opts ELSE COALESCE(s.extra_opts, '') END as extra_opts,
                         CASE WHEN tn.start_delay IS NOT NULL AND tn.start_delay > 0 THEN tn.start_delay ELSE COALESCE(s.ramp_time, 0) END as start_delay,
                         n.name as node_name, n.host as node_host
                         FROM task_nodes tn
                         LEFT JOIN scenarios s ON tn.scenario_id = s.id
                         LEFT JOIN node_devices nd ON tn.device_id = nd.id
                         LEFT JOIN nodes n ON tn.node_id = n.id
                         WHERE tn.task_id=? AND (tn.scenario_id != 0 OR tn.fio_bs != '')
                         ORDER BY tn.exec_order, tn.id""", (task_id,))
            subtasks = [dict(r) for r in c.fetchall()]
            total = len(subtasks)
            terminal = ('completed', 'failed', 'cancelled', 'stopped', 'partial_failed', 'timeout', 'collect_failed', 'abandoned')
            completed = sum(1 for s in subtasks if s['status'] in terminal)
            result['subtasks'] = subtasks
            result['progress'] = int(completed / total * 100) if total > 0 else 0
        else:
            # Lite mode: only count progress, skip subtask details
            c.execute("""SELECT COUNT(*) as total,
                         SUM(CASE WHEN status IN ('completed','failed','cancelled','stopped','partial_failed','timeout','collect_failed','abandoned') THEN 1 ELSE 0 END) as done
                         FROM task_nodes WHERE task_id=? AND (scenario_id != 0 OR fio_bs != '')""", (task_id,))
            row = c.fetchone()
            total = row['total'] or 0
            done = row['done'] or 0
            result['progress'] = int(done / total * 100) if total > 0 else 0

        return jsonify(result)
    finally:
        conn.close()


@tasks_bp.route('/api/tasks/<int:task_id>/logs', endpoint='api_task_logs')
def api_task_logs(task_id):
    """获取任务完整执行日志（平台级 + 子任务级）"""
    conn = get_db_connection()
    c = conn.cursor()
    try:
        c.execute("""SELECT RIGHT(progress_log, 50000) as progress_log, error_msg, status, started_at, finished_at
                     FROM tasks WHERE id=?""", (task_id,))
        task = c.fetchone()
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404

        progress_log = task['progress_log'] or ''
        task_logs = [line for line in progress_log.strip().split('\n') if line] if progress_log else []

        c.execute("""SELECT tn.id, tn.status, COALESCE(nd.device_path, tn.devices) AS device,
                     tn.fio_exit_code, tn.started_at, tn.finished_at,
                     tn.data_quality_status, tn.data_quality_msg,
                     s.name as scenario_name, n.name as node_name, n.host as node_host
                     FROM task_nodes tn
                     LEFT JOIN scenarios s ON tn.scenario_id = s.id
                     LEFT JOIN node_devices nd ON tn.device_id = nd.id
                     LEFT JOIN nodes n ON tn.node_id = n.id
                     WHERE tn.task_id=?
                     ORDER BY tn.exec_order, tn.id""", (task_id,))
        subtask_logs = []
        for row in c.fetchall():
            r = dict(row)
            subtask_logs.append({
                'id': r['id'],
                'scenario_name': r['scenario_name'] or '',
                'node_name': r['node_name'] or r['node_host'] or '',
                'device': r['device'] or '',
                'status': r['status'],
                'fio_exit_code': r['fio_exit_code'],
                'started_at': r['started_at'] or '',
                'finished_at': r['finished_at'] or '',
                'data_quality_status': r['data_quality_status'] or 'not_checked',
                'data_quality_msg': r['data_quality_msg'] or '',
            })

        return jsonify({
            'success': True,
            'task_id': task_id,
            'task_status': task['status'],
            'task_error_msg': task['error_msg'] or '',
            'task_started_at': task['started_at'] or '',
            'task_finished_at': task['finished_at'] or '',
            'progress_log': task_logs,
            'subtask_logs': subtask_logs,
        })
    finally:
        conn.close()


@tasks_bp.route('/api/tasks/<int:task_id>/latency_data', endpoint='api_latency_data')
def api_latency_data(task_id):
    """获取秒级延迟数据，供图表使用（支持按子任务筛选和降采样）"""
        # Check task existence first to avoid unnecessary ClickHouse connections
    conn = get_db_connection()
    task = conn.execute('SELECT id FROM tasks WHERE id = %s', (task_id,)).fetchone()
    conn.close()
    if not task:
        return jsonify({'success': False, 'message': '任务不存在'}), 404
    sub_task_id = request.args.get('sub_task_id', None, type=int)
    sub_task_ids_str = request.args.get('sub_task_ids', None, type=str)
    sub_task_ids = None
    if sub_task_ids_str:
        try:
            sub_task_ids = [int(x) for x in sub_task_ids_str.split(',') if x.strip()]
        except (ValueError, TypeError):
            sub_task_ids = None
    max_points = request.args.get('max_points', 2000, type=int)
    resolution = request.args.get('resolution', 0, type=int)
    start_second = request.args.get('start_second', None, type=int)
    end_second = request.args.get('end_second', None, type=int)
    per_device = request.args.get('per_device', '0') in ('1', 'true')
    if start_second is not None and start_second < 0:
        start_second = None
    if end_second is not None and end_second < 0:
        end_second = None
    if start_second is not None and end_second is not None and start_second >= end_second:
        start_second = None
        end_second = None
    time_clause = ''
    time_params = []
    if start_second is not None and end_second is not None:
        time_clause = ' AND second >= ? AND second <= ?'
        time_params = [start_second, end_second]
    elif start_second is not None:
        time_clause = ' AND second >= ?'
        time_params = [start_second]
    elif end_second is not None:
        time_clause = ' AND second <= ?'
        time_params = [end_second]

    # ClickHouse 读取路径（失败时 fallback 到 MySQL）
    if config.STORAGE_BACKEND == 'clickhouse':
        try:
            ch_client = get_clickhouse_client()
            if ch_client is None:
                raise RuntimeError("ClickHouse client unavailable (clickhouse_connect not installed or sqlite mode)")
            ch_client._ensure_tunnel()

            ch_time_clause = ''
            ch_params = {'task_id': task_id, 'sub_task_id': sub_task_id or 0}
            if start_second is not None:
                ch_time_clause += ' AND second >= {start_second:UInt32}'
                ch_params['start_second'] = start_second
            if end_second is not None:
                ch_time_clause += ' AND second <= {end_second:UInt32}'
                ch_params['end_second'] = end_second

            if sub_task_id:
                count_sql = f"SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id = {{task_id:UInt32}} AND sub_task_id = {{sub_task_id:UInt32}}{ch_time_clause}"
            else:
                count_sql = f"SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id = {{task_id:UInt32}}{ch_time_clause}"

            total_result = ch_client._client.query(count_sql, parameters=ch_params)
            total = total_result.result_rows[0][0]

            max_second_result = ch_client._client.query(
                f"SELECT COALESCE(MAX(second), 0) as max_s FROM latency_samples WHERE task_id = {{task_id:UInt32}}{ch_time_clause}",
                parameters=ch_params)
            total_seconds = max_second_result.result_rows[0][0]

            time_span = None
            if start_second is not None and end_second is not None:
                time_span = end_second - start_second
            resolution = _calc_resolution(total, resolution, time_span)

            estimated_points = total // resolution if resolution > 0 else total
            while estimated_points > max_points and resolution < 3600:
                resolution *= 2
                estimated_points = total // resolution

            data = ch_client.get_latency_samples(task_id, sub_task_id, resolution)

            if len(data) > max_points:
                step = math.ceil(len(data) / max_points)
                sampled = data[::step]
                if sampled[-1] != data[-1]:
                    sampled.append(data[-1])
                if len(sampled) > max_points:
                    sampled = sampled[:max_points-1] + [sampled[-1]]
                data = sampled

            return jsonify({
                'success': True,
                'data': data,
                'total': len(data),
                'resolution': resolution,
                'parallel_count': 1,
                'parallel_warning': False,
                'total_seconds': total_seconds,
            })
        except Exception as e:
            import logging; logging.warning(f"ClickHouse latency_data query failed, falling back to MySQL: {e}")

    # SQLite 路径
    conn = get_db_connection()
    cursor = conn.cursor()

    if sub_task_id:
        cursor.execute(f'SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id = %s AND task_node_id = %s{time_clause}',
                       (task_id, sub_task_id) + tuple(time_params))
        total = cursor.fetchone()['cnt']

        use_task_node_id = True
        if total == 0:
            cursor.execute(f'SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id = %s AND sub_task_id = %s{time_clause}',
                           (task_id, sub_task_id) + tuple(time_params))
            total = cursor.fetchone()['cnt']
            use_task_node_id = False

        id_col = 'task_node_id' if use_task_node_id else 'sub_task_id'
        id_alias = f'{id_col} as sub_task_id'

        # 查询当前 task_node 的设备名，用于 iostat fallback 按设备过滤
        tn_device = None
        try:
            cursor.execute('SELECT devices FROM task_nodes WHERE id = ?', (sub_task_id,))
            tn_row = cursor.fetchone()
            if tn_row and tn_row['devices']:
                # devices 格式: "/dev/sdb" 或 "/dev/sdb,/dev/sdc"
                tn_device = tn_row['devices'].split(',')[0].strip().replace('/dev/', '')
        except Exception:
            pass

        cursor.execute(f'SELECT COALESCE(MAX(second), 0) as max_s FROM latency_samples WHERE task_id = %s{time_clause}',
                       (task_id,) + tuple(time_params))
        total_seconds = cursor.fetchone()['max_s']

        time_span = None
        if start_second is not None and end_second is not None:
            time_span = end_second - start_second
        elif total_seconds > 0:
            time_span = total_seconds
        resolution = _calc_resolution(total, resolution, time_span)

        if resolution > 1:
            cursor.execute(f'''
                SELECT
                    %s,
                    MIN(FLOOR(second / ?) * ?) as second,
                    MIN(timestamp) as timestamp,
                    AVG(lat_avg) as lat_avg,
                    MAX(lat_p99) as lat_p99,
                    MAX(lat_p999) as lat_p999,
                    MAX(lat_p9999) as lat_p9999,
                    MAX(lat_max) as lat_max,
                    AVG(iops) as iops,
                    AVG(iops_read) as iops_read,
                    AVG(iops_write) as iops_write,
                    AVG(bw) as bw,
                    AVG(bw_read) as bw_read,
                    AVG(bw_write) as bw_write,
                    AVG(read_lat) as read_lat,
                    AVG(write_lat) as write_lat
                FROM latency_samples
                WHERE task_id = ? AND %s = ?{time_clause}
                GROUP BY %s, FLOOR(second / ?)
                ORDER BY second
            ''' % (id_alias, id_col, id_col), (resolution, resolution, task_id, sub_task_id) + tuple(time_params) + (resolution,))
            rows = [dict(r) for r in cursor.fetchall()]
            # 从 iostat_samples 获取 IOPS/BW 数据并合并
            iostat_map = _fetch_iostat_for_merge(
                cursor, task_id, sub_task_id=sub_task_id,
                resolution=resolution, time_clause=time_clause, time_params=time_params,
                device_name=tn_device)
            rows = _merge_iostat_into_rows(rows, iostat_map)
        elif resolution > 1 and total > max_points:
            step = math.ceil(total / max_points)
            cursor.execute(f'''
                SELECT %s, second, timestamp, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max, iops, iops_read, iops_write, bw, bw_read, bw_write, read_lat, write_lat
                FROM latency_samples
                WHERE task_id = ? AND %s = ?{time_clause}
                ORDER BY second
            ''' % (id_alias, id_col), (task_id, sub_task_id) + tuple(time_params))
            raw_rows = [dict(r) for r in cursor.fetchall()]
            # 从 iostat_samples 获取 IOPS/BW 数据并合并到 raw_rows
            iostat_map = _fetch_iostat_for_merge(
                cursor, task_id, sub_task_id=sub_task_id,
                resolution=1, time_clause=time_clause, time_params=time_params,
                device_name=tn_device)
            raw_rows = _merge_iostat_into_rows(raw_rows, iostat_map)
            rows = raw_rows[::step]
            if raw_rows and (not rows or rows[-1] != raw_rows[-1]):
                rows.append(raw_rows[-1])
            if len(rows) > max_points:
                rows = rows[:max_points - 1] + [rows[-1]]
        else:
            cursor.execute(f'''
                SELECT %s, second, timestamp, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max, iops, iops_read, iops_write, bw, bw_read, bw_write, read_lat, write_lat
                FROM latency_samples
                WHERE task_id = ? AND %s = ?{time_clause}
                ORDER BY second
            ''' % (id_alias, id_col), (task_id, sub_task_id) + tuple(time_params))
            rows = [dict(r) for r in cursor.fetchall()]
            # 从 iostat_samples 获取 IOPS/BW 数据并合并
            iostat_map = _fetch_iostat_for_merge(
                cursor, task_id, sub_task_id=sub_task_id,
                resolution=1, time_clause=time_clause, time_params=time_params,
                device_name=tn_device)
            rows = _merge_iostat_into_rows(rows, iostat_map)

        cursor.execute("""SELECT COUNT(*) as cnt FROM task_nodes
                         WHERE task_id=? AND exec_order=(
                             SELECT exec_order FROM task_nodes WHERE id=?
                         )""", (task_id, sub_task_id))
        parallel_count = cursor.fetchone()['cnt']

        conn.close()

        return jsonify({
            'success': True,
            'data': rows,
            'total': len(rows),
            'resolution': resolution,
            'parallel_count': parallel_count,
            'parallel_warning': parallel_count > 1,
            'total_seconds': total_seconds,
        })
    else:
        ids_clause = ''
        ids_params = []
        if sub_task_ids:
            placeholders = ','.join(['%s'] * len(sub_task_ids))
            ids_clause = f' AND task_node_id IN ({placeholders})'
            ids_params = sub_task_ids

        cursor.execute(f'SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id = %s{ids_clause}{time_clause}',
                       [task_id] + ids_params + time_params)
        total = cursor.fetchone()['cnt']

        use_task_node_id = True
        if total == 0 and sub_task_ids:
            ids_clause = f' AND sub_task_id IN ({placeholders})'
            cursor.execute(f'SELECT COUNT(*) as cnt FROM latency_samples WHERE task_id = %s{ids_clause}{time_clause}',
                           [task_id] + ids_params + time_params)
            total = cursor.fetchone()['cnt']
            use_task_node_id = False

        id_col = 'task_node_id' if use_task_node_id else 'sub_task_id'
        id_alias = f'{id_col} as sub_task_id'

        cursor.execute(f'SELECT COALESCE(MAX(second), 0) as max_s FROM latency_samples WHERE task_id = %s{time_clause}',
                       [task_id] + time_params)
        total_seconds = cursor.fetchone()['max_s']

        time_span = None
        if start_second is not None and end_second is not None:
            time_span = end_second - start_second
        elif total_seconds > 0:
            time_span = total_seconds
        resolution = _calc_resolution(total, resolution, time_span)

        # --- per_device 模式：按分区（IP+设备）返回独立 IOPS/BW 时序 ---
        if per_device and not sub_task_id:
            io_ids_pd = f' AND {id_col} IN ({placeholders})' if sub_task_ids else ''
            if resolution > 1:
                # 分桶 SUM 除以桶宽（平均每秒），修复降采样 IOPS 虚高（同 task 级修复）
                cursor.execute(f'''
                    SELECT tn.node_id AS real_node_id, i.device,
                        MIN(FLOOR(i.second / ?) * ?) as second,
                        SUM(i.tps) / ? as tps, SUM(i.r_iops) / ? as r_iops, SUM(i.w_iops) / ? as w_iops,
                        SUM(i.r_bw_kbs) / ? as r_bw_kbs, SUM(i.w_bw_kbs) / ? as w_bw_kbs
                    FROM iostat_samples i
                    JOIN task_nodes tn ON i.task_node_id = tn.id
                    WHERE i.task_id = ?{io_ids_pd}{time_clause}
                      AND i.is_valid = 1
                    GROUP BY tn.node_id, i.device, FLOOR(i.second / ?)
                    ORDER BY tn.node_id, i.device, second
                ''', [resolution, resolution, resolution, resolution, resolution,
                      resolution, resolution, task_id] + ids_params + time_params + [resolution])
            else:
                cursor.execute(f'''
                    SELECT tn.node_id AS real_node_id, i.device,
                        i.second as second,
                        SUM(i.tps) as tps, SUM(i.r_iops) as r_iops, SUM(i.w_iops) as w_iops,
                        SUM(i.r_bw_kbs) as r_bw_kbs, SUM(i.w_bw_kbs) as w_bw_kbs
                    FROM iostat_samples i
                    JOIN task_nodes tn ON i.task_node_id = tn.id
                    WHERE i.task_id = ?{io_ids_pd}{time_clause}
                      AND i.is_valid = 1
                    GROUP BY tn.node_id, i.device, i.second
                    ORDER BY tn.node_id, i.device, i.second
                ''', [task_id] + ids_params + time_params)
            raw_rows = [dict(r) for r in cursor.fetchall()]
            # 按分区独立降采样（保证每个分区的时间轴完整）
            per_dev_max = max(1, max_points // 25)
            groups = {}
            for r in raw_rows:
                groups.setdefault((r['real_node_id'], r['device']), []).append(r)
            pd_rows = []
            for key in sorted(groups.keys()):
                g = list(groups[key])
                if len(g) > per_dev_max:
                    step = max(1, len(g) // per_dev_max)
                    g = g[::step]
                    if g[-1] is not groups[key][-1]:
                        g.append(groups[key][-1])
                pd_rows.extend(g)
            pd_rows.sort(key=lambda r: (r['real_node_id'], r['device'], r['second']))
            cursor.execute('SELECT id, host FROM nodes')
            node_hosts = {r['id']: r['host'] for r in cursor.fetchall()}
            devices_pd = []
            seen_pd = set()
            for r in pd_rows:
                dk = (r['real_node_id'], r['device'])
                if dk not in seen_pd:
                    seen_pd.add(dk)
                    host = node_hosts.get(r['real_node_id'], str(r['real_node_id']))
                    devices_pd.append({
                        'node_id': r['real_node_id'],
                        'device': r['device'],
                        'host': host,
                        'key': f"{r['device']}@{host}",
                    })
            conn.close()
            return jsonify({
                'success': True,
                'per_device': True,
                'data': pd_rows,
                'devices': devices_pd,
                'total': len(pd_rows),
                'resolution': resolution,
                'total_seconds': total_seconds,
            })

        # === 新方案：时延和 IOPS/BW 各自独立查询，按 second 做 full outer join ===
        # 1. 时延数据从 latency_samples 查（只查时延字段）
        # 2. IOPS/BW 数据从 iostat_samples 独立查（不依赖 latency_samples 的 second）
        # 3. 两个数据集按 second 做外连接，缺失的留 None

        ids_clause_final = f' AND {id_col} IN ({placeholders})' if sub_task_ids else ''

        # --- 查时延数据 + latency_samples 内的 IOPS/BW（作为 iostat 无数据时的 fallback）---
        if resolution > 1:
            cursor.execute(f'''
                SELECT
                    {id_alias},
                    MIN(FLOOR(second / ?) * ?) as second,
                    MIN(timestamp) as timestamp,
                    AVG(lat_avg) as lat_avg,
                    MAX(lat_p99) as lat_p99,
                    MAX(lat_p999) as lat_p999,
                    MAX(lat_p9999) as lat_p9999,
                    MAX(lat_max) as lat_max,
                    AVG(read_lat) as read_lat,
                    AVG(write_lat) as write_lat,
                    AVG(iops) as iops,
                    AVG(iops_read) as iops_read,
                    AVG(iops_write) as iops_write,
                    AVG(bw) as bw,
                    AVG(bw_read) as bw_read,
                    AVG(bw_write) as bw_write
                FROM latency_samples
                WHERE task_id = ?{ids_clause_final}{time_clause}
                GROUP BY {id_col}, FLOOR(second / ?)
                ORDER BY {id_col}, second
            ''', [resolution, resolution, task_id] + ids_params + time_params + [resolution])
        else:
            cursor.execute(f'''
                SELECT {id_alias}, second, timestamp, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max, read_lat, write_lat,
                       iops, iops_read, iops_write, bw, bw_read, bw_write
                FROM latency_samples
                WHERE task_id = ?{ids_clause_final}{time_clause}
                ORDER BY {id_col}, second
            ''', [task_id] + ids_params + time_params)
        lat_rows = [dict(r) for r in cursor.fetchall()]

        # --- 查 IOPS/BW 数据（从 iostat_samples，独立时间轴）---
        # task 级：按 second GROUP BY + SUM 聚合所有分区（20 个分区 → 1 行/秒）
        # 多子任务级：按 (task_node_id, second) GROUP BY + SUM 聚合每分区内的多设备
        io_ids_clause = f' AND {id_col} IN ({placeholders})' if sub_task_ids else ''
        if sub_task_ids:
            if resolution > 1:
                # 分桶聚合后除以桶宽（返回"窗口内平均每秒 IOPS"而非"窗口总量"——
                # 修复长稳任务降采样图 IOPS 虚高 resolution 倍的 bug，如 2106 显示 1350w）
                cursor.execute(f'''
                    SELECT {id_alias},
                        MIN(FLOOR(second / ?) * ?) as second,
                        SUM(tps) / ? as tps, SUM(r_iops) / ? as r_iops, SUM(w_iops) / ? as w_iops,
                        SUM(r_bw_kbs) / ? as r_bw_kbs, SUM(w_bw_kbs) / ? as w_bw_kbs
                    FROM iostat_samples
                    WHERE task_id = ?{io_ids_clause}{time_clause}
                      AND is_valid = 1
                    GROUP BY {id_col}, FLOOR(second / ?)
                    ORDER BY {id_col}, second
                ''', [resolution, resolution, resolution, resolution, resolution,
                      resolution, resolution, task_id] + ids_params + time_params + [resolution])
            else:
                cursor.execute(f'''
                    SELECT {id_alias}, second,
                        SUM(tps) as tps, SUM(r_iops) as r_iops, SUM(w_iops) as w_iops,
                        SUM(r_bw_kbs) as r_bw_kbs, SUM(w_bw_kbs) as w_bw_kbs
                    FROM iostat_samples
                    WHERE task_id = ?{io_ids_clause}{time_clause}
                      AND is_valid = 1
                    GROUP BY {id_col}, second
                    ORDER BY {id_col}, second
                ''', [task_id] + ids_params + time_params)
        else:
            if resolution > 1:
                # 同上：分桶 SUM 后除以桶宽（平均每秒值），修复降采样 IOPS 虚高
                cursor.execute(f'''
                    SELECT MIN(FLOOR(second / ?) * ?) as second,
                        SUM(tps) / ? as tps, SUM(r_iops) / ? as r_iops, SUM(w_iops) / ? as w_iops,
                        SUM(r_bw_kbs) / ? as r_bw_kbs, SUM(w_bw_kbs) / ? as w_bw_kbs
                    FROM iostat_samples
                    WHERE task_id = ?{time_clause}
                      AND is_valid = 1
                    GROUP BY FLOOR(second / ?)
                    ORDER BY second
                ''', [resolution, resolution, resolution, resolution, resolution,
                      resolution, resolution, task_id] + time_params + [resolution])
            else:
                cursor.execute(f'''
                    SELECT second,
                        SUM(tps) as tps, SUM(r_iops) as r_iops, SUM(w_iops) as w_iops,
                        SUM(r_bw_kbs) as r_bw_kbs, SUM(w_bw_kbs) as w_bw_kbs
                    FROM iostat_samples
                    WHERE task_id = ?{time_clause}
                      AND is_valid = 1
                    GROUP BY second
                    ORDER BY second
                ''', [task_id] + time_params)
        io_rows = [dict(r) for r in cursor.fetchall()]

        conn.close()

        if total == 0 and not io_rows:
            return jsonify({'success': True, 'data': [], 'total': 0, 'resolution': resolution, 'total_seconds': total_seconds})

        # --- Full outer join by second (task 级别不按 sub_task_id 区分) ---
        from collections import defaultdict
        # 按 second 索引（不用 sub_task_id，因为 iostat_samples.sub_task_id=None，
        # 而 latency_samples.sub_task_id=task_node_id，用 (sub_task_id, second) 做 key 会导致不匹配）
        lat_by_key = defaultdict(dict)
        for r in lat_rows:
            key = r['second']
            lat_avg = r.get('lat_avg')
            if lat_avg is not None and lat_avg == 0:
                lat_avg = None
            lat_by_key[key].update({
                'sub_task_id': r.get('sub_task_id'),
                'lat_avg': lat_avg,
                'lat_p99': r.get('lat_p99'),
                'lat_p999': r.get('lat_p999'),
                'lat_p9999': r.get('lat_p9999'),
                'lat_max': r.get('lat_max'),
                'read_lat': r.get('read_lat'),
                'write_lat': r.get('write_lat'),
                'timestamp': r.get('timestamp', ''),
                'lat_iops': r.get('iops'),
                'lat_iops_read': r.get('iops_read'),
                'lat_iops_write': r.get('iops_write'),
                'lat_bw': r.get('bw'),
                'lat_bw_read': r.get('bw_read'),
                'lat_bw_write': r.get('bw_write'),
            })

        io_by_key = defaultdict(dict)
        for r in io_rows:
            key = r['second']
            tps = r.get('tps') or 0
            r_iops = r.get('r_iops') or 0
            w_iops = r.get('w_iops') or 0
            r_bw = r.get('r_bw_kbs') or 0
            w_bw = r.get('w_bw_kbs') or 0
            if tps > 0 or r_iops > 0 or w_iops > 0 or r_bw > 0 or w_bw > 0:
                io_by_key[key].update({
                    'iops': tps if tps > 0 else (r_iops + w_iops),
                    'iops_read': r_iops,
                    'iops_write': w_iops,
                    'bw': (r_bw + w_bw) / 1024,
                    'bw_read': r_bw / 1024,
                    'bw_write': w_bw / 1024,
                })

        all_keys = set(lat_by_key.keys()) | set(io_by_key.keys())

        all_rows = []
        for sec in sorted(all_keys):
            io_data = io_by_key.get(sec, {})
            lat_data = lat_by_key.get(sec, {})
            row = {
                'sub_task_id': lat_data.get('sub_task_id'),
                'second': sec,
                'timestamp': lat_data.get('timestamp', ''),
                'iops': io_data.get('iops') if io_data.get('iops') is not None else lat_data.get('lat_iops'),
                'iops_read': io_data.get('iops_read') if io_data.get('iops_read') is not None else lat_data.get('lat_iops_read'),
                'iops_write': io_data.get('iops_write') if io_data.get('iops_write') is not None else lat_data.get('lat_iops_write'),
                'bw': io_data.get('bw') if io_data.get('bw') is not None else lat_data.get('lat_bw'),
                'bw_read': io_data.get('bw_read') if io_data.get('bw_read') is not None else lat_data.get('lat_bw_read'),
                'bw_write': io_data.get('bw_write') if io_data.get('bw_write') is not None else lat_data.get('lat_bw_write'),
                'lat_avg': lat_data.get('lat_avg'),
                'lat_p99': lat_data.get('lat_p99'),
                'lat_p999': lat_data.get('lat_p999'),
                'lat_p9999': lat_data.get('lat_p9999'),
                'lat_max': lat_data.get('lat_max'),
                'read_lat': lat_data.get('read_lat'),
                'write_lat': lat_data.get('write_lat'),
            }
            all_rows.append(row)

        # 降采样：数据量超过 max_points 时按步长抽样（秒级数据也降采样）
        if len(all_rows) > max_points:
            step = math.ceil(len(all_rows) / max_points)
            all_rows = all_rows[::step]
            if len(all_rows) > max_points:
                all_rows = all_rows[:max_points - 1] + [all_rows[-1]]

        # 多子任务场景：按秒聚合（IOPS/BW 求和，延迟百分位取最大值，lat_avg 取加权平均）
        # IOPS/BW 为 None 时不参与求和，全为 None 时结果为 None
        from collections import defaultdict

        def _sum_or_none(rows, field):
            """求和，全为 None 时返回 None，部分 None 时忽略 None"""
            vals = [r.get(field) for r in rows if r.get(field) is not None]
            return sum(vals) if vals else None

        grouped = defaultdict(list)
        for row in all_rows:
            grouped[row['second']].append(row)
        if any(len(g) > 1 for g in grouped.values()):
            group_sizes = [len(g) for g in grouped.values() if len(g) > 1]
            expected_count = max(group_sizes) if group_sizes else 1

            rows = []
            for sec in sorted(grouped.keys()):
                group = grouped[sec]
                n = len(group)
                if n == 1:
                    single = dict(group[0])
                    single['incomplete'] = (expected_count > 1)
                    rows.append(single)
                    continue
                merged = dict(group[0])
                merged['incomplete'] = (n < expected_count)
                # IOPS/BW 求和（None 不参与，全 None 时结果为 None）
                merged['iops'] = _sum_or_none(group, 'iops')
                merged['iops_read'] = _sum_or_none(group, 'iops_read')
                merged['iops_write'] = _sum_or_none(group, 'iops_write')
                merged['bw'] = _sum_or_none(group, 'bw')
                merged['bw_read'] = _sum_or_none(group, 'bw_read')
                merged['bw_write'] = _sum_or_none(group, 'bw_write')
                # lat_avg: 有值的取平均，全 None 时返回 None
                lat_vals = [r.get('lat_avg') for r in group if r.get('lat_avg') is not None and r.get('lat_avg') > 0]
                merged['lat_avg'] = sum(lat_vals) / len(lat_vals) if lat_vals else None
                # lat 百分位：有值的取 max，全 None 时返回 None
                for pct_field in ('lat_p99', 'lat_p999', 'lat_p9999', 'lat_max'):
                    pct_vals = [r.get(pct_field) for r in group if r.get(pct_field) is not None and r.get(pct_field) > 0]
                    merged[pct_field] = max(pct_vals) if pct_vals else None
                read_lats = [r.get('read_lat') for r in group if r.get('read_lat') is not None]
                write_lats = [r.get('write_lat') for r in group if r.get('write_lat') is not None]
                merged['read_lat'] = sum(read_lats) / len(read_lats) if read_lats else None
                merged['write_lat'] = sum(write_lats) / len(write_lats) if write_lats else None
                rows.append(merged)
        else:
            rows = all_rows

        return jsonify({
            'success': True,
            'data': rows,
            'total': len(rows),
            'resolution': resolution,
            'total_seconds': total_seconds,
        })


@tasks_bp.route('/api/tasks/<int:task_id>/matrix_data',
                methods=['GET'], endpoint='api_matrix_data')
def api_matrix_data(task_id):
    """矩阵任务结果数据"""
    try:
        conn = get_db_connection()
        c = conn.cursor()
        c.execute("""
            SELECT tn.*, COALESCE(nd.device_path, tn.devices) AS device, s.name as scenario_name
            FROM task_nodes tn
            LEFT JOIN scenarios s ON s.id = tn.scenario_id
            LEFT JOIN node_devices nd ON tn.device_id = nd.id
            WHERE tn.task_id = ? AND tn.fio_bs != ''
            ORDER BY tn.exec_order
        """, (task_id,))
        rows = c.fetchall()
        conn.close()

        if not rows:
            return jsonify({'success': False, 'message': '非矩阵任务'})

        devices = {}
        for r in rows:
            dev = r['device']
            if dev not in devices:
                devices[dev] = []
            devices[dev].append({
                'id': r['id'],
                'bs': r['fio_bs'],
                'rw': r['fio_rw'],
                'iodepth': r['fio_iodepth'],
                'status': r['status'],
                'iops': r['iops'],
                'bw': r['bw'],
                'lat_avg': r['lat_avg'],
                'lat_99': r['lat_99'],
                'lat_999': r['lat_999'],
                'lat_9999': r['lat_9999'],
                'lat_max': r['lat_max'],
                'exec_order': r['exec_order'],
            })

        return jsonify({
            'success': True,
            'devices': devices,
            'total': len(rows),
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@tasks_bp.route('/api/tasks/<int:task_id>/iostat_data')
def get_iostat_data(task_id):
    """获取任务的 iostat 监控数据"""
    max_points = request.args.get('max_points', 500, type=int)
    device_filter = request.args.get('device', None)
    resolution = request.args.get('resolution', 0, type=int)

    # ClickHouse 读取路径
    if config.STORAGE_BACKEND == 'clickhouse':
        try:
            sub_task_id = request.args.get('sub_task_id', None, type=int)

            device = None
            started_at = None
            finished_at = None
            if sub_task_id:
                conn = get_db_connection()
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT COALESCE(nd.device_path, tn.devices) AS device, tn.started_at, tn.finished_at
                    FROM task_nodes tn
                    LEFT JOIN node_devices nd ON tn.device_id = nd.id
                    WHERE tn.id = ?
                ''', (sub_task_id,))
                st_info = cursor.fetchone()
                conn.close()
                if st_info:
                    device = st_info['device'].replace('/dev/', '')
                    started_at = st_info['started_at']
                    finished_at = st_info['finished_at']

            ch_client = get_clickhouse_client()
            if ch_client is None:
                raise RuntimeError("ClickHouse client unavailable (clickhouse_connect not installed or sqlite mode)")
            data = ch_client.get_iostat_samples(task_id, device=device, started_at=started_at, finished_at=finished_at, resolution=resolution)
            for row in data:
                if 'r_bw_kbs' not in row and 'bw_read' in row:
                    row['r_bw_kbs'] = row['bw_read']
                if 'w_bw_kbs' not in row and 'bw_write' in row:
                    row['w_bw_kbs'] = row['bw_write']
                if 'r_await_ms' not in row and 'read_lat' in row:
                    row['r_await_ms'] = row['read_lat']
                if 'w_await_ms' not in row and 'write_lat' in row:
                    row['w_await_ms'] = row['write_lat']
            devices = list(set(row.get('device', '') for row in data))
            return jsonify({
                'success': True,
                'data': data,
                'devices': sorted(devices),
                'total': len(data),
                'resolution': resolution,
            })
        except Exception as e:
            import logging
            logging.warning(f"ClickHouse iostat query failed ({e}), falling back to SQLite")

    # SQLite 路径
    sub_task_id = request.args.get('sub_task_id', None, type=int)

    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        st_device = None
        started_at = None
        finished_at = None
        if sub_task_id:
            cursor.execute('''
                    SELECT COALESCE(nd.device_path, tn.devices) AS device, tn.started_at, tn.finished_at
                    FROM task_nodes tn
                    LEFT JOIN node_devices nd ON tn.device_id = nd.id
                    WHERE tn.id = ?
                ''', (sub_task_id,))
            st_info = cursor.fetchone()
            if st_info:
                st_device = st_info['device'].replace('/dev/', '')
                started_at = st_info['started_at']
                finished_at = st_info['finished_at']

        query_count = '''SELECT COUNT(*) as cnt FROM iostat_samples WHERE task_id = ?'''
        params_count = [task_id]
        if st_device and started_at and finished_at:
            query_count += ' AND device = ? AND timestamp >= ? AND timestamp <= ?'
            params_count.extend([st_device, started_at, finished_at])
        elif device_filter:
            query_count += ' AND device = ?'
            params_count.append(device_filter)
        cursor.execute(query_count, params_count)
        total = cursor.fetchone()['cnt']

        resolution = _calc_resolution(total, resolution)

        if resolution > 1:
            query = '''SELECT
                          device,
                          MIN(FLOOR(second / ?) * ?) as second,
                          MIN(timestamp) as timestamp,
                          AVG(r_iops) as r_iops,
                          AVG(w_iops) as w_iops,
                          AVG(r_bw_kbs) as r_bw_kbs,
                          AVG(w_bw_kbs) as w_bw_kbs,
                          AVG(r_await_ms) as r_await_ms,
                          AVG(w_await_ms) as w_await_ms,
                          AVG(await_ms) as await_ms,
                          MAX(aqu_sz) as aqu_sz,
                          MAX(util_pct) as util_pct,
                          AVG(tps) as tps,
                          MIN(collector_status) as collector_status
                       FROM iostat_samples
                       WHERE task_id = ?'''
            params = [resolution, resolution, task_id]

            if st_device and started_at and finished_at:
                query += ' AND device = ? AND timestamp >= ? AND timestamp <= ?'
                params.extend([st_device, started_at, finished_at])
            elif device_filter:
                query += ' AND device = ?'
                params.append(device_filter)

            query += ''' GROUP BY device, FLOOR(second / ?)
                       ORDER BY device, second'''
            params.append(resolution)
        else:
            query = '''SELECT second, timestamp, device, sub_task_id,
                              r_iops, w_iops, r_bw_kbs, w_bw_kbs,
                              r_await_ms, w_await_ms, await_ms,
                              aqu_sz, util_pct, tps, collector_status
                       FROM iostat_samples
                       WHERE task_id = ?'''
            params = [task_id]

            if st_device and started_at and finished_at:
                query += ' AND device = ? AND timestamp >= ? AND timestamp <= ?'
                params.extend([st_device, started_at, finished_at])
            elif device_filter:
                query += ' AND device = ?'
                params.append(device_filter)

            query += ' ORDER BY device, second'

        cursor.execute(query, params)
        all_rows = [dict(r) for r in cursor.fetchall()]

        if resolution <= 1 and len(all_rows) > max_points:
            step = math.ceil(len(all_rows) / max_points)
            sampled = [all_rows[i] for i in range(0, len(all_rows), step)]
            if sampled[-1] != all_rows[-1]:
                sampled.append(all_rows[-1])
            if len(sampled) > max_points:
                sampled = sampled[:max_points - 1] + [sampled[-1]]
            all_rows = sampled

        cursor.execute(
            'SELECT DISTINCT device FROM iostat_samples WHERE task_id = ? ORDER BY device',
            (task_id,))
        devices = [r['device'] for r in cursor.fetchall()]

        return jsonify({
            'success': True,
            'data': all_rows,
            'devices': devices,
            'total': len(all_rows),
            'resolution': resolution,
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        conn.close()


@tasks_bp.route('/api/devices/status', methods=['GET'])
def api_device_status():
    """获取当前设备占用状态"""
    dlm = get_device_lock_manager()
    occupied = dlm.get_occupied()
    result = []
    for (node_id, device), info in occupied.items():
        result.append({
            'node_id': node_id,
            'device': device,
            'task_id': info['task_id'],
            'acquired_at': info['acquired_at']
        })
    return jsonify(result)


ALLOWED_REMOTE_LOG_FILES = {'stdout.log', 'stderr.log', 'fio_json.txt', 'runner.sh', 'job.fio'}
MAX_REMOTE_LOG_DISPLAY_SIZE = 1 * 1024 * 1024  # 1MB


@tasks_bp.route('/api/tasks/<int:task_id>/remote_logs/<int:sub_task_id>')
def api_remote_log(task_id, sub_task_id):
    """读取远端执行日志"""
    sub_task = TaskNodeModel.get_by_id(sub_task_id)
    if not sub_task or sub_task.get('task_id') != task_id:
        return jsonify({'success': False, 'message': '子任务不存在'}), 404

    if sub_task.get('remote_cleanup'):
        return jsonify({
            'success': False,
            'message': '远端日志已过期清理，如需排查请联系管理员',
            'remote_path': sub_task.get('remote_debug_dir', '')
        }), 404

    file_name = request.args.get('file', 'stdout.log')
    if file_name not in ALLOWED_REMOTE_LOG_FILES:
        return jsonify({'success': False, 'message': f'不支持的文件: {file_name}'}), 400

    try:
        ssh = TaskEngine._build_ssh(sub_task)
    except Exception as e:
        return jsonify({'success': False, 'message': f'无法连接远端节点: {str(e)}'}), 503

    remote_path = f'/tmp/fio_platform/task_{task_id}/subtask_{sub_task_id}/{file_name}'

    try:
        content = ssh.read_file(remote_path, max_size=MAX_REMOTE_LOG_DISPLAY_SIZE + 1)
        truncated = len(content) > MAX_REMOTE_LOG_DISPLAY_SIZE
        if truncated:
            content = content[-MAX_REMOTE_LOG_DISPLAY_SIZE:]

        return jsonify({
            'success': True,
            'sub_task_id': sub_task_id,
            'file_name': file_name,
            'content': content,
            'truncated': truncated,
            'remote_path': remote_path,
        })
    except FileNotFoundError:
        return jsonify({
            'success': False,
            'message': '远端日志文件不存在（可能已被清理或任务未产出）',
            'remote_path': remote_path
        }), 404
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        try:
            ssh.close()
        except Exception:
            pass


@tasks_bp.route('/api/tasks/<int:task_id>/download_logs', endpoint='api_download_logs')
def api_download_logs(task_id):
    """下载任务日志压缩包"""
    from models.task_log_archive import TaskLogArchiveModel
    import os
    from flask import send_file

    archive = TaskLogArchiveModel.get_by_task_id(task_id)
    if not archive:
        return jsonify({'success': False, 'message': '日志包不存在'}), 404

    if archive['status'] == 'collecting':
        return jsonify({
            'success': False,
            'message': '日志收集中，请稍后重试',
            'status': 'collecting'
        }), 202

    if archive['status'] == 'pending':
        return jsonify({
            'success': False,
            'message': '日志收集尚未开始',
            'status': 'pending'
        }), 202

    if archive['status'] == 'failed':
        return jsonify({
            'success': False,
            'message': f'日志收集失败: {archive.get("error_msg", "未知错误")}',
            'status': 'failed'
        }), 404

    file_path = archive['file_path']
    if not os.path.exists(file_path):
        return jsonify({'success': False, 'message': '日志文件已丢失'}), 404

    filename = os.path.basename(file_path)
    return send_file(file_path, as_attachment=True, download_name=filename,
                     mimetype='application/gzip')


@tasks_bp.route('/api/tasks/<int:task_id>/log_collection_status', endpoint='api_log_collection_status')
def api_log_collection_status(task_id):
    """查询日志收集进度"""
    from models.task_log_archive import TaskLogArchiveModel, TaskNodeLogModel

    archive = TaskLogArchiveModel.get_by_task_id(task_id)
    progress = TaskNodeLogModel.get_collection_progress(task_id)
    subtask_statuses = TaskNodeLogModel.get_by_task_id(task_id)

    result = {
        'success': True,
        'archive_status': archive['status'] if archive else 'not_started',
        'total_subtasks': progress.get('total', 0),
        'collected_subtasks': progress.get('collected', 0),
        'failed_subtasks': progress.get('failed', 0),
        'file_path': archive.get('file_path') if archive else None,
        'file_size': archive.get('file_size', 0) if archive else 0,
        'subtask_statuses': subtask_statuses,
    }

    return jsonify(result)


def _cv(mean, std):
    if mean is None or std is None or mean == 0:
        return None
    return round(std / mean * 100, 2)


def _aggregate_jitter(rows, metric_keys):
    """对一组样本行计算各指标的 mean/std/cv/spike_count
    metric_keys: list of (field_name, out_key)
    spike: 超出 mean+3std 的样本数（对每个指标独立计算）
    """
    result = {}
    total = len(rows)
    result['sample_count'] = total
    for field, out_key in metric_keys:
        vals = [r[field] for r in rows if r[field] is not None]
        if not vals:
            result[f'{out_key}_mean'] = None
            result[f'{out_key}_std'] = None
            result[f'{out_key}_cv'] = None
            result[f'{out_key}_spike'] = 0
            continue
        m = sum(vals) / len(vals)
        variance = sum((v - m) ** 2 for v in vals) / len(vals)
        s = variance ** 0.5
        result[f'{out_key}_mean'] = round(m, 3)
        result[f'{out_key}_std'] = round(s, 3)
        result[f'{out_key}_cv'] = _cv(m, s)
        if s > 0:
            thresh = m + 3 * s
            result[f'{out_key}_spike'] = sum(1 for v in vals if v > thresh)
        else:
            result[f'{out_key}_spike'] = 0
    return result


@tasks_bp.route('/api/tasks/<int:task_id>/jitter_summary')
def api_jitter_summary(task_id):
    """按节点×分区聚合性能抖动指标（CV/尖峰秒数）
    数据源：iostat_samples（分区级）+ latency_samples（节点级）
    算法口径：mean/std/cv 来自 FIO 原生逐秒序列（--write_iops_log/--write_lat_log）
    尖峰判定：mean + 3σ（与前端 detectJitter 一致）
    """
    conn = get_db_connection()
    try:
        cursor = conn.cursor()

        # 1) 节点 IP 映射（nodes.id → host）
        cursor.execute('SELECT id, host FROM nodes')
        node_hosts = {r['id']: r['host'] for r in cursor.fetchall()}

        # 2) task_nodes.id → nodes.id 映射
        cursor.execute(
            'SELECT id, node_id FROM task_nodes WHERE task_id = ?',
            (task_id,))
        task_node_map = {r['id']: r['node_id'] for r in cursor.fetchall()}

        # 3) iostat 分区级样本（JOIN task_nodes 获取真实 node_id）
        cursor.execute(
            'SELECT tn.node_id AS real_node_id, i.device, i.w_iops, i.w_await_ms, i.util_pct '
            'FROM iostat_samples i '
            'JOIN task_nodes tn ON i.task_node_id = tn.id '
            'WHERE i.task_id = ? AND i.is_valid = 1 '
            'ORDER BY tn.node_id, i.device, i.second',
            (task_id,))
        iostat_rows = cursor.fetchall()

        groups = {}
        for r in iostat_rows:
            key = (r['real_node_id'], r['device'])
            groups.setdefault(key, []).append(r)

        node_device_jitter = {}
        for (node_id, device), rows in groups.items():
            agg = _aggregate_jitter(rows, [
                ('w_iops', 'w_iops'),
                ('w_await_ms', 'w_await'),
                ('util_pct', 'util'),
            ])
            node_device_jitter.setdefault(node_id, []).append({
                'device': device,
                **agg,
            })

        # 4) latency 节点级样本（latency_samples.node_id 即 nodes.id）
        cursor.execute(
            'SELECT node_id, lat_avg, lat_p99, iops, bw '
            'FROM latency_samples WHERE task_id = ? '
            'ORDER BY node_id, second',
            (task_id,))
        lat_rows = cursor.fetchall()

        lat_groups = {}
        for r in lat_rows:
            key = r['node_id']
            lat_groups.setdefault(key, []).append(r)

        node_lat_jitter = {}
        for node_id, rows in lat_groups.items():
            node_lat_jitter[node_id] = _aggregate_jitter(rows, [
                ('lat_p99', 'lat_p99'),
                ('lat_avg', 'lat_avg'),
                ('iops', 'iops'),
            ])

        # 5) 组装响应：按 node_id 聚合
        all_node_ids = set(node_device_jitter.keys()) | set(node_lat_jitter.keys())
        nodes = []
        for nid in sorted(all_node_ids):
            devs = node_device_jitter.get(nid, [])
            for d in devs:
                d['cv_sort_key'] = d.get('w_await_cv') if d.get('w_await_cv') is not None else -1
            devs.sort(key=lambda x: x['cv_sort_key'], reverse=True)

            nodes.append({
                'node_id': nid,
                'host': node_hosts.get(nid, f'node_{nid}'),
                'node_lat_jitter': node_lat_jitter.get(nid),
                'devices': devs,
            })

        return jsonify({'success': True, 'task_id': task_id, 'nodes': nodes})
    finally:
        conn.close()
