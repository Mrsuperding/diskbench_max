# -*- coding: utf-8 -*-
"""
结果聚合模块

封装子任务结果入库、按 IO 模型分组汇总、legacy v2 聚合等逻辑。
从 orchestrator.py 拆出，TaskEngine 保留实例方法作为转发以保持向后兼容。
"""
import threading
import logging

from models.task_node import TaskNodeModel

logger = logging.getLogger(__name__)


def append_result(results, st, device, summary, lock=None):
    """Append a result dict to the shared results list.

    Called by v3 single, v2 single, and merged paths.

    Args:
        results: shared results list
        st: subtask dict
        device: device string
        summary: FIO summary dict
        lock: optional threading.Lock for thread-safe append
    """
    def _do_append():
        results.append({
            'task_node_id': st['id'],
            'exec_order': st.get('exec_order', 0),
            'scenario_id': st['scenario_id'],
            'scenario_name': st['scenario_name'],
            'node_id': st['node_id'],
            'node_name': st.get('node_name', ''),
            'host': st['host'],
            'device': device,
            'iops': summary.get('iops', 0),
            'bw': summary.get('bw', 0),
            'lat_avg': summary.get('lat_avg', 0),
            'lat_99': summary.get('lat_p99', 0),
            'lat_999': summary.get('lat_p999', 0),
            'lat_9999': summary.get('lat_p9999', 0),
            'lat_max': summary.get('lat_max', 0),
            'fio_bs': st.get('fio_bs', ''),
            'fio_rw': st.get('fio_rw', ''),
            'fio_iodepth': st.get('fio_iodepth', 0),
            'scenario_bs': st.get('scenario_bs', ''),
            'scenario_rw': st.get('scenario_rw', ''),
            'scenario_iodepth': st.get('scenario_iodepth', 0),
        })

    if lock is not None:
        with lock:
            _do_append()
    else:
        _do_append()


