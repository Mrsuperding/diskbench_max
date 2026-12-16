# -*- coding: utf-8 -*-
"""
统一时间基准工具

所有采集器（iostat、FIO log）入库前统一转成"相对测试开始的整数秒"。
转换逻辑只写一处，被两个采集器共用。

FIO log: 相对测试开始的毫秒偏移 → ÷1000 → 整数秒
iostat:  墙钟时间戳 - 任务开始时间 → 整数秒
"""

from datetime import datetime
from typing import Optional, Union


def parse_timestamp(ts: Union[str, datetime, None]) -> Optional[datetime]:
    """解析 timestamp 字符串，支持多种格式"""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts
    if not isinstance(ts, str):
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M:%S.%f'):
        try:
            return datetime.strptime(ts, fmt)
        except (ValueError, TypeError):
            continue
    return None


def wallclock_to_relative_second(
    sample_ts: Union[str, datetime, None],
    task_start_ts: Union[str, datetime, None]
) -> Optional[int]:
    """墙钟时间戳 → 相对测试开始的整数秒

    用于 iostat 采集器：timestamp 是墙钟时间，需要减去任务开始时间。

    Args:
        sample_ts: 采样点的墙钟时间戳
        task_start_ts: 任务开始时间的墙钟时间戳

    Returns:
        相对秒数（int），或 None（解析失败）
    """
    dt_sample = parse_timestamp(sample_ts)
    dt_start = parse_timestamp(task_start_ts)
    if dt_sample is None or dt_start is None:
        return None
    delta = (dt_sample - dt_start).total_seconds()
    return int(round(delta))


def fio_msec_to_relative_second(msec: Union[int, float, str, None]) -> Optional[int]:
    """FIO log 毫秒偏移 → 相对测试开始的整数秒

    用于 FIO log 采集器：iops.1.log / bw.1.log / clat.1.log 的第一列是毫秒偏移。

    Args:
        msec: FIO log 中的毫秒偏移值

    Returns:
        相对秒数（int），或 None（无效输入）
    """
    if msec is None:
        return None
    try:
        return int(round(float(msec) / 1000))
    except (ValueError, TypeError):
        return None
