# -*- coding: utf-8 -*-
"""矩阵场景展开服务：将多值场景展开为子任务参数列表"""
import itertools


# FIO rw 模式到报告标签的映射
RW_LABELS = {
    'randread': '100R0W_100%Rand',
    'randwrite': '0R100W_100%Rand',
    'read': '100R0W_0%Rand',
    'write': '0R100W_0%Rand',
    'randrw': '70R30W_100%Rand',
    'rw': '70R30W_0%Rand',       # 顺序读写 (非随机)
}

# 报告标签到 FIO rw 模式的反向映射
LABEL_TO_RW = {v: k for k, v in RW_LABELS.items()}


def parse_multi_value(value, default=None):
    """解析逗号分隔的多值字段，返回列表"""
    if not value:
        return [default] if default else []
    s = str(value).strip()
    parts = [p.strip() for p in s.split(',') if p.strip()]
    return parts if parts else ([default] if default else [])


def is_matrix_scenario(scenario):
    """判断是否为矩阵场景（任一维度有多个值）"""
    bs_count = len(parse_multi_value(scenario.get('bs', '')))
    rw_count = len(parse_multi_value(scenario.get('rw', '')))
    iodepth_count = len(parse_multi_value(scenario.get('iodepth', '')))
    return bs_count > 1 or rw_count > 1 or iodepth_count > 1


def expand_scenario(scenario):
    """
    将多值场景展开为子任务配置列表。

    输入: scenario dict，bs/rw/iodepth 可包含逗号分隔的多个值
    输出: list of dict，每个 dict 包含单一 bs/rw/iodepth 组合

    示例:
        scenario = {'bs': '4k,8k', 'rw': 'randread,randwrite', 'iodepth': '1'}
        → [
            {'bs': '4k', 'rw': 'randread', 'iodepth': 1, 'label': '4k_100R0W_100%Rand_1D', 'exec_order': 0},
            {'bs': '4k', 'rw': 'randwrite', 'iodepth': 1, 'label': '4k_0R100W_100%Rand_1D', 'exec_order': 1},
            {'bs': '8k', 'rw': 'randread', 'iodepth': 1, 'label': '8k_100R0W_100%Rand_1D', 'exec_order': 2},
            {'bs': '8k', 'rw': 'randwrite', 'iodepth': 1, 'label': '8k_0R100W_100%Rand_1D', 'exec_order': 3},
          ]
    """
    bs_list = parse_multi_value(scenario.get('bs', ''), default='4k')
    rw_list = parse_multi_value(scenario.get('rw', ''), default='randread')
    iodepth_list = parse_multi_value(scenario.get('iodepth', ''), default='1')

    combos = []
    exec_order = 0

    # 按 bs → rw → iodepth 顺序展开（跟报告格式一致）
    for bs in bs_list:
        for iodepth_str in iodepth_list:
            try:
                iodepth = int(iodepth_str)
            except (ValueError, TypeError):
                iodepth = 1

            for rw in rw_list:
                # 动态生成 randrw 标签（基于 rwmixread）
                if rw == 'randrw':
                    mix = int(scenario.get('rwmixread', 70) or 70)
                    rw_label = f'{mix}R{100-mix}W_100%Rand'
                else:
                    rw_label = RW_LABELS.get(rw, rw)
                label = f'{bs}_{rw_label}_{iodepth}D'

                combos.append({
                    'bs': bs,
                    'rw': rw,
                    'iodepth': iodepth,
                    'label': label,
                    'exec_order': exec_order,
                })
                exec_order += 1

    return combos


