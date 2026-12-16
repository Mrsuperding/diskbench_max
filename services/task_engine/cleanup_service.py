# -*- coding: utf-8 -*-
"""
清理服务模块

封装远端文件清理、设备锁释放、任务级最终清理等逻辑。
从 orchestrator.py 拆出，TaskEngine 保留实例方法作为转发以保持向后兼容。
"""
import os
import threading
import logging

from models.task_node import TaskNodeModel
import config

logger = logging.getLogger(__name__)


def cleanup_remote_files(ssh, st, status='completed', log_func=None):
    """远端文件清理（仅记录状态，不执行清理）。
    实际清理由 StartupRecovery 按 REMOTE_LOG_RETENTION_DAYS 统一执行。

    Args:
        ssh: SSH 连接（保留参数，当前不执行实际清理）
        st: 子任务字典
        status: 子任务状态
        log_func: 可选的日志函数 log_func(task_id, message)
    """
    try:
        sub_task_id = st.get('id', 'unknown')
        retention_days = config.REMOTE_LOG_RETENTION_DAYS
        if log_func:
            log_func(st.get('task_id'),
                f'[清理] subtask {sub_task_id}: {status}，远端文件保留 {retention_days} 天，由定时清理统一处理')
    except Exception as e:
        if log_func:
            log_func(st.get('task_id'), f'[清理] subtask {st.get("id", "unknown")}: 记录失败 - {e}')


def release_locks_and_cleanup(task_id, dlm, node_id, devices,
                              ssh, st_or_sts, status='completed',
                              cleanup=True, close_ssh=True, log_func=None):
    """Release device locks and cleanup remote files.

    Args:
        task_id: task ID
        dlm: device lock manager
        node_id: node ID
        devices: list of device strings
        ssh: SSH connection (may be None)
        st_or_sts: single st dict or list of st dicts
        status: 'completed' or 'failed'
        cleanup: if True, cleanup remote files (default True)
        close_ssh: if True, close ssh after cleanup (default True)
        log_func: optional log_func(task_id, message)
    """
    # Release all device locks
    for single_device in devices:
        try:
            dlm.release(node_id, single_device, task_id)
            if log_func:
                log_func(task_id,
                    f'设备锁释放: {single_device}@node_{node_id}')
        except Exception as e:
            logger.warning(f'[orchestrator] device lock release: {str(e)[:80]}')

    # Cleanup remote files
    if cleanup and ssh:
        sts = st_or_sts if isinstance(st_or_sts, list) else [st_or_sts]
        try:
            for st in sts:
                cleanup_remote_files(ssh, st, status, log_func=log_func)
        except Exception as e:
            logger.warning(f'[orchestrator] remote file cleanup: {str(e)[:80]}')
    if close_ssh and ssh:
        try:
            ssh.close()
        except Exception as e:
            logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')


def safe_rm_dir(ssh, dir_path, log_func=None):
    """安全删除远端目录：仅允许删除 subtask_dir 或 node_dir。
    禁止直接 rm -rf task_dir。对目录内容执行 rm -rf，然后对目录本身执行 rmdir。

    Args:
        ssh: SSH 连接
        dir_path: 远端目录路径
        log_func: 可选的日志函数 log_func(task_id, message)
    """
    if not dir_path or not isinstance(dir_path, str):
        return
    # 只允许删除 subtask_*/node_* 级别的目录
    basename = os.path.basename(dir_path.rstrip('/'))
    if not (basename.startswith('subtask_') or basename.startswith('node_')):
        if log_func:
            log_func(None, f'[清理] 跳过非法路径删除: {dir_path}')
        return

    try:
        # rm -rf 目录内容，然后 rmdir 目录本身
        ssh.exec_command(f'rm -rf {dir_path}/* {dir_path}/.* 2>/dev/null || true', timeout=30)
        ssh.exec_command(f'rmdir {dir_path}', timeout=10)
    except Exception as e:
        if log_func:
            log_func(None, f'[清理] 删除目录 {dir_path} 失败: {e}')


def finalize_task_cleanup(task_id, sub_tasks, group_errors, all_results, log_func=None):
    """Task 级最终清理函数（新模式）。
    在所有 group、所有 subtask 都执行结束、采集结束、DB 状态写入之后调用。
    不再立即删除远端文件，统一由 StartupRecovery 按保留天数清理。

    Args:
        task_id: 任务 ID
        sub_tasks: 子任务列表
        group_errors: 分组错误列表
        all_results: 所有子任务结果列表
        log_func: 可选的日志函数 log_func(task_id, message)
    """
    task_dir = f'/tmp/fio_platform/task_{task_id}'
    retention_days = config.REMOTE_LOG_RETENTION_DAYS
    task_has_failure = any(group_errors) or any(
        r.get('status') == 'failed' or r.get('iops', 0) == 0
        for r in all_results
    )

    status_desc = '存在失败/异常' if task_has_failure else '全部成功'
    if log_func:
        log_func(task_id,
            f'[清理] task_dir {task_dir} 保留 {retention_days} 天（{status_desc}），由定时清理统一处理')

    for st in sub_tasks:
        try:
            TaskNodeModel.update_remote_debug_dir(st['id'], task_dir)
        except Exception as e:
            logger.warning(f'[orchestrator] remote cleanup update: {str(e)[:80]}')

    from services.log_collection.collector import TaskLogCollector
    collector = TaskLogCollector()
    t = threading.Thread(daemon=True, target=collector.collect_task_logs,
                         args=(task_id, sub_tasks, log_func), name=f'log_collect_{task_id}')
    t.start()
    if log_func:
        log_func(task_id, '[日志收集] 异步日志收集已启动')


def finalize_task_cleanup_legacy(task_id, task_nodes, errors, results, log_func=None):
    """Task 级最终清理函数（旧模式）。
    不再立即删除远端文件，统一由 StartupRecovery 按保留天数清理。

    Args:
        task_id: 任务 ID
        task_nodes: 任务节点列表
        errors: 错误列表
        results: 结果列表
        log_func: 可选的日志函数 log_func(task_id, message)
    """
    task_dir = f'/tmp/fio_platform/task_{task_id}'
    retention_days = config.REMOTE_LOG_RETENTION_DAYS

    task_has_failure = any(errors) or len(results) < len(task_nodes)
    status_desc = '存在失败' if task_has_failure else '全部成功'
    if log_func:
        log_func(task_id,
            f'[清理] task_dir {task_dir} 保留 {retention_days} 天（{status_desc}），由定时清理统一处理')