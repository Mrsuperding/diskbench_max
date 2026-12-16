# -*- coding: utf-8 -*-
"""
任务级 SSH 连接池

背景（2026-11-24 性能取证，任务 2026：runtime=60s 的子任务墙钟 92-111s）：
每个子任务新建 SSH 连接（跳板机隧道握手实测 2.6s/次）+ 采集前强制重连，
多子任务任务（如 7 节点 × 10 分区 × 多 IO 模型）纯握手开销累积巨大。

设计：
- 按 (task_id) 持有连接池，按 node_id 复用空闲连接
- checkout：优先取空闲连接并验证存活（run_command 独立 channel，兼作保活），
  空闲池为空或连接已死时新建（带既有重试策略）
- checkin：归还空闲池；被外部 close 过的连接会在下次 checkout 时被
  存活检查过滤并回收，不会泄漏给调用方
- 任务结束（含暂停/取消/失败）由调用方 close_all 收口

约束（教训 #33「采集前必须重建连接」的精神）：checkout 的存活检查保证
拿到的连接是新鲜的；使用中死亡由既有重试逻辑处理（run_command 内建
3 次重连、collector 5 次重试）。
"""
import logging
import threading

logger = logging.getLogger(__name__)


class TaskSSHPool:
    """单任务的 SSH 连接池（按 node_id 复用）"""

    def __init__(self, task_id):
        self.task_id = task_id
        self._lock = threading.Lock()
        self._idle = {}   # node_id -> [ssh, ...] 空闲连接
        self._all = []    # 本池创建过的全部连接（close_all 用）

    def checkout(self, node_info, label=''):
        """取一条该节点的可用连接（优先复用空闲连接并验证存活）"""
        node_id = node_info.get('node_id')
        with self._lock:
            idle = self._idle.get(node_id) or []
            while idle:
                ssh = idle.pop()
                if ssh is None:
                    continue
                try:
                    if ssh.test_connection():
                        return ssh
                except Exception:
                    pass
                try:
                    ssh.close()
                except Exception:
                    pass
        # 空闲池无可用连接 → 新建（沿用既有重试策略）
        from services.task_engine.ssh_factory import SSHFactory
        ssh = SSHFactory.connect_with_retry(
            node_info, task_id=self.task_id, label=label)
        with self._lock:
            self._all.append(ssh)
        return ssh

    def checkin(self, node_id, ssh):
        """归还连接到空闲池（连接已死由下次 checkout 的存活检查回收）"""
        if ssh is None:
            return
        with self._lock:
            self._idle.setdefault(node_id, []).append(ssh)

    def close_all(self):
        """关闭本池全部连接（任务收口时调用）"""
        with self._lock:
            conns, self._all, self._idle = self._all, [], {}
        for ssh in conns:
            try:
                ssh.close()
            except Exception as e:
                logger.warning(f'[ssh_pool] close: {str(e)[:80]}')

    def stats(self):
        with self._lock:
            return {'created': len(self._all),
                    'idle': sum(len(v) for v in self._idle.values())}


class PooledSSHHandle:
    """checkout 的连接句柄：with 结束自动 checkin（异常安全）"""

    def __init__(self, pool, node_info, label=''):
        self._pool = pool
        self._node_info = node_info
        self._label = label
        self.ssh = None

    def __enter__(self):
        self.ssh = self._pool.checkout(self._node_info, label=self._label)
        return self.ssh

    def __exit__(self, exc_type, exc, tb):
        if self.ssh is not None:
            self._pool.checkin(self._node_info.get('node_id'), self.ssh)
            self.ssh = None
        return False
