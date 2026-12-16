# -*- coding: utf-8 -*-
"""
质量门禁模块

封装数据一致性校验、fidelity 检查、数据合理性门禁等逻辑。
从 orchestrator.py 拆出，TaskEngine 保留实例方法作为转发以保持向后兼容。
"""
import logging

from models.database import get_db_connection
from models.task_node import TaskNodeModel

logger = logging.getLogger(__name__)


def run_quality_gates(task_id, st, sub_summary, fidelity, parser_version, fio_version,
                      log_func=None):
    """Run fidelity check + data sanity gates + update quality result.

    Called by both v3 single-device and merged paths.

    Args:
        task_id: task ID
        st: subtask dict
        sub_summary: summary dict with iops/bw/lat fields
        fidelity: fidelity dict from FioV3Collector
        parser_version: parser version string
        fio_version: tuple (major, minor)
        log_func: optional log_func(task_id, message)
    """
    # Fidelity check
    if fidelity.get('status') == 'fail':
        if log_func:
            log_func(task_id,
                f'[fidelity FAIL] ST{st["id"]}: {fidelity["details"][:3]}')
        TaskNodeModel.update_quality_result(st['id'], 'fail',
            f'raw vs merged fidelity: {fidelity["details"][:200]}',
            parser_version)
    else:
        if log_func:
            log_func(task_id,
                f'[fidelity PASS] ST{st["id"]}: '
                f'{fidelity["checked_points"]} points checked')
        TaskNodeModel.update_quality_result(st['id'], 'pass',
            f'fidelity PASS: {fidelity["checked_points"]} points checked',
            parser_version)

    # Data sanity gates
    lat_max_val = sub_summary.get('lat_max', 0)
    lat_avg_val = sub_summary.get('lat_avg', 0)
    lat_99_val = sub_summary.get('lat_p99', 0)
    lat_999_val = sub_summary.get('lat_p999', 0)

    if lat_max_val is not None and lat_avg_val is not None and lat_max_val > 0:
        if lat_max_val < lat_avg_val:
            if log_func:
                log_func(task_id,
                    f'[门禁] ST{st["id"]} lat_max({lat_max_val:.0f}) '
                    f'< lat_avg({lat_avg_val:.0f})')
            TaskNodeModel.update_quality_result(st['id'], 'fail',
                f'lat_max ({lat_max_val:.1f}) < lat_avg ({lat_avg_val:.1f})',
                parser_version)

    if lat_99_val and lat_999_val and lat_99_val > lat_999_val + 1:
        if log_func:
            log_func(task_id,
                f'[门禁] ST{st["id"]} P99({lat_99_val:.0f}) '
                f'> P999({lat_999_val:.0f})')
        TaskNodeModel.update_quality_result(st['id'], 'fail',
            f'P99 ({lat_99_val:.1f}) > P999 ({lat_999_val:.1f})',
            parser_version)


def check_data_consistency(sub_task_id, task_id):
    """数据一致性校验：交叉验证采样层与汇总层数据。

    检查项：
    1. 采样层 IOPS 中位数 vs 汇总层 IOPS 偏差 < 20%
    2. 采样层 BW 中位数 vs 汇总层 BW 偏差 < 20%
    3. 采样层 lat_avg 均值 vs 汇总层 lat_avg 偏差 < 30%
    4. 采样数据时间连续性（无 >5s 间隙）
    5. 采样层 lat_max 最大值 vs 汇总层 lat_max 偏差 < 10%

    Returns:
        list: 问题描述列表，空列表表示通过
    """
    issues = []
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        # 获取汇总层数据
        cursor.execute(
            'SELECT iops, bw, lat_avg, lat_max FROM task_nodes WHERE id=%s',
            (sub_task_id,))
        summary = cursor.fetchone()
        if not summary:
            return ['子任务记录不存在']

        # 获取采样层数据
        cursor.execute(
            'SELECT second, iops, bw, lat_avg, lat_max '
            'FROM latency_samples WHERE task_node_id=%s ORDER BY second',
            (sub_task_id,))
        samples = cursor.fetchall()

        if not samples or len(samples) < 2:
            return ['采样数据不足（<2条）']

        # 1. IOPS 中位数对比
        iops_values = [s['iops'] for s in samples if s['iops'] is not None]
        if iops_values:
            sorted_iops = sorted(iops_values)
            mid = len(sorted_iops) // 2
            median_iops = sorted_iops[mid] if len(sorted_iops) % 2 == 1 else (sorted_iops[mid - 1] + sorted_iops[mid]) / 2
            summary_iops = float(summary['iops'] or 0)
            if summary_iops > 0 and median_iops > 0:
                deviation = abs(median_iops - summary_iops) / summary_iops
                if deviation > 0.20:
                    issues.append(f'IOPS偏差{deviation:.1%}(采样中位{median_iops:.0f} vs 汇总{summary_iops:.0f})')

        # 2. BW 中位数对比
        bw_values = [s['bw'] for s in samples if s['bw'] is not None]
        if bw_values:
            sorted_bw = sorted(bw_values)
            mid = len(sorted_bw) // 2
            median_bw = sorted_bw[mid] if len(sorted_bw) % 2 == 1 else (sorted_bw[mid - 1] + sorted_bw[mid]) / 2
            summary_bw = float(summary['bw'] or 0)
            if summary_bw > 0 and median_bw > 0:
                deviation = abs(median_bw - summary_bw) / summary_bw
                if deviation > 0.20:
                    issues.append(f'BW偏差{deviation:.1%}(采样中位{median_bw:.1f} vs 汇总{summary_bw:.1f})')

        # 3. lat_avg 均值对比
        lat_values = [s['lat_avg'] for s in samples if s['lat_avg'] is not None and s['lat_avg'] > 0]
        if lat_values:
            avg_lat = sum(lat_values) / len(lat_values)
            summary_lat = float(summary['lat_avg'] or 0)
            if summary_lat > 0 and avg_lat > 0:
                deviation = abs(avg_lat - summary_lat) / summary_lat
                if deviation > 0.30:
                    issues.append(f'lat_avg偏差{deviation:.1%}(采样均值{avg_lat:.1f}us vs 汇总{summary_lat:.1f}us)')

        # 4. 时间连续性检查
        seconds = [s['second'] for s in samples]
        gaps = []
        for i in range(1, len(seconds)):
            gap = seconds[i] - seconds[i - 1]
            if gap > 5:
                gaps.append(f'{seconds[i-1]}→{seconds[i]}(间隔{gap}s)')
        if gaps:
            issues.append(f'时间间隙: {", ".join(gaps[:3])}{"..." if len(gaps) > 3 else ""}')

        # 5. lat_max 对比
        max_values = [s['lat_max'] for s in samples if s['lat_max'] is not None and s['lat_max'] > 0]
        if max_values:
            sample_max = max(max_values)
            summary_max = float(summary['lat_max'] or 0)
            if summary_max > 0 and sample_max > 0:
                deviation = abs(sample_max - summary_max) / summary_max
                if deviation > 0.10:
                    issues.append(f'lat_max偏差{deviation:.1%}(采样最大{sample_max:.1f}us vs 汇总{summary_max:.1f}us)')

    finally:
        conn.close()

    return issues