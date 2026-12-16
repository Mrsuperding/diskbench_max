# -*- coding: utf-8 -*-
"""
BatchFileReader 单元测试
"""
import unittest
from unittest.mock import MagicMock
from services.ssh.batch_reader import BatchFileReader


class TestBatchFileReader(unittest.TestCase):

    def test_batch_read_success(self):
        ssh = MagicMock()
        ssh.read_files_batch.return_value = {
            '/tmp/dir/fio_log_iops.1.log': 'iops_data',
            '/tmp/dir/fio_log_clat.1.log': 'clat_data',
        }
        result = BatchFileReader.read_files(ssh, '/tmp/dir',
                                            ['fio_log_iops.1.log', 'fio_log_clat.1.log'])
        self.assertEqual(result['fio_log_iops.1.log'], 'iops_data')
        self.assertEqual(result['fio_log_clat.1.log'], 'clat_data')

    def test_batch_read_partial_failure(self):
        ssh = MagicMock()
        ssh.read_files_batch.return_value = {
            '/tmp/dir/fio_log_iops.1.log': 'iops_data',
            '/tmp/dir/fio_log_clat.1.log': None,
        }
        result = BatchFileReader.read_files(ssh, '/tmp/dir',
                                            ['fio_log_iops.1.log', 'fio_log_clat.1.log'])
        self.assertEqual(result['fio_log_iops.1.log'], 'iops_data')
        self.assertIsNone(result['fio_log_clat.1.log'])

    def test_batch_read_empty_filenames(self):
        ssh = MagicMock()
        result = BatchFileReader.read_files(ssh, '/tmp/dir', [])
        self.assertEqual(result, {})

    def test_batch_read_fallback(self):
        ssh = MagicMock()
        delattr(ssh, 'read_files_batch')
        ssh.read_file.side_effect = FileNotFoundError
        result = BatchFileReader.read_files(ssh, '/tmp/dir', ['missing.log'])
        self.assertIsNone(result['missing.log'])


if __name__ == '__main__':
    unittest.main()
