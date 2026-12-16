# -*- coding: utf-8 -*-
"""
SSH 工厂模块

封装 SSHService 的构建、带重试的连接、FIO 版本检测等逻辑。
从 orchestrator.py 拆出，TaskEngine 保留静态/实例方法作为转发以保持向后兼容。
"""
import re
import time
import logging

from services.ssh.service import SSHService
from models.database import get_db_connection

logger = logging.getLogger(__name__)

# 任务取消状态常量（从 orchestrator 同步）
TASK_CANCEL_STATES = ('cancelling', 'cancelled', 'stopping', 'force_stopping', 'force_stopped')

# SSH 重试延迟（秒）——与 TaskEngine.SSH_RETRY_DELAYS 保持一致
SSH_RETRY_DELAYS = [10, 20, 40, 60, 60]


class SSHFactory:
    """SSH 连接工厂，封装 SSHService 构建、重试连接、版本检测"""

    @staticmethod
    def build_ssh(node_info):
        """
        从节点信息字典构建 SSHService 实例。
        统一 SSH 连接创建，避免 10+ 处重复的参数组装代码。

        Args:
            node_info: 包含 host, username, password, port, auth_type,
                       key_file_path, key_passphrase, need_ssh2nano,
                       root_method, root_password, jump_host_id 的字典

        Returns:
            SSHService 实例
        """
        jump_kwargs = {}
        if node_info.get('jump_host_id'):
            from models.jump_host import JumpHostModel
            jump = JumpHostModel.get_credentials(node_info['jump_host_id'])
            if jump:
                jump_kwargs = {
                    'jump_host': jump['host'],
                    'jump_port': jump.get('port', 22),
                    'jump_username': jump['username'],
                    'jump_password': jump.get('password', ''),
                    'jump_auth_type': jump.get('auth_type', 'password'),
                    'jump_key_file': jump.get('key_file_path', ''),
                    'jump_key_passphrase': jump.get('key_passphrase', ''),
                }

        return SSHService(
            host=node_info['host'],
            username=node_info['username'],
            password=node_info.get('password', ''),
            port=node_info.get('port', 22),
            auth_type=node_info.get('auth_type', 'password'),
            key_file_path=node_info.get('key_file_path', ''),
            key_passphrase=node_info.get('key_passphrase', ''),
            need_ssh2nano=bool(node_info.get('need_ssh2nano', 0)),
            root_method=node_info.get('root_method', 'none'),
            root_password=node_info.get('root_password', ''),
            **jump_kwargs
        )

    @staticmethod
    def connect_with_retry(node_info, max_attempts=5, task_id=None, label='', log_func=None,
                           retry_delays=None):
        """SSH 连接重试（统一方法，消除 10+ 处重复代码）。

        Args:
            node_info: 节点信息字典（传给 build_ssh）
            max_attempts: 最大重试次数
            task_id: 任务ID（用于日志和取消状态检查）
            label: 日志前缀（如 '[采集重连]'、'[强制停止]'）
            log_func: 可选的日志函数 log_func(task_id, message)
            retry_delays: 重试延迟列表，默认使用 SSH_RETRY_DELAYS

        Returns:
            SSHService 实例

        Raises:
            Exception: 所有重试均失败时
        """
        if retry_delays is None:
            retry_delays = SSH_RETRY_DELAYS
        ssh = None
        for attempt in range(max_attempts):
            # 检查任务是否已被取消（不含暂停），避免取消后仍等 190s 重试
            if task_id is not None:
                try:
                    conn_chk = get_db_connection()
                    ts = conn_chk.execute('SELECT status FROM tasks WHERE id = ?', (task_id,)).fetchone()
                    conn_chk.close()
                    if ts and ts['status'] in TASK_CANCEL_STATES:
                        raise Exception(f"任务已{ts['status']}，中止 SSH 重试")
                except Exception as chk_e:
                    if '任务已' in str(chk_e):
                        raise
                    # 检查本身异常不阻断
            try:
                ssh = SSHFactory.build_ssh(node_info)
                if ssh and ssh.test_connection():
                    break
                if ssh:
                    try:
                        ssh.close()
                    except Exception as e:
                        logger.warning(f'[orchestrator] SSH close: {str(e)[:80]}')
                    ssh = None
                delay = retry_delays[min(attempt, len(retry_delays) - 1)]
                prefix = f'{label} ' if label else ''
                if task_id and log_func:
                    log_func(task_id, f'{prefix}SSH 连接尝试 {attempt+1}/{max_attempts} 失败，{delay}s 后重试...')
                time.sleep(delay)
            except Exception as e:
                if '任务已' in str(e):
                    raise
                # 清理连接失败时已创建的 SSHService 对象（含跳板机连接），避免泄漏
                if ssh:
                    try:
                        ssh.close()
                    except Exception:
                        pass
                    ssh = None
                delay = retry_delays[min(attempt, len(retry_delays) - 1)]
                prefix = f'{label} ' if label else ''
                if task_id and log_func:
                    log_func(task_id, f'{prefix}SSH 连接尝试 {attempt+1}/{max_attempts} 失败: {str(e)[:80]}')
                if attempt < max_attempts - 1:
                    time.sleep(delay)
        if ssh is None:
            host = node_info.get('host', 'unknown')
            raise Exception(f"节点 {host} SSH 连接失败，已重试 {max_attempts} 次")
        return ssh

    @staticmethod
    def detect_fio_version(ssh, fio_path='fio'):
        """
        Detect FIO version on remote node.

        Args:
            ssh: SSHService instance
            fio_path: Path to FIO binary (default: 'fio')

        Returns:
            Tuple (major, minor) e.g., (3, 41) or (2, 1)
        """
        rc, out = ssh.run_command(f'{fio_path} --version 2>/dev/null | head -1', timeout=10)
        if rc != 0:
            return (2, 0)
        # 只匹配第一行，严格从行首开始
        first_line = out.strip().split('\n')[0].strip()
        m = re.match(r'fio-(\d+)\.(\d+)', first_line)
        if m:
            return (int(m.group(1)), int(m.group(2)))
        return (2, 0)