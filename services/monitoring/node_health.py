# -*- coding: utf-8 -*-
"""
节点健康检查服务
后台线程定期轮询所有节点的 SSH 连通性
"""
import threading
import time
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

logger = logging.getLogger(__name__)

HEALTH_CHECK_INTERVAL = 60  # 秒
HEALTH_CHECK_TIMEOUT = 15   # SSH 超时
OFFLINE_THRESHOLD = 3       # 连续失败 N 次标记 offline
MAX_CONCURRENT_CHECKS = 10  # 最大并行检查数


class NodeHealthService:
    def __init__(self):
        self._running = False
        self._stop_event = threading.Event()
        self._thread = None

    def start(self):
        """启动后台健康检查线程"""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._check_loop, name='node-health', daemon=True)
        self._thread.start()
        logger.info('[HealthCheck] 已启动，间隔 %ds', HEALTH_CHECK_INTERVAL)

    def stop(self):
        self._running = False
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=10)
            if self._thread.is_alive():
                logger.warning('[HealthCheck] 线程未在 10s 内退出')

    def _check_loop(self):
        while self._running:
            try:
                self._check_all_nodes()
            except (RuntimeError, SystemExit):
                logger.info('[HealthCheck] 检测到解释器关闭，退出轮询')
                self._running = False
                break
            except Exception as e:
                if 'interpreter shutdown' in str(e).lower():
                    self._running = False
                    break
                logger.error('[HealthCheck] 轮询异常: %s', e)
            self._stop_event.wait(HEALTH_CHECK_INTERVAL)

    def _check_all_nodes(self):
        from models.node import NodeModel
        nodes = NodeModel.get_all()
        if not nodes:
            return

        try:
            with ThreadPoolExecutor(max_workers=MAX_CONCURRENT_CHECKS) as pool:
                pool.map(self._check_single_node, nodes)
        except RuntimeError as e:
            if 'interpreter shutdown' in str(e).lower():
                raise
            logger.warning('[HealthCheck] ThreadPool 异常: %s', e)

    def _check_single_node(self, node):
        from models.database import get_db_connection
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        try:
            from services.task_engine.orchestrator import TaskEngine

            ssh = TaskEngine._build_ssh(node)
            rc, out = ssh.run_command('echo ok', timeout=HEALTH_CHECK_TIMEOUT)
            ssh.close()

            if rc == 0 and 'ok' in out:
                # 成功
                conn = get_db_connection()
                conn.execute("""
                    UPDATE nodes SET ssh_status='online', ssh_fail_count=0,
                    last_ssh_check_at=?, last_ssh_success_at=?, last_ssh_error=NULL
                    WHERE id=?
                """, (now, now, node['id']))
                conn.commit()
                conn.close()
            else:
                self._record_failure(node['id'], f'rc={rc}, out={out[:100]}', now)
        except Exception as e:
            error_msg = str(e)[:200]
            # 区分跳板机错误和目标节点错误
            if node.get('jump_host_id') and 'jump' in error_msg.lower():
                error_msg = f'跳板机不可达: {error_msg}'
            self._record_failure(node['id'], error_msg, now)

    def _record_failure(self, node_id, error_msg, now):
        from models.database import get_db_connection
        conn = get_db_connection()
        c = conn.cursor()
        c.execute('SELECT ssh_fail_count FROM nodes WHERE id=%s', (node_id,))
        row = c.fetchone()
        fail_count = (row['ssh_fail_count'] or 0) + 1 if row else 1

        new_status = 'offline' if fail_count >= OFFLINE_THRESHOLD else None
        if new_status:
            c.execute("""
                UPDATE nodes SET ssh_status='offline', ssh_fail_count=?,
                last_ssh_check_at=?, last_ssh_error=? WHERE id=?
            """, (fail_count, now, error_msg, node_id))
        else:
            c.execute("""
                UPDATE nodes SET ssh_fail_count=?,
                last_ssh_check_at=?, last_ssh_error=? WHERE id=?
            """, (fail_count, now, error_msg, node_id))
        conn.commit()
        conn.close()

    def check_node_now(self, node_id):
        """手动触发单节点检查（API 调用）"""
        from models.node import NodeModel
        node = NodeModel.get_by_id(node_id)
        if not node:
            return {'success': False, 'message': '节点不存在'}
        self._check_single_node(node)
        updated = NodeModel.get_by_id(node_id)
        return {
            'success': True,
            'ssh_status': updated.get('ssh_status', 'unknown'),
            'last_ssh_error': updated.get('last_ssh_error'),
        }


# 全局单例
node_health_service = NodeHealthService()
