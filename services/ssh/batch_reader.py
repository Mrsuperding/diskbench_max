# -*- coding: utf-8 -*-
"""
SFTP 批量文件读取器
单次 SFTP 会话批量读取远端目录下多个文件，降低采集阶段 SSH 往返次数
"""
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class BatchFileReader:
    """SFTP 批量文件读取器"""

    @staticmethod
    def read_files(ssh, base_dir: str, filenames: List[str]) -> Dict[str, Optional[str]]:
        """
        批量读取远端目录下的多个文件

        Args:
            ssh: SSHService 实例
            base_dir: 远端目录路径（如 /tmp/fio_platform/task_1/subtask_1）
            filenames: 文件名列表（如 ['fio_log_iops.1.log', 'fio_log_clat.1.log']）

        Returns:
            dict: {filename: content_or_None}
        """
        if not filenames:
            return {}

        remote_paths = [f'{base_dir}/{f}' for f in filenames]

        # 优先使用 read_files_batch（单次 SFTP 会话）
        if hasattr(ssh, 'read_files_batch'):
            try:
                raw = ssh.read_files_batch(remote_paths)
                result = {}
                for filename, remote_path in zip(filenames, remote_paths):
                    result[filename] = raw.get(remote_path)
                return result
            except Exception as e:
                logger.warning(f'[BatchFileReader] read_files_batch 失败，降级逐文件读取: {e}')

        # 降级：逐文件调用 read_file
        result = {}
        for filename, remote_path in zip(filenames, remote_paths):
            try:
                result[filename] = ssh.read_file(remote_path)
            except FileNotFoundError:
                result[filename] = None
            except Exception as e:
                logger.warning(f'[BatchFileReader] 读取失败: {remote_path}, error={e}')
                result[filename] = None
        return result
