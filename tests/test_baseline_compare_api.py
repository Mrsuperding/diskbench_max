# -*- coding: utf-8 -*-
"""
基线对比 API 单元测试
"""
import unittest
from unittest.mock import patch, MagicMock
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestBaselineCompareAPI(unittest.TestCase):
    """基线对比 API 测试"""

    @classmethod
    def setUpClass(cls):
        from app import app
        cls.app = app
        cls.client = cls.app.test_client()

    def test_api_compare_versions_missing_params(self):
        """GET /api/baseline-compare/versions - 参数校验"""
        response = self.client.get('/api/baseline-compare/versions')
        self.assertIn(response.status_code, [200, 500])

    def test_api_compare_missing_task_id(self):
        """GET /api/baseline-compare - 缺少 task_id 返回 400"""
        response = self.client.get('/api/baseline-compare?baseline_env_id=1&perf_level=单卷')
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertFalse(data['success'])
        self.assertIn('task_id', data['error'])

    def test_api_compare_missing_baseline_env_id(self):
        """GET /api/baseline-compare - 缺少 baseline_env_id 返回 400"""
        response = self.client.get('/api/baseline-compare?task_id=1&perf_level=单卷')
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertFalse(data['success'])
        self.assertIn('baseline_env_id', data['error'])

    def test_api_compare_missing_perf_level(self):
        """GET /api/baseline-compare - 缺少 perf_level 返回 400"""
        response = self.client.get('/api/baseline-compare?task_id=1&baseline_env_id=1')
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertFalse(data['success'])
        self.assertIn('perf_level', data['error'])

    def test_api_compare_invalid_perf_level(self):
        """GET /api/baseline-compare - 无效的 perf_level 返回 400"""
        response = self.client.get('/api/baseline-compare?task_id=1&baseline_env_id=1&perf_level=无效维度')
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertFalse(data['success'])


if __name__ == '__main__':
    unittest.main()
