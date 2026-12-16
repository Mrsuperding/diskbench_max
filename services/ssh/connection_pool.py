# -*- coding: utf-8 -*-
"""
节点级 SSH 连接池
前置检查阶段注册连接 → 子任务执行阶段复用 → 轮询期间 keepalive → 采集时无需重连
"""
import threading
import time
import logging
from typing import Optional, Dict

from services.ssh.service import SSHService

logger = logging.getLogger(__name__)


class NodeConnectionPool:
    """节点级 SSH 连接池，支持连接复用、keepalive、自动重建"""

    def __init__(self, log_fn=None):
        self._pool: Dict[int, SSHService] = {}
        self._in_use: set = set()
        self._lock = threading.Lock()
        self._log_fn = log_fn

    def _log(self, msg: str):
        if self._log_fn:
            self._log_fn(msg)
        else:
            logger.info(msg)

    def register(self, node_id: int, ssh: SSHService) -> None:
        """注册已建立的 SSH 连接到池中"""
        with self._lock:
            if node_id in self._pool:
                old = self._pool[node_id]
                try:
                    old.close()
                except Exception:
                    pass
            self._pool[node_id] = ssh
            self._in_use.discard(node_id)
        self._log(f'[ConnPool] node_id={node_id} 连接已注册')

    def get_connection(self, node_id: int, node_info: dict = None) -> Optional[SSHService]:
        """获取节点的 SSH 连接，优先复用池中连接，不可用时自动重建"""
        with self._lock:
            ssh = self._pool.get(node_id)
            if ssh is not None:
                if self._is_alive(ssh):
                    self._in_use.add(node_id)
                    self._log(f'[ConnPool] node_id={node_id} 复用已有连接')
                    return ssh
                else:
                    self._log(f'[ConnPool] node_id={node_id} 连接已断开，尝试重建')
                    try:
                        ssh.close()
                    except Exception:
                        pass
                    del self._pool[node_id]
                    self._in_use.discard(node_id)

        if node_info is None:
            self._log(f'[ConnPool] node_id={node_id} 无连接信息，无法新建')
            return None

        for attempt in range(3):
            try:
                new_ssh = self._build_ssh_from_info(node_info)
                if new_ssh and self._is_alive(new_ssh):
                    with self._lock:
                        self._pool[node_id] = new_ssh
                        self._in_use.add(node_id)
                    self._log(f'[ConnPool] node_id={node_id} 新建连接成功 (attempt={attempt+1})')
                    return new_ssh
            except Exception as e:
                self._log(f'[ConnPool] node_id={node_id} 新建连接失败 (attempt={attempt+1}): {str(e)[:80]}')
            if attempt < 2:
                time.sleep(2 ** attempt)

        self._log(f'[ConnPool] node_id={node_id} 新建连接失败，降级返回 None')
        return None

    def keepalive(self, node_id: int) -> bool:
        """执行轻量级 SSH 命令保活"""
        with self._lock:
            ssh = self._pool.get(node_id)
        if ssh is None:
            return False
        try:
            if not self._is_alive(ssh):
                return False
            rc, _ = ssh.run_command('echo ok', timeout=10)
            return rc == 0
        except Exception:
            return False

    def return_connection(self, node_id: int) -> None:
        """归还连接，标记可用"""
        with self._lock:
            self._in_use.discard(node_id)

    def close_all(self) -> None:
        """关闭所有 SSH 连接"""
        with self._lock:
            for node_id, ssh in self._pool.items():
                try:
                    ssh.close()
                except Exception:
                    pass
            self._pool.clear()
            self._in_use.clear()
        self._log('[ConnPool] 所有连接已关闭')

    def close_node(self, node_id: int) -> None:
        """关闭指定节点的连接"""
        with self._lock:
            ssh = self._pool.pop(node_id, None)
            self._in_use.discard(node_id)
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass

    def _is_alive(self, ssh: SSHService) -> bool:
        """检查 SSH 连接是否存活"""
        try:
            transport = ssh.client.get_transport()
            if transport is None or not transport.is_active():
                return False
            if ssh.shell is not None and ssh.shell.closed:
                return False
            return True
        except Exception:
            return False

    def _build_ssh_from_info(self, node_info: dict) -> SSHService:
        """根据节点信息构建 SSHService（复用 TaskEngine._build_ssh 逻辑）"""
        from models.jump_host import JumpHostModel

        jump_kwargs = {}
        if node_info.get('jump_host_id'):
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
