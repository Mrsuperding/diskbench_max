# -*- coding: utf-8 -*-
"""
TaskLogCollector - 任务完成后收集远端日志文件并打包

核心流程:
1. 任务所有子任务完成后触发
2. 逐子任务串行收集（避免SSH连接风暴）
3. 每个子任务: 重建SSH → ls-1列出文件 → SFTP逐文件读取 → 本地保存
4. 导出iostat数据为CSV
5. tar.gz原子化打包
"""
import os
import json
import time
import logging
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from models.task_log_archive import TaskLogArchiveModel, TaskNodeLogModel
from models.task_node import TaskNodeModel
from services.task_engine.orchestrator import TaskEngine
import config

logger = logging.getLogger(__name__)

SKIP_DEVICE_PREFIXES = ('sda',)

REMOTE_LOG_FILE_PATTERNS = [
    'stdout.log', 'stderr.log', 'fio_json.txt', 'runner.sh', 'job.fio',
    'status_interval.log',
]


class TaskLogCollector:

    def collect_task_logs(self, task_id, sub_tasks, log_func=None):
        """
        收集任务所有子任务的远端日志，打包为tar.gz

        Args:
            task_id: 任务ID
            sub_tasks: 子任务列表（dict with task_node info）
            log_func: 日志函数（TaskEngine._log）
        """
        def _log(msg):
            if log_func:
                log_func(task_id, msg)
            else:
                logger.info(f'[TaskLogCollector] task={task_id} {msg}')

        archive = TaskLogArchiveModel.get_by_task_id(task_id)
        if archive and archive.get('status') == 'completed':
            _log('日志包已存在，跳过收集')
            return

        if not archive:
            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            file_path = os.path.join(config.TASK_LOGS_DIR, f'task_{task_id}_logs_{ts}.tar.gz')
            archive_id = TaskLogArchiveModel.create(task_id, file_path, status='collecting')
        else:
            archive_id = archive['id']
            TaskLogArchiveModel.update_status(archive_id, 'collecting')

        for st in sub_tasks:
            tn_id = st.get('id') or st.get('task_node_id')
            TaskNodeLogModel.create(tn_id, task_id, status='pending')

        temp_dir = tempfile.mkdtemp(prefix=f'task_{task_id}_logs_')
        subtask_dirs = {}
        total_collected = 0
        total_failed = 0

        # 并行收集子任务日志（max_workers=3，避免 SSH 连接风暴）
        def _collect_one(st):
            """单个子任务的收集逻辑（线程安全）"""
            tn_id = st.get('id') or st.get('task_node_id')
            remote_dir = f'/tmp/fio_platform/task_{task_id}/subtask_{tn_id}'
            ssh = None
            try:
                TaskNodeLogModel.update_status(tn_id, task_id, 'collecting')
                ssh = self._build_ssh_for_subtask(st)
                if not ssh:
                    TaskNodeLogModel.update_status(tn_id, task_id, 'failed',
                                                   error_msg='无法构建SSH连接')
                    return tn_id, None, 0
                result = self._collect_subtask_logs(task_id, tn_id, ssh, remote_dir, temp_dir, _log)
                TaskNodeLogModel.update_status(tn_id, task_id, 'completed',
                                               remote_file_count=result.get('file_count', 0),
                                               remote_file_list=json.dumps(result.get('file_list', [])))
                return tn_id, result, 1
            except Exception as e:
                _log(f'子任务 {tn_id} 日志收集失败: {e}')
                TaskNodeLogModel.update_status(tn_id, task_id, 'failed', error_msg=str(e))
                return tn_id, None, -1
            finally:
                if ssh:
                    try:
                        ssh.close()
                    except Exception:
                        pass

        max_workers = min(3, len(sub_tasks)) if sub_tasks else 1
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix=f'log_collect_{task_id}') as executor:
            futures = {executor.submit(_collect_one, st): st for st in sub_tasks}
            for future in as_completed(futures):
                tn_id, result, status_code = future.result()
                if status_code > 0:
                    total_collected += 1
                    if result:
                        subtask_dirs[tn_id] = result['local_dir']
                elif status_code < 0:
                    total_failed += 1

        self._export_iostat_csv(task_id, temp_dir, _log)

        archive_info = TaskLogArchiveModel.get_by_id(archive_id)
        file_path = archive_info['file_path']

        file_count, file_size = self._create_archive(task_id, temp_dir, subtask_dirs, file_path, _log)

        for d in subtask_dirs.values():
            pass

        status = 'completed' if total_collected > 0 else 'failed'
        error_msg = None
        if total_failed > 0:
            error_msg = f'{total_failed}/{len(sub_tasks)} 子任务收集失败'
        TaskLogArchiveModel.update_status(archive_id, status,
                                          file_size=file_size, file_count=file_count,
                                          error_msg=error_msg)
        _log(f'日志收集完成: {total_collected} 成功, {total_failed} 失败, 压缩包={file_path}')

        import shutil
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass

    def _build_ssh_for_subtask(self, sub_task):
        """为子任务构建新的SSH连接"""
        try:
            return TaskEngine._build_ssh(sub_task)
        except Exception as e:
            logger.error(f'构建SSH连接失败: {e}')
            return None

    def _collect_subtask_logs(self, task_id, tn_id, ssh, remote_dir, base_temp_dir, log_func):
        """
        收集单个子任务的远端日志文件

        Returns:
            dict with local_dir, file_count, file_list
        """
        local_dir = os.path.join(base_temp_dir, f'subtask_{tn_id}')
        os.makedirs(local_dir, exist_ok=True)

        rc, output = ssh.run_command(f'ls -1 {remote_dir}/ 2>/dev/null', timeout=15)
        if rc != 0 or not output.strip():
            log_func(f'子任务 {tn_id}: 远端目录 {remote_dir} 为空或不存在')
            return {'local_dir': local_dir, 'file_count': 0, 'file_list': []}

        remote_files = [f.strip() for f in output.strip().split('\n') if f.strip()]
        collected_files = []
        skipped_files = []

        for fname in remote_files:
            if any(fname.startswith(prefix) for prefix in SKIP_DEVICE_PREFIXES):
                continue

            remote_path = f'{remote_dir}/{fname}'
            local_path = os.path.join(local_dir, fname)

            success = False
            for attempt in range(3):
                try:
                    content = ssh.read_file(remote_path, max_size=10*1024*1024)
                    with open(local_path, 'w', encoding='utf-8', errors='replace') as f:
                        f.write(content)
                    collected_files.append(fname)
                    success = True
                    break
                except FileNotFoundError:
                    log_func(f'子任务 {tn_id}: 文件不存在 {remote_path}')
                    skipped_files.append(fname)
                    break
                except Exception as e:
                    if attempt < 2:
                        time.sleep(2 ** attempt)
                    else:
                        log_func(f'子任务 {tn_id}: 读取 {fname} 失败 (3次重试): {e}')
                        skipped_files.append(fname)

        log_func(f'子任务 {tn_id}: 收集 {len(collected_files)} 个文件, 跳过 {len(skipped_files)} 个')
        return {
            'local_dir': local_dir,
            'file_count': len(collected_files),
            'file_list': collected_files,
        }

    def _export_iostat_csv(self, task_id, temp_dir, log_func):
        """从DB导出iostat数据为CSV（流式逐批读取，避免 fetchall 全量加载 OOM）"""
        from models.database import get_db_connection

        conn = get_db_connection()
        row_count = 0
        try:
            headers = ['second', 'timestamp', 'device', 'r_iops', 'w_iops',
                       'r_bw_kbs', 'w_bw_kbs', 'r_await_ms', 'w_await_ms',
                       'await_ms', 'aqu_sz', 'util_pct']
            csv_path = os.path.join(temp_dir, 'iostat_samples.csv')
            with open(csv_path, 'w', encoding='utf-8') as f:
                f.write(','.join(headers) + '\n')
                for row in conn.stream_query('''
                    SELECT second, timestamp, device, r_iops, w_iops,
                           r_bw_kbs, w_bw_kbs, r_await_ms, w_await_ms,
                           await_ms, aqu_sz, util_pct
                    FROM iostat_samples
                    WHERE task_id=?
                    ORDER BY second
                ''', (task_id,)):
                    f.write(','.join(str(row[h] if row.get(h) is not None else '') for h in headers) + '\n')
                    row_count += 1
        finally:
            conn.close()

        if row_count == 0:
            return

        log_func(f'iostat CSV导出: {row_count} 行 -> {csv_path}')

    def _create_archive(self, task_id, temp_dir, subtask_dirs, file_path, log_func):
        """
        将收集的文件打包为tar.gz（原子化写入）

        Returns:
            (file_count, file_size)
        """
        tmp_path = file_path + '.tmp'

        file_count = 0
        try:
            with tarfile.open(tmp_path, 'w:gz') as tar:
                for root, dirs, files in os.walk(temp_dir):
                    for fname in files:
                        full_path = os.path.join(root, fname)
                        arcname = os.path.relpath(full_path, temp_dir)
                        tar.add(full_path, arcname=arcname)
                        file_count += 1

            file_size = os.path.getsize(tmp_path)
            os.replace(tmp_path, file_path)
            log_func(f'压缩包生成: {file_path} ({file_size} bytes, {file_count} 文件)')
            return file_count, file_size
        except Exception as e:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
            raise