def aggregate_subtasks(task_id, all_results, conn, cursor, log_func=None):
    """汇总所有子任务结果到 results 表，按 IO 模型分组

    Args:
        task_id: 任务 ID
        all_results: 所有子任务结果列表
        conn: DB 连接
        cursor: DB 游标
        log_func: 可选的日志函数 log_func(task_id, message)
    """
    def _log(tid, msg):
        if log_func:
            log_func(tid, msg)

    # 入库每个子任务的结果
    for r in all_results:
        cursor.execute('''
            INSERT INTO results (task_id, node_id, device, sub_task_id, iops, bw,
                lat_avg, lat_99, lat_999, lat_9999, lat_max, fio_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (task_id, r['node_id'], r['device'], r.get('task_node_id'),
              r['iops'], r['bw'], r['lat_avg'], r['lat_99'],
              r.get('lat_999', 0), r.get('lat_9999', 0), r.get('lat_max', 0), ''))
    conn.commit()

    if not all_results:
        _log(task_id, '汇总完成: 无结果')
        return

    # 判断是否有多个回不同的场景+IO模型组合
    scenario_model_keys = set()
    for r in all_results:
        key = (r.get('scenario_id', 0), r.get('fio_bs', ''), r.get('fio_rw', ''),
               str(r.get('fio_iodepth', 0) or 0), r.get('scenario_numjobs', 1) or 1)
        scenario_model_keys.add(key)

    if len(scenario_model_keys) > 1:
        _log(task_id, f'汇总完成: {len(all_results)} 个子任务, '
              f'{len(scenario_model_keys)} 个场景+IO模型组合（不做跨场景模型汇总）')
        for r in all_results:
            if r.get('task_node_id'):
                try:
                    TaskNodeModel.update_remote_cleanup(r['task_node_id'], 0)
                except Exception as e:
                    logger.warning(f'[orchestrator] remote cleanup update: {str(e)[:80]}')
        return

    # 并行模式（单组）：IOPS/BW 求和，lat 加权平均，P99 取最大
    total_iops = sum(r['iops'] for r in all_results)
    total_bw = sum(r['bw'] for r in all_results)

    if total_iops > 0:
        avg_lat = sum(r['iops'] * r['lat_avg'] for r in all_results) / total_iops
    else:
        nonzero = [r for r in all_results if r['lat_avg'] > 0]
        avg_lat = sum(r['lat_avg'] for r in nonzero) / len(nonzero) if nonzero else 0

    avg_lat_99 = max((r.get('lat_99', 0) or 0) for r in all_results)
    avg_lat_999 = max((r.get('lat_999', 0) or 0) for r in all_results)
    avg_lat_9999 = max((r.get('lat_9999', 0) or 0) for r in all_results)
    avg_lat_max = max((r.get('lat_max', 0) or 0) for r in all_results)

    cursor.execute('''
        UPDATE tasks SET total_iops = ?, total_bw = ?, avg_lat = ?,
            avg_lat_99 = ?, avg_lat_999 = ?, avg_lat_9999 = ?, avg_lat_max = ?
        WHERE id = ?
    ''', (round(total_iops, 2), round(total_bw, 2), round(avg_lat, 2),
          round(avg_lat_99, 2), round(avg_lat_999, 2),
          round(avg_lat_9999, 2), round(avg_lat_max, 2), task_id))
    conn.commit()

    _log(task_id, f'汇总完成: {len(all_results)} 个子任务（并行模式）')

    for r in all_results:
        if r.get('task_node_id'):
            try:
                TaskNodeModel.update_remote_cleanup(r['task_node_id'], 0)
            except Exception as e:
                logger.warning(f'[orchestrator] remote cleanup update: {str(e)[:80]}')


def aggregate(raw_results, test_model):
    """按测试模型汇总结果（legacy v2 路径）

    Args:
        raw_results: [(node_id, device, result_dict), ...]
        test_model: single_vol / single_vbs / multi_vbs

    Returns:
        {'total_iops': float, 'total_bw': float, 'avg_lat': float, ...}

    Raises:
        Exception: 无测试结果时抛出异常
    """
    if not raw_results:
        raise Exception('无测试结果')

    results = [r for _, _, r in raw_results]
    total_iops = sum(r['iops'] for r in results)
    total_bw = sum(r['bw'] for r in results)

    if test_model == 'single_vol':
        r = results[0]
        return {
            'total_iops': round(r['iops'], 2),
            'total_bw': round(r['bw'], 2),
            'avg_lat': round(r['lat_avg'], 2),
            'avg_lat_99': round(r['lat_99'], 2),
            'avg_lat_999': round(r.get('lat_999', 0), 2),
            'avg_lat_9999': round(r.get('lat_9999', 0), 2),
            'avg_lat_max': round(r.get('lat_max', 0), 2),
        }

    # 多设备/多节点：IOPS 加权平均，百分位数取最大值
    if total_iops > 0:
        avg_lat = sum(r['iops'] * r['lat_avg'] for r in results) / total_iops
    else:
        nonzero = [r for r in results if r['lat_avg'] > 0]
        avg_lat = sum(r['lat_avg'] for r in nonzero) / len(nonzero) if nonzero else 0

    avg_lat_99 = max((r.get('lat_99', 0) or 0) for r in results)
    avg_lat_999 = max((r.get('lat_999', 0) or 0) for r in results)
    avg_lat_9999 = max((r.get('lat_9999', 0) or 0) for r in results)
    avg_lat_max = max((r.get('lat_max', 0) or 0) for r in results)

    return {
        'total_iops': round(total_iops, 2),
        'total_bw': round(total_bw, 2),
        'avg_lat': round(avg_lat, 2),
        'avg_lat_99': round(avg_lat_99, 2),
        'avg_lat_999': round(avg_lat_999, 2),
        'avg_lat_9999': round(avg_lat_9999, 2),
        'avg_lat_max': round(avg_lat_max, 2),
    }