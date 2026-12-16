# -*- coding: utf-8 -*-
"""
环境归档服务
"""
import json
import os
from datetime import datetime
from config import ARCHIVES_DIR


class ArchiveService:
    """环境归档服务类"""

    @staticmethod
    def save_archive(task_id, environment, results):
        """
        保存环境归档

        Args:
            task_id: 任务ID
            environment: 环境信息字典
            results: 测试结果列表

        Returns:
            归档文件路径
        """
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        filename = f'task_{task_id}_{timestamp}.json'
        filepath = os.path.join(ARCHIVES_DIR, filename)

        archive_data = {
            'task_id': task_id,
            'archived_at': datetime.now().isoformat(),
            'environment': environment,
            'results': results,
        }

        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(archive_data, f, indent=2, ensure_ascii=False)

        return filepath

    @staticmethod
    def load_archive(archive_path):
        """
        加载归档文件

        Args:
            archive_path: 归档文件路径

        Returns:
            归档数据字典
        """
        with open(archive_path, 'r', encoding='utf-8') as f:
            return json.load(f)

    @staticmethod
    def list_archives(task_id=None):
        """
        列出归档文件

        Args:
            task_id: 可选，筛选特定任务ID的归档

        Returns:
            归档文件列表
        """
        archives = []
        for filename in os.listdir(ARCHIVES_DIR):
            if filename.endswith('.json'):
                filepath = os.path.join(ARCHIVES_DIR, filename)
                try:
                    data = ArchiveService.load_archive(filepath)
                    if task_id is None or data.get('task_id') == task_id:
                        archives.append({
                            'filename': filename,
                            'filepath': filepath,
                            'task_id': data.get('task_id'),
                            'archived_at': data.get('archived_at'),
                        })
                except Exception:
                    continue
        return sorted(archives, key=lambda x: x['archived_at'] or '', reverse=True)