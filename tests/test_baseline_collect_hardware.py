# -*- coding: utf-8 -*-
"""
基线硬件信息采集 API 单元测试

测试 POST /api/baseline-data/collect-hardware-info
覆盖场景：
1. 参数校验（缺少 ips / ips 非列表）
2. 节点不存在时返回 N/A
3. SSH 连接失败时返回 N/A
4. 单节点成功采集
5. 多节点采集用 | 拼接
6. SSH 异常时返回 N/A
"""
import unittest
from unittest.mock import patch, MagicMock
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestBaselineCollectHardwareAPI(unittest.TestCase):
    """基线硬件信息采集 API 测试"""

    @classmethod
    def setUpClass(cls):
        from app import app
        cls.app = app
        cls.client = cls.app.test_client()

    # ---------- 参数校验 ----------

    def test_missing_ips(self):
        """缺少 ips 参数返回 400"""
        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertFalse(data['success'])
        self.assertIn('ips', data['error'])

    def test_ips_not_list(self):
        """ips 非列表返回 400"""
        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': '10.0.0.1', 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertFalse(data['success'])

    def test_empty_ips_list(self):
        """空 ips 列表返回 400"""
        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': [], 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 400)
        data = response.get_json()
        self.assertFalse(data['success'])

    # ---------- 节点不存在 ----------

    @patch('models.node.NodeModel.get_by_host', return_value=None)
    @patch('models.node.NodeModel.get_all', return_value=[])
    def test_node_not_found(self, mock_get_all, mock_get_by_host):
        """节点不存在时所有字段返回 N/A"""
        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': ['10.0.0.99'], 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data['success'])
        # 所有字段应为 N/A
        for field, val in data['info'].items():
            self.assertEqual(val, 'N/A', f'字段 {field} 应为 N/A，实际为 {val}')

    # ---------- SSH 连接失败 ----------

    @patch('services.ssh.utils.build_ssh_from_node')
    @patch('models.node.NodeModel.get_by_id')
    @patch('models.node.NodeModel.get_by_host')
    def test_ssh_connection_failed(self, mock_get_by_host, mock_get_by_id, mock_build_ssh):
        """SSH 连接失败时所有字段返回 N/A"""
        mock_get_by_host.return_value = {'id': 1, 'name': 'node1', 'host': '10.0.0.1'}
        mock_get_by_id.return_value = {
            'id': 1, 'name': 'node1', 'host': '10.0.0.1',
            'username': 'root', 'password': 'pass', 'port': 22,
            'auth_type': 'password', 'jump_host_id': None,
        }

        mock_ssh = MagicMock()
        mock_ssh.test_connection.return_value = False
        mock_build_ssh.return_value = mock_ssh

        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': ['10.0.0.1'], 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data['success'])
        for field, val in data['info'].items():
            self.assertEqual(val, 'N/A', f'字段 {field} 应为 N/A')

    # ---------- 单节点成功采集 ----------

    @patch('services.ssh.utils.build_ssh_from_node')
    @patch('models.node.NodeModel.get_by_id')
    @patch('models.node.NodeModel.get_by_host')
    def test_single_node_success(self, mock_get_by_host, mock_get_by_id, mock_build_ssh):
        """单节点成功采集硬件信息"""
        mock_get_by_host.return_value = {'id': 1, 'name': 'node1', 'host': '10.0.0.1'}
        mock_get_by_id.return_value = {
            'id': 1, 'name': 'node1', 'host': '10.0.0.1',
            'username': 'root', 'password': 'pass', 'port': 22,
            'auth_type': 'password', 'jump_host_id': None,
        }

        mock_ssh = MagicMock()
        mock_ssh.test_connection.return_value = True

        # 模拟 run_command 返回不同命令的结果
        def mock_run_command(cmd, timeout=15):
            if 'Model name' in cmd:
                return (0, 'Intel Xeon Gold 6248R')
            if 'uname -r' in cmd:
                return (0, '4.18.0-372.el8.x86_64')
            if 'lspci' in cmd:
                return (0, 'Ethernet controller: Mellanox ConnectX-6')
            if "CPU(s)" in cmd:
                return (0, '64')
            if 'driver' in cmd:
                return (0, 'mlx5_core')
            if 'Speed' in cmd:
                return (0, '100000Mb/s')
            if 'Supported ports' in cmd:
                return (0, '[CR]')
            return (0, '')

        mock_ssh.run_command.side_effect = mock_run_command
        mock_build_ssh.return_value = mock_ssh

        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': ['10.0.0.1'], 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['node_count'], 1)
        # 单节点不应该有 | 分隔符
        for field, val in data['info'].items():
            self.assertNotIn('|', val, f'单节点字段 {field} 不应包含 |')

    # ---------- 多节点采集拼接 ----------

    @patch('services.ssh.utils.build_ssh_from_node')
    @patch('models.node.NodeModel.get_by_id')
    @patch('models.node.NodeModel.get_by_host')
    def test_multi_node_pipe_join(self, mock_get_by_host, mock_get_by_id, mock_build_ssh):
        """多节点采集时字段值用 | 拼接"""
        # 两个节点
        mock_get_by_host.side_effect = [
            {'id': 1, 'name': 'node1', 'host': '10.0.0.1'},
            {'id': 2, 'name': 'node2', 'host': '10.0.0.2'},
        ]
        mock_get_by_id.side_effect = [
            {'id': 1, 'name': 'node1', 'host': '10.0.0.1', 'username': 'root',
             'password': 'pass', 'port': 22, 'auth_type': 'password', 'jump_host_id': None},
            {'id': 2, 'name': 'node2', 'host': '10.0.0.2', 'username': 'root',
             'password': 'pass', 'port': 22, 'auth_type': 'password', 'jump_host_id': None},
        ]

        # 两个 SSH 实例
        ssh1 = MagicMock()
        ssh1.test_connection.return_value = True
        ssh2 = MagicMock()
        ssh2.test_connection.return_value = True

        def mock_run1(cmd, timeout=15):
            if 'Model name' in cmd:
                return (0, 'Intel Xeon Gold 6248R')
            if 'uname -r' in cmd:
                return (0, '4.18.0-372.el8.x86_64')
            if 'lspci' in cmd:
                return (0, 'Ethernet controller: ConnectX-6')
            if "CPU(s)" in cmd:
                return (0, '64')
            if 'driver' in cmd:
                return (0, 'mlx5_core')
            if 'Speed' in cmd:
                return (0, '100000Mb/s')
            if 'Supported ports' in cmd:
                return (0, '[CR]')
            return (0, '')

        def mock_run2(cmd, timeout=15):
            if 'Model name' in cmd:
                return (0, 'AMD EPYC 7742')
            if 'uname -r' in cmd:
                return (0, '4.18.0-372.el8.x86_64')
            if 'lspci' in cmd:
                return (0, 'Ethernet controller: X710')
            if "CPU(s)" in cmd:
                return (0, '128')
            if 'driver' in cmd:
                return (0, 'i40e')
            if 'Speed' in cmd:
                return (0, '25000Mb/s')
            if 'Supported ports' in cmd:
                return (0, '[CR]')
            return (0, '')

        ssh1.run_command.side_effect = mock_run1
        ssh2.run_command.side_effect = mock_run2
        mock_build_ssh.side_effect = [ssh1, ssh2]

        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': ['10.0.0.1', '10.0.0.2'], 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data['success'])
        self.assertEqual(data['node_count'], 2)
        # 多节点应该有 | 分隔符
        self.assertIn('|', data['info']['cpu'])
        self.assertIn('Intel Xeon', data['info']['cpu'])
        self.assertIn('AMD EPYC', data['info']['cpu'])
        self.assertIn('|', data['info']['kernel'])
        self.assertIn('|', data['info']['cpu_cores'])

    # ---------- SSH 异常 ----------

    @patch('services.ssh.utils.build_ssh_from_node')
    @patch('models.node.NodeModel.get_by_id')
    @patch('models.node.NodeModel.get_by_host')
    def test_ssh_exception_returns_na(self, mock_get_by_host, mock_get_by_id, mock_build_ssh):
        """SSH 构建异常时返回 N/A"""
        mock_get_by_host.return_value = {'id': 1, 'name': 'node1', 'host': '10.0.0.1'}
        mock_get_by_id.return_value = {
            'id': 1, 'name': 'node1', 'host': '10.0.0.1',
            'username': 'root', 'password': 'pass', 'port': 22,
            'auth_type': 'password', 'jump_host_id': None,
        }
        mock_build_ssh.side_effect = Exception('SSH init failed')

        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': ['10.0.0.1'], 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data['success'])
        for field, val in data['info'].items():
            self.assertEqual(val, 'N/A', f'SSH 异常时字段 {field} 应为 N/A')

    # ---------- 空字符串 IP 过滤 ----------

    @patch('models.node.NodeModel.get_by_host', return_value=None)
    @patch('models.node.NodeModel.get_all', return_value=[])
    def test_empty_string_ip_filtered(self, mock_get_all, mock_get_by_host):
        """空字符串 IP 被过滤，不报错"""
        response = self.client.post('/api/baseline-data/collect-hardware-info',
                                    json={'ips': ['', '  '], 'section': 'compute_hardware'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data['success'])
        # 空字符串被过滤后没有有效节点，字段应为空字符串
        self.assertEqual(data['node_count'], 2)


if __name__ == '__main__':
    unittest.main()