def build_io_model_key(sub_task):
    """
    从子任务字典构建IO模型Key。

    字段优先级：fio_bs/fio_rw/fio_iodepth > scenario_bs/scenario_rw/scenario_iodepth

    Args:
        sub_task: dict，包含以下可选字段：
            - fio_bs: str, 展开后的单一bs值（如 "4k"）
            - fio_rw: str, 展开后的单一rw值（如 "randread"）
            - fio_iodepth: int, 展开后的单一iodepth值
            - scenario_bs: str, 场景原始bs值（如 "4k,8k"）
            - scenario_rw: str, 场景原始rw值
            - scenario_iodepth: int/str, 场景原始iodepth值
            - scenario_numjobs: int, 场景numjobs（默认1）

    Returns:
        tuple: (bs: str, rw: str, iodepth: str, numjobs: int)

    Examples:
        >>> build_io_model_key({'fio_bs': '4k', 'fio_rw': 'randread', 'fio_iodepth': 1, 'scenario_numjobs': 1})
        ('4k', 'randread', '1', 1)

        >>> build_io_model_key({'scenario_bs': '4k,8k', 'scenario_rw': 'randread', 'scenario_iodepth': 32})
        ('4k,8k', 'randread', '32', 1)
    """
    bs = sub_task.get('fio_bs', '') or sub_task.get('scenario_bs', '') or ''
    rw = sub_task.get('fio_rw', '') or sub_task.get('scenario_rw', '') or ''
    iodepth = sub_task.get('fio_iodepth', 0) or sub_task.get('scenario_iodepth', 0) or 0
    numjobs = sub_task.get('scenario_numjobs', 1) or 1
    return (bs, rw, str(iodepth), numjobs)


def sort_io_model_keys(keys):
    """
    对IO模型Key列表按规则排序。

    排序规则：
        1. bs 数值升序（4k < 8k < 16k < 1M < 1G）
        2. rw 字典序升序
        3. iodepth 数值升序
        4. numjobs 升序

    Args:
        keys: list of tuple, 每个元素为 build_io_model_key 的返回值

    Returns:
        list: 排序后的Key列表

    Examples:
        >>> sort_io_model_keys([('16k','randread','1',1), ('4k','randread','1',1)])
        [('4k', 'randread', '1', 1), ('16k', 'randread', '1', 1)]
    """
    def _bs_numeric(bs_str):
        if not bs_str:
            return (999999, '')
        bs_lower = bs_str.lower()
        try:
            if bs_lower.endswith('k'):
                return (int(bs_lower[:-1]), bs_str)
            elif bs_lower.endswith('m'):
                return (int(bs_lower[:-1]) * 1024, bs_str)
            elif bs_lower.endswith('g'):
                return (int(bs_lower[:-1]) * 1024 * 1024, bs_str)
            else:
                return (int(bs_lower), bs_str)
        except ValueError:
            return (999999, bs_str)

    return sorted(keys, key=lambda k: (_bs_numeric(k[0]), k[1], int(k[2]) if k[2].isdigit() else 0, k[3]))


def has_comma_residual(bs, rw=None, iodepth=None):
    """
    检测 fio_bs/fio_rw/fio_iodepth 值是否包含逗号残留。

    逗号残留值表明该值未被矩阵展开，直接包含了多个值（如 bs="8k,4k"）。
    正常展开后的子任务，这些字段应为单一值。

    Args:
        bs: str, 块大小值（如 "4k" 或 "8k,4k"）
        rw: str, optional, 读写模式值
        iodepth: str/int, optional, IO深度值

    Returns:
        bool: 任一字段含逗号则返回 True

    Examples:
        >>> has_comma_residual('8k,4k')
        True
        >>> has_comma_residual('4k')
        False
        >>> has_comma_residual('4k', 'randread,randwrite')
        True
        >>> has_comma_residual(None)
        False
    """
    for val in (bs, rw, iodepth):
        if val and ',' in str(val):
            return True
    return False


def get_combo_count(scenario):
    """获取矩阵展开后的子任务数量"""
    bs_count = len(parse_multi_value(scenario.get('bs', ''), default='4k'))
    rw_count = len(parse_multi_value(scenario.get('rw', ''), default='randread'))
    iodepth_count = len(parse_multi_value(scenario.get('iodepth', ''), default='1'))
    return bs_count * rw_count * iodepth_count
