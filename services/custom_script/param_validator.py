# -*- coding: utf-8 -*-
"""
参数校验器 — 脚本名称、参数定义、执行参数的格式校验
"""
import re
import shlex
import logging

logger = logging.getLogger(__name__)

# 名称字符集：英文/数字/下划线/连字符 + 中文（CJK 统一表意文字）
# CJK 基本区 U+4E00-U+9FFF、扩展A区 U+3400-U+4DBF、扩展B区 U+20000-U+2A6DF
# 注意：连字符需转义 \- 避免被解释为范围；PARAM_NAME_PATTERN 保持纯英文（参数名用作 shell 变量名，禁止中文）
NAME_PATTERN = re.compile(r'^[a-zA-Z0-9_\-\u4e00-\u9fff\u3400-\u4dbf\U00020000-\U0002a6df]+$')
PARAM_NAME_PATTERN = re.compile(r'^[a-zA-Z0-9_]+$')
VALID_INPUT_TYPES = {'string', 'integer', 'float', 'boolean'}
VALID_PARSE_RULE_PREFIXES = {'regex:', 'json_path:'}


def validate_script_name(name):
    """校验脚本名称规范（支持中文）+长度<=64

    Returns:
        None(通过) 或 错误信息字符串
    """
    if not name:
        return '脚本名称不能为空'
    if len(name) > 64:
        return '脚本名称长度不能超过64个字符'
    if not NAME_PATTERN.match(name):
        return '脚本名称仅支持中文、英文字母、数字、下划线和连字符'
    return None


def validate_params(input_params, output_params):
    """校验输入/输出参数定义

    Args:
        input_params: list of dicts [{"name":..., "type":..., "default":..., "description":...}]
        output_params: list of dicts [{"name":..., "parse_rule":..., "description":...}]

    Returns:
        None(通过) 或 错误信息字符串
    """
    if input_params is None:
        input_params = []
    if output_params is None:
        output_params = []

    # 输入参数校验
    input_names = set()
    for p in input_params:
        pname = p.get('name', '')
        if not pname:
            return '输入参数名称不能为空'
        if not PARAM_NAME_PATTERN.match(pname):
            return f'输入参数名称仅支持英文字母、数字和下划线: {pname}'
        if pname in input_names:
            return f'输入参数名称不能重复: {pname}'
        input_names.add(pname)

        ptype = p.get('type', 'string')
        if ptype not in VALID_INPUT_TYPES:
            return f'不支持的参数类型: {ptype}，合法类型: {", ".join(sorted(VALID_INPUT_TYPES))}'

    # 输出参数校验
    output_names = set()
    for p in output_params:
        pname = p.get('name', '')
        if not pname:
            return '输出参数名称不能为空'
        if not PARAM_NAME_PATTERN.match(pname):
            return f'输出参数名称仅支持英文字母、数字和下划线: {pname}'
        if pname in output_names:
            return f'输出参数名称不能重复: {pname}'
        output_names.add(pname)

        parse_rule = p.get('parse_rule', '')
        if not parse_rule:
            return f'输出参数 {pname} 必须指定解析规则'
        has_valid_prefix = any(parse_rule.startswith(prefix) for prefix in VALID_PARSE_RULE_PREFIXES)
        if not has_valid_prefix:
            return f'输出参数 {pname} 的解析规则必须以 regex: 或 json_path: 开头'

    return None


def validate_input_values(input_params_def, input_values):
    """校验必填参数、类型转换合法性

    Args:
        input_params_def: list of dicts（参数定义）
        input_values: dict（用户填写的参数值）

    Returns:
        None(通过) 或 错误信息字符串
    """
    if input_params_def is None:
        input_params_def = []
    if input_values is None:
        input_values = {}

    for p in input_params_def:
        pname = p.get('name', '')
        ptype = p.get('type', 'string')
        default_val = p.get('default', '')
        value = input_values.get(pname)

        # 必填校验
        if value is None or value == '':
            if default_val is None:
                return f'参数 {pname} 为必填项'
            # 使用默认值
            continue

        # 类型转换校验
        if ptype == 'integer':
            try:
                int(value)
            except (ValueError, TypeError):
                return f'参数 {pname} 的值必须是整数: {value}'
        elif ptype == 'float':
            try:
                float(value)
            except (ValueError, TypeError):
                return f'参数 {pname} 的值必须是浮点数: {value}'
        elif ptype == 'boolean':
            if str(value).lower() not in ('true', 'false', '1', '0', 'yes', 'no'):
                return f'参数 {pname} 的值必须是布尔类型: {value}'

    return None


def validate_execution_name(name):
    """校验执行名称规范（支持中文）+长度<=64"""
    if not name:
        return '执行名称不能为空'
    if len(name) > 64:
        return '执行名称长度不能超过64个字符'
    if not NAME_PATTERN.match(name):
        return '执行名称仅支持中文、英文字母、数字、下划线和连字符'
    return None


def validate_timeout(timeout):
    """校验超时范围 10~86400"""
    if timeout is None:
        return '超时时间不能为空'
    try:
        t = int(timeout)
    except (ValueError, TypeError):
        return '超时时间必须是整数'
    if t < 10:
        return '超时时间最小为 10 秒'
    if t > 86400:
        return '超时时间最大为 86400 秒（24小时）'
    return None


def shell_escape(value):
    """对参数值进行 shell 转义防止注入（使用 shlex.quote）"""
    return shlex.quote(str(value))
