# -*- coding: utf-8 -*-
"""
任务引擎工具函数模块

包含 FIO 输出存储/加载、CH 错误日志节流、IO 模型标签构建等纯函数。
"""
import os
import time
import logging

from services.analytics.scenario_expander import RW_LABELS

logger = logging.getLogger(__name__)

# CH 错误日志节流：同一错误前缀 60 秒内只打印一次
_ch_error_last_log = {}


def _log_ch_error_throttled(msg, interval=60):
    """同一错误 60 秒内只打印一次  节流"""
    key = msg[:50]
    now = time.time()
    if key not in _ch_error_last_log or now - _ch_error_last_log[key] > interval:
        _ch_error_last_log[key] = now
        return True
    return False


def _save_fio_output(sub_task_id, content):
    """将 FIO 输出保存到文件而非数据库"""
    output_dir = os.path.join('data', 'fio_outputs')
    os.makedirs(output_dir, exist_ok=True)
    filepath = os.path.join(output_dir, f'{sub_task_id}.txt')
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(content)
    return filepath


def _load_fio_output(sub_task):
    """从文件或数据库读取 FIO 输出"""
    fio_output = sub_task.get('fio_output', '') or ''
    if fio_output.startswith('file://'):
        filepath = fio_output[7:]
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                return f.read()
        except Exception:
            return ''
    return fio_output  # 向后兼容：旧数据仍在 DB 中


def build_model_label(group, bs, rw, iodepth_str):
    """构建 IO 模型标签：{N}VM_{M}VOL_{bs}_{rw_label}_{iodepth}D

    Args:
        group: 同组子任务列表（用于统计 VM/VOL 数量）
        bs: 块大小（如 4k, 32k）
        rw: FIO rw 模式（如 randread, randrw）
        iodepth_str: IO 深度字符串
    """
    rw_label = RW_LABELS.get(rw, rw)

    # 动态生成 randrw 标签（基于 rwmixread）
    if rw == 'randrw':
        mix = 70  # 默认值
        if group:
            mix = int(group[0].get('rwmixread', 70) or 70)
        rw_label = f'{mix}R{100-mix}W_100%Rand'

    # 计算 VM 数（不同 node_id 的数量）
    vm_count = len(set(st['node_id'] for st in group)) if group else 1

    # 计算 VOL 数（每个子任务的设备数量，取最大值）
    vol_count = 1
    if group:
        vol_count = max(
            len([d for d in st.get('device', '').split(',') if d.strip()])
            for st in group
        )

    return f'{vm_count}VM_{vol_count}VOL_{bs}_{rw_label}_{iodepth_str}D'