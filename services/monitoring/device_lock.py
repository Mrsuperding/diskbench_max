# -*- coding: utf-8 -*-
"""
设备互斥锁管理器 — 基于 DB 的 TTL 锁（线程安全）

用于保证同一设备在同一时间只能被一个 task 使用。
单例模式，全局共享状态。

锁默认 90 秒过期（ttl_sec=90），持有者每 20~30 秒续租一次。
续租失败（锁已被判定死亡并被抢占）时任务应主动中止，避免数据竞争。

DB 表 device_locks:
    PRIMARY KEY (node_id, device) — 同一设备只有一把锁
    expires_at — 过期时间，过期后可被其他任务抢占
    owner_task_id — 持有者 task_id，release/renew 时校验身份

所有 SQL 用 ? 占位符，MySQLCursorWrapper 自动转 ? → %s。
acquire/renew/release 全部用单条原子 SQL，不用"先 SELECT 再 UPDATE"。
"""
import threading
import time


class DeviceLockManager:
    """设备锁管理器（单例，基于 DB TTL）"""

    _instance = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        # 防止重复初始化
        if hasattr(self, '_initialized') and self._initialized:
            return
        self._initialized = True
        # 确保 DB 表存在
        self.ensure_table()

    # ------------------------------------------------------------------
    # DB 表创建（幂等）
    # ------------------------------------------------------------------

    @staticmethod
    def ensure_table():
        """创建 device_locks 表（IF NOT EXISTS，幂等）。

        在 get_device_lock_manager() 首次调用时执行。
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS device_locks (
                    node_id INT NOT NULL,
                    device VARCHAR(100) NOT NULL,
                    owner_task_id INT NOT NULL,
                    expires_at DATETIME NOT NULL,
                    PRIMARY KEY (node_id, device)
                ) ROW_FORMAT=DYNAMIC
            """)
            conn.commit()
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            print(f"[DeviceLock] ensure_table failed: {e}", flush=True)
        finally:
            if conn:
                conn.close()

    # ------------------------------------------------------------------
    # acquire — 获取设备锁（带重试 + stale check）
    # ------------------------------------------------------------------

    def acquire(self, node_id, device, task_id, ttl_sec=90,
                timeout=300, retry_interval=30):
        """
        获取设备锁（带重试机制 + TTL 过期自动抢占）

        原子操作（INSERT ... ON DUPLICATE KEY UPDATE）：
        - 若锁不存在 → 插入新锁
        - 若锁存在但已过期（expires_at < NOW()）→ 覆盖
        - 若锁存在且 owner_task_id == task_id → 续租（同 task 重入）
        - 若锁存在且未过期且 owner != task_id → 不覆盖，返回失败

        重试循环中额外做 stale check：若持有者 task 已终态，
        强制覆盖（DELETE + INSERT），让新 task 能 acquire 成功。

        Args:
            node_id: 节点 ID
            device: 设备路径（如 /dev/sdb）
            task_id: 任务 ID
            ttl_sec: 锁 TTL（秒），默认 90
            timeout: 总超时时间（秒），默认 300
            retry_interval: 重试间隔（秒），默认 30

        Returns:
            (success: bool, message: str)
        """
        start_time = time.time()

        while True:
            elapsed = time.time() - start_time
            if elapsed >= timeout:
                # 超时，查询当前持有者用于错误消息
                occupied_by = self._get_owner(node_id, device)
                if occupied_by is not None:
                    return False, (
                        f"设备 {device}@node_{node_id} 被 task {occupied_by} 占用，"
                        f"等待 {timeout}s 超时"
                    )
                else:
                    # 极端情况：最后一次尝试时锁刚好被释放了，再试一次
                    success, msg = self._try_acquire_once(
                        node_id, device, task_id, ttl_sec)
                    if success:
                        return True, msg
                    return False, (
                        f"设备 {device}@node_{node_id} 获取锁超时（{timeout}s）"
                    )

            # 尝试原子获取
            success, msg = self._try_acquire_once(node_id, device, task_id, ttl_sec)
            if success:
                return True, msg

            # 获取失败 → 检查持有者是否 stale
            occupied_by = self._get_owner(node_id, device)
            if occupied_by is not None and occupied_by != task_id:
                if self._is_task_terminal(occupied_by):
                    # 持有者已终态 → 强制覆盖
                    override_ok = self._force_override(
                        node_id, device, task_id, ttl_sec, occupied_by)
                    if override_ok:
                        return True, (
                            f"设备 {device}@node_{node_id} stale lock 覆盖"
                            f"（原 task {occupied_by} 已终态），新 task {task_id}。"
                        )

            # 等待后重试
            remaining = timeout - (time.time() - start_time)
            if remaining <= 0:
                continue  # 下次循环会触发超时
            wait_time = min(retry_interval, remaining)
            time.sleep(wait_time)

    def _try_acquire_once(self, node_id, device, task_id, ttl_sec):
        """单次原子获取尝试。

        使用 INSERT ... ON DUPLICATE KEY UPDATE 实现原子操作：
        - 锁不存在 → INSERT 成功
        - 锁存在但过期 → UPDATE 覆盖
        - 锁存在且 owner == task_id → 续租
        - 锁存在且未过期且 owner != task_id → 不修改

        执行后 SELECT 验证 owner_task_id 是否为当前 task_id。
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            # 原子 SQL：INSERT 或 ON DUPLICATE KEY UPDATE
            # CASE 逻辑：仅在过期或 owner 匹配时才覆盖
            cursor.execute("""
                INSERT INTO device_locks (node_id, device, owner_task_id, expires_at)
                VALUES (?, ?, ?, DATE_ADD(NOW(), INTERVAL ? SECOND))
                ON DUPLICATE KEY UPDATE
                    owner_task_id = CASE
                        WHEN expires_at < NOW() OR owner_task_id = ?
                        THEN ?
                        ELSE owner_task_id
                    END,
                    expires_at = CASE
                        WHEN expires_at < NOW() OR owner_task_id = ?
                        THEN DATE_ADD(NOW(), INTERVAL ? SECOND)
                        ELSE expires_at
                    END
            """, (node_id, device, task_id, ttl_sec,
                  task_id, task_id, task_id, ttl_sec))
            conn.commit()

            # 验证是否真正获得了锁
            cursor.execute(
                "SELECT owner_task_id FROM device_locks WHERE node_id = ? AND device = ?",
                (node_id, device))
            row = cursor.fetchone()

            if row is not None:
                owner = row['owner_task_id'] if isinstance(row, dict) else row[0]
                if owner == task_id:
                    return True, (
                        f"设备 {device}@node_{node_id} 已锁定（task {task_id}，TTL {ttl_sec}s）"
                    )

            return False, f"设备 {device}@node_{node_id} 被其他任务占用"
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            print(f"[DeviceLock] acquire failed: {e}", flush=True)
            return False, f"设备 {device}@node_{node_id} 获取锁异常: {e}"
        finally:
            if conn:
                conn.close()

    def _force_override(self, node_id, device, task_id, ttl_sec, expected_owner):
        """强制覆盖 stale lock（持有者已终态）。

        先 DELETE 再 INSERT，在事务中执行。
        expected_owner 用于 double-check：DELETE 时加 owner 条件，
        如果 rowcount==0 说明锁状态在检查期间已变，不覆盖。
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            # Double-check: 只删 expected_owner 持有的锁
            cursor.execute(
                "DELETE FROM device_locks WHERE node_id = ? AND device = ? AND owner_task_id = ?",
                (node_id, device, expected_owner))
            deleted = cursor.rowcount

            if deleted == 0:
                # 锁状态已变（可能已被释放或被其他 task 抢占），不覆盖
                # 让外层 acquire 循环重新尝试
                conn.rollback()
                return False

            # 插入新锁
            cursor.execute("""
                INSERT INTO device_locks (node_id, device, owner_task_id, expires_at)
                VALUES (?, ?, ?, DATE_ADD(NOW(), INTERVAL ? SECOND))
            """, (node_id, device, task_id, ttl_sec))
            conn.commit()
            return True
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            print(f"[DeviceLock] _force_override failed: {e}", flush=True)
            return False
        finally:
            if conn:
                conn.close()

    def _get_owner(self, node_id, device):
        """查询当前锁的持有者 task_id（未过期锁）。

        Returns:
            int | None: 持有者 task_id，锁不存在或已过期返回 None
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT owner_task_id FROM device_locks "
                "WHERE node_id = ? AND device = ? AND expires_at > NOW()",
                (node_id, device))
            row = cursor.fetchone()
            if row is None:
                return None
            return row['owner_task_id'] if isinstance(row, dict) else row[0]
        except Exception as e:
            print(f"[DeviceLock] _get_owner failed: {e}", flush=True)
            return None
        finally:
            if conn:
                conn.close()

    # ------------------------------------------------------------------
    # renew — 续租
    # ------------------------------------------------------------------

    def renew(self, node_id, device, task_id, ttl_sec=90):
        """
        续租设备锁（延长 expires_at）

        原子 SQL：仅当 owner_task_id 匹配时才更新。
        不检查 expires_at > NOW()——长稳任务 SSH 断连期间锁可能过期，
        恢复后应能续租，而不是判定锁丢失。

        Args:
            node_id: 节点 ID
            device: 设备路径
            task_id: 任务 ID
            ttl_sec: 新的 TTL（秒），默认 90

        Returns:
            bool: True 续租成功，False 续租失败（锁已被其他任务抢占）
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE device_locks
                SET expires_at = DATE_ADD(NOW(), INTERVAL ? SECOND)
                WHERE node_id = ? AND device = ?
                  AND owner_task_id = ?
            """, (ttl_sec, node_id, device, task_id))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            print(f"[DeviceLock] renew failed: {e}", flush=True)
            return False
        finally:
            if conn:
                conn.close()

    # ------------------------------------------------------------------
    # release — 释放锁
    # ------------------------------------------------------------------

    def release(self, node_id, device, task_id=None):
        """
        释放设备锁

        原子 SQL：DELETE + owner_task_id 校验。
        如果 task_id 为 None，不加 owner 条件（当前代码总是传 task_id）。

        Args:
            node_id: 节点 ID
            device: 设备路径
            task_id: 任务 ID（可选，用于验证释放者身份）

        Returns:
            str: 释放结果消息
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()

            if task_id is not None:
                cursor.execute(
                    "DELETE FROM device_locks "
                    "WHERE node_id = ? AND device = ? AND owner_task_id = ?",
                    (node_id, device, task_id))
                deleted = cursor.rowcount
                conn.commit()

                if deleted > 0:
                    return f"设备 {device}@node_{node_id} 已解锁"
                else:
                    # 检查锁是否存在（可能已被其他人持有或已过期）
                    cursor.execute(
                        "SELECT owner_task_id FROM device_locks "
                        "WHERE node_id = ? AND device = ?",
                        (node_id, device))
                    row = cursor.fetchone()
                    if row is not None:
                        owner = row['owner_task_id'] if isinstance(row, dict) else row[0]
                        return (
                            f"设备 {device}@node_{node_id} 被 task {owner} 占用，"
                            f"无法由 task {task_id} 释放"
                        )
                    return f"设备 {device}@node_{node_id} 未被锁定（无需释放）"
            else:
                # task_id 为 None：无条件删除
                cursor.execute(
                    "DELETE FROM device_locks WHERE node_id = ? AND device = ?",
                    (node_id, device))
                deleted = cursor.rowcount
                conn.commit()

                if deleted > 0:
                    return f"设备 {device}@node_{node_id} 已解锁（强制）"
                return f"设备 {device}@node_{node_id} 未被锁定（无需释放）"
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            print(f"[DeviceLock] release failed: {e}", flush=True)
            return f"设备 {device}@node_{node_id} 释放锁异常: {e}"
        finally:
            if conn:
                conn.close()

    # ------------------------------------------------------------------
    # _is_task_terminal — stale lock 检测
    # ------------------------------------------------------------------

    def _is_task_terminal(self, task_id):
        """
        查询 task_id 当前状态是否为终态或过渡态。

        终态集合: completed / failed / cancelled / timeout / partial_failed / stopped / collect_failed / force_stopped
        过渡态集合（用户已请求停止，锁必然释放）: stopping / cancelling / pausing / force_stopping / paused

        DB 查询失败时保守返回 False（不视为 stale，让 acquire 继续等待）。
        """
        if task_id is None:
            return False
        conn = None
        try:
            from models import get_db_connection
            conn = get_db_connection()
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT status FROM tasks WHERE id = ?", (task_id,))
                row = cursor.fetchone()
            finally:
                if conn:
                    conn.close()
            if row is None:
                # task 记录已被删除，视为 stale lock 可覆盖
                return True
            status = row['status'] if isinstance(row, dict) else row[0]
            return status in (
                'completed', 'failed', 'cancelled', 'timeout', 'partial_failed',
                'stopped', 'collect_failed', 'force_stopped',
                'stopping', 'cancelling', 'pausing', 'force_stopping',
                'paused',
            )
        except Exception as e:
            print(f"[DeviceLock] _is_task_terminal({task_id}) failed: {e}", flush=True)
            return False

    # ------------------------------------------------------------------
    # 查询接口
    # ------------------------------------------------------------------

    def get_occupied(self):
        """
        获取所有当前被占用的设备（未过期的锁）

        Returns:
            dict: {(node_id_str, device): {'task_id': xxx, 'expires_at': '...'}}
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT node_id, device, owner_task_id, expires_at "
                "FROM device_locks WHERE expires_at > NOW()")
            rows = cursor.fetchall()

            result = {}
            for row in rows:
                if isinstance(row, dict):
                    nid = row['node_id']
                    dev = row['device']
                    tid = row['owner_task_id']
                    exp = row['expires_at']
                else:
                    nid, dev, tid, exp = row[0], row[1], row[2], row[3]
                result[(str(nid), dev)] = {
                    'task_id': tid,
                    'expires_at': str(exp),
                }
            return result
        except Exception as e:
            print(f"[DeviceLock] get_occupied failed: {e}", flush=True)
            return {}
        finally:
            if conn:
                conn.close()

    def get_status(self, node_id, device):
        """
        查询特定设备的锁定状态

        Args:
            node_id: 节点 ID
            device: 设备路径

        Returns:
            dict | None: 锁定信息或 None
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute(
                "SELECT owner_task_id, expires_at FROM device_locks "
                "WHERE node_id = ? AND device = ?",
                (node_id, device))
            row = cursor.fetchone()
            if row is None:
                return None
            if isinstance(row, dict):
                return {
                    'node_id': node_id,
                    'device': device,
                    'task_id': row['owner_task_id'],
                    'expires_at': str(row['expires_at']),
                }
            return {
                'node_id': node_id,
                'device': device,
                'task_id': row[0],
                'expires_at': str(row[1]),
            }
        except Exception as e:
            print(f"[DeviceLock] get_status failed: {e}", flush=True)
            return None
        finally:
            if conn:
                conn.close()

    def release_for_task(self, task_id):
        """
        释放指定任务持有的所有设备锁（按 owner_task_id）。

        【根因修复·任务2243】任务终止（stop/cancel/force_stop）时执行线程可能
        已被强杀（kill_task_threads），无人走优雅路径释放设备锁；背景卷任务
        锁 TTL 最长 10h+，残留锁会阻塞同设备所有后续任务。
        终止流程在最终状态更新后调用本方法兜底释放。

        Returns:
            int: 释放的锁数量
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM device_locks WHERE owner_task_id = ?",
                (task_id,))
            deleted = cursor.rowcount
            conn.commit()
            return deleted
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            print(f"[DeviceLock] release_for_task failed: {e}", flush=True)
            return 0
        finally:
            if conn:
                conn.close()

    def release_all(self):
        """
        释放所有设备锁（用于 StartupRecovery 兜底清理）。

        在 DB TTL 模式下，过期锁会自动失效，但这里仍然清理所有记录
        （包括未过期的），确保重启后不会残留。

        Returns:
            int: 释放的锁数量
        """
        from models import get_db_connection
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            # 先统计数量
            cursor.execute("SELECT COUNT(*) AS cnt FROM device_locks")
            row = cursor.fetchone()
            count = row['cnt'] if isinstance(row, dict) else row[0]

            # 删除所有
            cursor.execute("DELETE FROM device_locks")
            conn.commit()
            return count
        except Exception as e:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            print(f"[DeviceLock] release_all failed: {e}", flush=True)
            return 0
        finally:
            if conn:
                conn.close()


# 全局单例
_device_lock_manager = None
_singleton_lock = threading.Lock()


def get_device_lock_manager():
    """获取全局 DeviceLockManager 单例

    首次调用时自动执行 ensure_table() 创建 device_locks 表。
    """
    global _device_lock_manager
    if _device_lock_manager is None:
        with _singleton_lock:
            if _device_lock_manager is None:
                _device_lock_manager = DeviceLockManager()
    return _device_lock_manager