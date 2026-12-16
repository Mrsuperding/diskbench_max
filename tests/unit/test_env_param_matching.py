# -*- coding: utf-8 -*-
"""
单元测试：匹配规则推断器 + 条件取值求值器 + 匹配排序

测试用例编号：UT-EP-002
测试用例名称：匹配规则推断与条件求值
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from services.env_param_service import EnvParamService


class TestInferMatchingRules:
    """匹配规则推断器单元测试"""

    def test_memory_condition(self):
        """UT-EP-002-a: '内存大于300G' → memory_gb>300"""
        rule_json, desc = EnvParamService._infer_matching_rules('大云920B-F1-内存大于300G')
        assert rule_json is not None
        import json
        rules = json.loads(rule_json)
        assert any(r['field'] == 'memory_gb' and r['operator'] == '>' and r['value'] == 300 for r in rules)

    def test_cpu_cores_condition(self):
        """UT-EP-002-b: '104核' → cpu_cores>=104"""
        rule_json, _ = EnvParamService._infer_matching_rules('HCS-x86-104核')
        import json
        rules = json.loads(rule_json)
        assert any(r['field'] == 'cpu_arch' and r['value'] == 'x86_64' for r in rules)
        assert any(r['field'] == 'cpu_cores' and r['operator'] == '>=' and r['value'] == 104 for r in rules)

    def test_arm_128_condition(self):
        """UT-EP-002-c: 'arm-128核' → cpu_arch=aarch64 AND cpu_cores>=128"""
        rule_json, _ = EnvParamService._infer_matching_rules('HCS-arm-128核')
        import json
        rules = json.loads(rule_json)
        assert any(r['field'] == 'cpu_arch' and r['value'] == 'aarch64' for r in rules)
        assert any(r['field'] == 'cpu_cores' and r['operator'] == '>=' and r['value'] == 128 for r in rules)

    def test_ssd_nic_condition(self):
        """UT-EP-002-d: 'SSD-10GE' → disk_type=SSD AND nic_speed=10GE"""
        rule_json, _ = EnvParamService._infer_matching_rules('HCS-SSD-10GE')
        import json
        rules = json.loads(rule_json)
        assert any(r['field'] == 'disk_type' and r['value'] == 'SSD' for r in rules)
        assert any(r['field'] == 'nic_speed' and r['value'] == '10GE' for r in rules)

    def test_no_condition(self):
        """UT-EP-002-e: 'hcs-其他' → 无条件匹配"""
        rule_json, desc = EnvParamService._infer_matching_rules('hcs-其他')
        assert rule_json is None
        assert '无条件' in desc


class TestEvaluateConditionalValue:
    """条件取值求值器单元测试"""

    def test_satisfied(self):
        """UT-EP-002-f: 条件满足 → True"""
        hw = {'cpu_arch': 'aarch64', 'cpu_cores': 128, 'memory_gb': 384}
        cond_expr = 'arm&cpu_core>=128&内存大于300G'
        is_satisfied, error = EnvParamService._evaluate_conditional_value(cond_expr, hw)
        assert is_satisfied is True
        assert error is None

    def test_not_satisfied_arch(self):
        """UT-EP-002-g: 架构不满足 → False"""
        hw = {'cpu_arch': 'x86_64', 'cpu_cores': 128, 'memory_gb': 384}
        cond_expr = 'arm&cpu_core>=128&内存大于300G'
        is_satisfied, error = EnvParamService._evaluate_conditional_value(cond_expr, hw)
        assert is_satisfied is False
        assert error is None

    def test_not_satisfied_cores(self):
        """UT-EP-002-h: 核数不满足 → False"""
        hw = {'cpu_arch': 'aarch64', 'cpu_cores': 64, 'memory_gb': 384}
        cond_expr = 'cpu_core>=128'
        is_satisfied, error = EnvParamService._evaluate_conditional_value(cond_expr, hw)
        assert is_satisfied is False

    def test_missing_info(self):
        """UT-EP-002-i: 硬件信息缺失 → False + error"""
        hw = {'cpu_arch': 'aarch64'}
        cond_expr = 'cpu_core>=128'
        is_satisfied, error = EnvParamService._evaluate_conditional_value(cond_expr, hw)
        assert is_satisfied is False
        assert error is not None

    def test_unknown_condition(self):
        """UT-EP-002-j: 未知条件格式 → False + error"""
        hw = {'cpu_arch': 'aarch64', 'cpu_cores': 128}
        cond_expr = '未知条件>=100'
        is_satisfied, error = EnvParamService._evaluate_conditional_value(cond_expr, hw)
        assert is_satisfied is False
        assert error is not None


class TestEvaluateCondition:
    """单条件评估器单元测试"""

    def test_string_equal(self):
        """UT-EP-002-k: 字符串等于"""
        assert EnvParamService._evaluate_condition('aarch64', '=', 'aarch64') is True
        assert EnvParamService._evaluate_condition('x86_64', '=', 'aarch64') is False

    def test_numeric_ge(self):
        """UT-EP-002-l: 数值大于等于"""
        assert EnvParamService._evaluate_condition(128, '>=', 128) is True
        assert EnvParamService._evaluate_condition(64, '>=', 128) is False

    def test_none_value(self):
        """UT-EP-002-m: 硬件值为 None → False"""
        assert EnvParamService._evaluate_condition(None, '=', 'aarch64') is False


class TestHardwareFieldParsing:
    """硬件信息字段解析单元测试"""

    def test_parse_cpu_arch(self):
        """UT-EP-002-n: CPU 架构解析"""
        assert EnvParamService._parse_hardware_field('cpu_arch', 'aarch64') == 'aarch64'
        assert EnvParamService._parse_hardware_field('cpu_arch', 'x86_64') == 'x86_64'

    def test_parse_cpu_cores(self):
        """UT-EP-002-o: CPU 核数解析"""
        assert EnvParamService._parse_hardware_field('cpu_cores', '128') == 128

    def test_parse_memory(self):
        """UT-EP-002-p: 内存解析"""
        assert EnvParamService._parse_hardware_field('memory_gb', '384') == 384

    def test_parse_nic_speed(self):
        """UT-EP-002-q: 网卡速率解析"""
        assert EnvParamService._parse_hardware_field('nic_speed', '10000Mb/s') == '10GE'
        assert EnvParamService._parse_hardware_field('nic_speed', '25000Mb/s') == '25GE'

    def test_parse_empty(self):
        """UT-EP-002-r: 空输出 → None"""
        assert EnvParamService._parse_hardware_field('cpu_arch', '') is None


if __name__ == '__main__':
    for cls in [TestInferMatchingRules, TestEvaluateConditionalValue, TestEvaluateCondition, TestHardwareFieldParsing]:
        instance = cls()
        for method in dir(instance):
            if method.startswith('test_'):
                getattr(instance, method)()
                print(f'  PASS: {cls.__name__}.{method}')
    print('All env_param unit tests passed.')
