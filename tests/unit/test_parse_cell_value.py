# -*- coding: utf-8 -*-
"""
单元测试：Excel 单元格值解析器

测试用例编号：UT-EP-001
测试用例名称：单元格值解析器
预置条件：EnvParamService._parse_cell_value 可独立调用
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from services.env_param_service import EnvParamService


class TestParseCellValue:
    """单元格值解析器单元测试"""

    def test_fixed_value_numeric(self):
        """UT-EP-001-a: 固定数值 '614400' → fixed"""
        result = EnvParamService._parse_cell_value('614400')
        assert result['value_type'] == 'fixed'
        assert result['param_value'] == '614400'
        assert result['condition_expr'] is None
        assert result['default_value'] is None

    def test_conditional_value(self):
        """UT-EP-001-b: 条件取值 'true (arm&cpu_core>=128&内存大于300G)\nfalse' → conditional"""
        raw = 'true (arm&cpu_core>=128&内存大于300G)\nfalse'
        result = EnvParamService._parse_cell_value(raw)
        assert result['value_type'] == 'conditional'
        assert result['param_value'] == 'true'
        assert result['condition_expr'] == 'arm&cpu_core>=128&内存大于300G'
        assert result['default_value'] == 'false'

    def test_formula_value(self):
        """UT-EP-001-c: 公式取值含 ${ 变量引用 → formula"""
        raw = 'OSD读带宽 = (p_idx_max_fg_put_throughput * 1024 / 2) / 0.4 / ${单节点OSD实例个数}'
        result = EnvParamService._parse_cell_value(raw)
        assert result['value_type'] == 'formula'
        assert '${' in result['param_value']

    def test_fixed_with_trailing_newline(self):
        """UT-EP-001-d: 尾部换行 '3145728\n' → fixed, 去除换行"""
        result = EnvParamService._parse_cell_value('3145728\n')
        assert result['value_type'] == 'fixed'
        assert result['param_value'] == '3145728'

    def test_conditional_without_default(self):
        """UT-EP-001-e: 条件取值无默认值 'true (arm)' → conditional, default=None"""
        result = EnvParamService._parse_cell_value('true (arm)')
        assert result['value_type'] == 'conditional'
        assert result['param_value'] == 'true'
        assert result['condition_expr'] == 'arm'
        assert result['default_value'] is None

    def test_empty_string(self):
        """UT-EP-001-f: 空字符串 → fixed"""
        result = EnvParamService._parse_cell_value('')
        assert result['value_type'] == 'fixed'
        assert result['param_value'] == ''

    def test_clean_category_name(self):
        """UT-EP-001-g: 大类名去换行"""
        assert EnvParamService._clean_category_name('创池前修改\n配置文件') == '创池前修改配置文件'
        assert EnvParamService._clean_category_name('IDX流控') == 'IDX流控'


if __name__ == '__main__':
    test = TestParseCellValue()
    for method in dir(test):
        if method.startswith('test_'):
            getattr(test, method)()
            print(f'  PASS: {method}')
    print('All parse_cell_value tests passed.')
