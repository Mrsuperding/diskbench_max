# -*- coding: utf-8 -*-
"""
输出解析器 — 按 regex/json_path 规则从 stdout 提取结构化字段值
"""
import re
import json
import logging

logger = logging.getLogger(__name__)


def parse(stdout_content, output_params_def):
    """按输出参数定义解析 stdout

    Args:
        stdout_content: 脚本 stdout 文本内容
        output_params_def: list of dicts [{"name":..., "parse_rule":..., "description":...}]

    Returns:
        dict: {name: value_or_None}，解析失败字段值为 None
    """
    if not stdout_content or not output_params_def:
        return {}

    result = {}
    for param in output_params_def:
        name = param.get('name', '')
        parse_rule = param.get('parse_rule', '')
        if not name:
            continue

        try:
            if parse_rule.startswith('regex:'):
                pattern = parse_rule[6:]
                result[name] = _parse_regex(stdout_content, pattern)
            elif parse_rule.startswith('json_path:'):
                path = parse_rule[10:]
                result[name] = _parse_json_path(stdout_content, path)
            elif parse_rule == '':
                # 无显式规则 → 使用 OUTPUT_RESULT 块内置解析
                result[name] = _parse_output_result_block(stdout_content, name)
            else:
                logger.warning(f'未知解析规则前缀: {parse_rule}')
                result[name] = None
        except Exception as e:
            logger.warning(f'解析输出参数 {name} 失败: {e}')
            result[name] = None

    return result


def _parse_regex(content, pattern):
    """使用 re.search，返回第一个捕获组

    Args:
        content: 文本内容
        pattern: 正则表达式

    Returns:
        str 或 None
    """
    match = re.search(pattern, content)
    if not match:
        return None
    # 有捕获组则返回第一个捕获组，否则返回整个匹配
    if match.groups():
        return match.group(1)
    return match.group(0)


def _parse_json_path(content, path):
    """先 json.loads，按 . 分割逐层取值

    Args:
        content: JSON 格式文本
        path: 点分隔的路径，如 result.iops

    Returns:
        str 或 None
    """
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        logger.warning(f'JSON 解析失败，path={path}')
        return None

    keys = path.split('.')
    current = data
    for key in keys:
        if isinstance(current, dict):
            if key not in current:
                return None
            current = current[key]
        elif isinstance(current, (list, tuple)):
            try:
                idx = int(key)
                current = current[idx]
            except (ValueError, IndexError):
                return None
        else:
            return None

    return str(current) if current is not None else None


def _parse_output_result_block(content, param_name):
    """从 ===== OUTPUT_RESULT ===== / ===== END_RESULT ===== 块中提取值

    块内格式为 key=value，每行一个。
    如果 param_name 为空或通用名（如 mount_devices），返回整个块的所有键值对拼接；
    否则精确匹配 key 返回对应 value。

    Args:
        content: 脚本 stdout 文本
        param_name: 输出参数名（用于精确匹配）

    Returns:
        str 或 None
    """
    marker_start = '===== OUTPUT_RESULT ====='
    marker_end = '===== END_RESULT ====='

    start_idx = content.find(marker_start)
    if start_idx == -1:
        return None

    end_idx = content.find(marker_end, start_idx)
    if end_idx == -1:
        # 没有 END_RESULT，取到文件末尾
        block = content[start_idx + len(marker_start):]
    else:
        block = content[start_idx + len(marker_start):end_idx]

    # 解析 key=value 对
    kv_pairs = {}
    for line in block.strip().splitlines():
        line = line.strip()
        if '=' in line:
            key, _, value = line.partition('=')
            key = key.strip()
            value = value.strip()
            if key and value:
                kv_pairs[key] = value

    if not kv_pairs:
        return None

    # 精确匹配 key
    if param_name in kv_pairs:
        return kv_pairs[param_name]

    # 通用参数名（如 mount_devices）：返回所有键值对拼接，格式 "key1=value1, key2=value2"
    return ', '.join(f'{k}={v}' for k, v in kv_pairs.items())
