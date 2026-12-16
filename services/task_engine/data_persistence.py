# -*- coding: utf-8 -*-
"""
数据持久化模块

封装 v3 采样数据写入 DB + ClickHouse 双写逻辑。
从 orchestrator.py 拆出，TaskEngine 保留实例方法作为转发以保持向后兼容。
"""
import logging
from datetime import timedelta

from models.database import get_db_connection
from services.analytics.clickhouse_client import get_clickhouse_client
from services.task_engine.utils import _log_ch_error_throttled

logger = logging.getLogger(__name__)


def save_v3_samples_to_db(task_id, st, parsed_samples, start_ts, device,
                          log_func=None, lock=None):
    """Save v3 per-second samples to DB + ClickHouse dual-write.

    Called by both run_single_subtask (v3 path) and
    run_merged_node_subtasks (_collect_and_save inner closure).

    Args:
        task_id: task ID
        st: subtask dict (must have 'id', 'node_id')
        parsed_samples: list of sample dicts from FioV3Collector
        start_ts: datetime for timestamp calculation
        device: device string for ClickHouse
        log_func: optional log_func(task_id, message)
        lock: optional threading.Lock for thread-safe DB access

    Returns:
        True if samples were saved, False if skipped (invalid id or empty)
    """
    if not parsed_samples:
        return False
    if not st['id'] or st['id'] <= 0:
        if log_func:
            log_func(task_id, f'[错误] sub_task_id 无效: {st["id"]}，跳过采样存储')
        return False

    def _do_save():
        sample_conn = get_db_connection()
        try:
            sample_conn.execute(
                'DELETE FROM latency_samples WHERE task_node_id = ?', (st['id'],))
            ch_rows = []
            for s in parsed_samples:
                ts = (start_ts + timedelta(seconds=s['second'])).strftime(
                    '%Y-%m-%d %H:%M:%S')
                sample_conn.execute('''
                    INSERT OR REPLACE INTO latency_samples
                    (task_id, task_node_id, node_id, second, timestamp,
                     lat_avg, lat_p99, lat_p999, lat_p9999, lat_max, iops, bw,
                     iops_read, iops_write, bw_read, bw_write, read_lat, write_lat)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?, ?)
                ''', (task_id, st['id'], st['node_id'], s.get('second', 0),
                      ts,
                      s.get('lat_avg', 0),
                      s.get('lat_p99'),
                      s.get('lat_p999'),
                      s.get('lat_p9999'),
                      s.get('lat_max'),
                      (s.get('iops_read') or 0) + (s.get('iops_write') or 0),
                      (s.get('bw_read') or 0) + (s.get('bw_write') or 0),
                      s.get('iops_read') or 0,
                      s.get('iops_write') or 0,
                      s.get('bw_read'),
                      s.get('bw_write'),
                      s.get('read_lat'),
                      s.get('write_lat')))
                ch_rows.append({
                    'second': s.get('second', 0),
                    'timestamp': ts,
                    'lat_avg': s.get('lat_avg') or 0,
                    'lat_p99': s.get('lat_p99'),
                    'lat_p999': s.get('lat_p999'),
                    'lat_p9999': s.get('lat_p9999'),
                    'lat_max': s.get('lat_max'),
                    'iops': (s.get('iops_read') or 0) + (s.get('iops_write') or 0),
                    'bw': (s.get('bw_read') or 0) + (s.get('bw_write') or 0),
                    'iops_read': s.get('iops_read') or 0,
                    'iops_write': s.get('iops_write') or 0,
                    'bw_read': s.get('bw_read'),
                    'bw_write': s.get('bw_write'),
                    'read_lat': s.get('read_lat'),
                    'write_lat': s.get('write_lat'),
                    'node_id': st['node_id'],
                })
            sample_conn.commit()

            # === ClickHouse Dual-Write ===
            try:
                ch_client = get_clickhouse_client()
                if ch_client is not None:
                    ch_count = ch_client.insert_latency_samples(
                        ch_rows, task_id, st['id'], device)
                    actual = ch_client.count_samples('latency_samples', st['id'])
                    if actual == len(ch_rows):
                        sample_conn.execute(
                            "UPDATE task_nodes SET ch_sync_status = 'synced', "
                            "ch_row_count = ? WHERE id = ?",
                            (actual, st['id']))
                        sample_conn.commit()
                    else:
                        sample_conn.execute(
                            "UPDATE task_nodes SET ch_sync_status = 'failed', "
                            "ch_row_count = ? WHERE id = ?",
                            (actual, st['id']))
                        sample_conn.commit()
                        if log_func:
                            log_func(task_id,
                                f"[CH] latency count mismatch: "
                                f"expected {len(ch_rows)}, got {actual}")
            except Exception as e:
                if _log_ch_error_throttled(f"latency write failed: {e}"):
                    if log_func:
                        log_func(task_id, f"[CH] latency write failed: {e}")
                try:
                    sample_conn.execute(
                        "UPDATE task_nodes SET ch_sync_status = 'failed' "
                        "WHERE id = ?", (st['id'],))
                    sample_conn.commit()
                except Exception as e:
                    logger.warning(f'[orchestrator] CH sync status update: {str(e)[:80]}')
        finally:
            sample_conn.close()

    if lock is not None:
        with lock:
            _do_save()
    else:
        _do_save()
    return True


def dual_write_clickhouse(task_id, st, ch_rows, sample_conn, label='', log_func=None):
    """Write samples to ClickHouse and update sync status in DB.

    Args:
        task_id: task ID
        st: subtask dict
        ch_rows: list of row dicts for ClickHouse
        sample_conn: DB connection (already in transaction)
        label: optional label for logging (e.g. 'point 2')
        log_func: optional log_func(task_id, message)
    """
    try:
        ch_client = get_clickhouse_client()
        if ch_client is not None:
            device = st.get('device', '')
            ch_count = ch_client.insert_latency_samples(
                ch_rows, task_id, st['id'], device)
            actual = ch_client.count_samples('latency_samples', st['id'])
            if actual == len(ch_rows):
                sample_conn.execute(
                    "UPDATE task_nodes SET ch_sync_status = 'synced', "
                    "ch_row_count = ? WHERE id = ?",
                    (actual, st['id']))
                sample_conn.commit()
            else:
                sample_conn.execute(
                    "UPDATE task_nodes SET ch_sync_status = 'failed', "
                    "ch_row_count = ? WHERE id = ?",
                    (actual, st['id']))
                sample_conn.commit()
                if log_func:
                    log_func(task_id,
                        f"[CH] latency count mismatch ({label}): "
                        f"expected {len(ch_rows)}, got {actual}")
    except Exception as e:
        if _log_ch_error_throttled(f"latency write failed ({label}): {e}"):
            if log_func:
                log_func(task_id, f"[CH] latency write failed ({label}): {e}")
        try:
            sample_conn.execute(
                "UPDATE task_nodes SET ch_sync_status = 'failed' "
                "WHERE id = ?", (st['id'],))
            sample_conn.commit()
        except Exception as e:
            logger.warning(f'[orchestrator] CH sync status update: {str(e)[:80]}')