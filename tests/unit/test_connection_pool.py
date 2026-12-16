# -*- coding: utf-8 -*-
"""
NodeConnectionPool 单元测试
"""
import unittest
from unittest.mock import MagicMock, patch, PropertyMock
from services.ssh.connection_pool import NodeConnectionPool


class TestNodeConnectionPool(unittest.TestCase):

    def test_register_and_get(self):
        pool = NodeConnectionPool()
        ssh = MagicMock()
        ssh.client = MagicMock()
        ssh.client.get_transport.return_value.is_active.return_value = True
        ssh.shell = MagicMock()
        ssh.shell.closed = False

        pool.register(1, ssh)
        result = pool.get_connection(1)
        self.assertIsNotNone(result)
        self.assertEqual(result, ssh)

    def test_get_connection_new_build(self):
        pool = NodeConnectionPool()
        node_info = {'host': '1.2.3.4', 'username': 'root', 'password': 'test',
                     'port': 22, 'auth_type': 'password', 'jump_host_id': None}
        with patch('services.ssh.connection_pool.NodeConnectionPool._build_ssh_from_info') as mock_build:
            ssh = MagicMock()
            ssh.client.get_transport.return_value.is_active.return_value = True
            ssh.shell = MagicMock()
            ssh.shell.closed = False
            ssh.run_command.return_value = (0, 'ok')
            mock_build.return_value = ssh
            result = pool.get_connection(1, node_info)
            self.assertIsNotNone(result)

    def test_return_connection(self):
        pool = NodeConnectionPool()
        ssh = MagicMock()
        ssh.client.get_transport.return_value.is_active.return_value = True
        ssh.shell = MagicMock()
        ssh.shell.closed = False
        pool.register(1, ssh)
        pool.get_connection(1)
        pool.return_connection(1)
        # Should be able to get again
        result = pool.get_connection(1)
        self.assertIsNotNone(result)

    def test_close_all(self):
        pool = NodeConnectionPool()
        ssh = MagicMock()
        ssh.client.get_transport.return_value.is_active.return_value = True
        ssh.shell = MagicMock()
        ssh.shell.closed = False
        pool.register(1, ssh)
        pool.close_all()
        # After close_all, get_connection should return None without node_info
        result = pool.get_connection(1)
        self.assertIsNone(result)

    def test_close_node(self):
        pool = NodeConnectionPool()
        ssh = MagicMock()
        ssh.client.get_transport.return_value.is_active.return_value = True
        ssh.shell = MagicMock()
        ssh.shell.closed = False
        pool.register(1, ssh)
        pool.close_node(1)
        result = pool.get_connection(1)
        self.assertIsNone(result)

    def test_keepalive_alive(self):
        pool = NodeConnectionPool()
        ssh = MagicMock()
        ssh.client.get_transport.return_value.is_active.return_value = True
        ssh.shell = MagicMock()
        ssh.shell.closed = False
        ssh.run_command.return_value = (0, 'ok')
        pool.register(1, ssh)
        self.assertTrue(pool.keepalive(1))

    def test_keepalive_dead(self):
        pool = NodeConnectionPool()
        ssh = MagicMock()
        ssh.client.get_transport.return_value.is_active.return_value = True
        ssh.shell = MagicMock()
        ssh.shell.closed = False
        ssh.run_command.return_value = (1, 'fail')
        pool.register(1, ssh)
        self.assertFalse(pool.keepalive(1))

    def test_get_connection_no_node_info(self):
        pool = NodeConnectionPool()
        result = pool.get_connection(1)
        self.assertIsNone(result)


if __name__ == '__main__':
    unittest.main()
