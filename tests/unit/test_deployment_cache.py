# -*- coding: utf-8 -*-
"""
DeploymentCache 单元测试
"""
import unittest
from services.fio.deployment_cache import DeploymentCache, NodeDeployInfo


class TestDeploymentCache(unittest.TestCase):

    def test_save_and_get(self):
        cache = DeploymentCache()
        info = NodeDeployInfo(fio_path='/opt/fio', fio_version=(3, 42), ioengine='libaio',
                              checked_at='2026-01-01', devices_ok=['/dev/sdb'])
        cache.save(1, info)
        result = cache.get(1)
        self.assertIsNotNone(result)
        self.assertEqual(result.fio_path, '/opt/fio')
        self.assertEqual(result.fio_version, (3, 42))
        self.assertEqual(result.ioengine, 'libaio')

    def test_get_not_exists(self):
        cache = DeploymentCache()
        self.assertIsNone(cache.get(999))

    def test_has(self):
        cache = DeploymentCache()
        info = NodeDeployInfo(fio_path='fio', fio_version=(3, 42), ioengine='libaio',
                              checked_at='2026-01-01')
        cache.save(1, info)
        self.assertTrue(cache.has(1))
        self.assertFalse(cache.has(2))

    def test_invalidate(self):
        cache = DeploymentCache()
        info = NodeDeployInfo(fio_path='fio', fio_version=(3, 42), ioengine='libaio',
                              checked_at='2026-01-01')
        cache.save(1, info)
        cache.invalidate(1)
        self.assertFalse(cache.has(1))
        self.assertIsNone(cache.get(1))


if __name__ == '__main__':
    unittest.main()
