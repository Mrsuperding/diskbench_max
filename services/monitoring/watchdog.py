"""超时看门狗：定期扫描超时的 running 子任务"""
import threading
import time
from datetime import datetime, timedelta
from models import get_db_connection


class TaskWatchdog:
    def __init__(self, interval=60):
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        print(f"[Watchdog] 已启动，扫描间隔 {self.interval}s")

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        """主循环加固版:即使 scan 抛任何异常,线程都不退出。
        每 10 分钟输出一次心跳,journalctl 能直接看到 watchdog 还活着。
        异常输出含完整 traceback,定位用。
        """
        import sys
        print(f"[Watchdog] _run() 主循环启动 interval={self.interval}s", flush=True)
        scan_count = 0
        last_heartbeat = time.time()
        while not self._stop_event.is_set():
            try:
                self._stop_event.wait(self.interval)
                if self._stop_event.is_set():
                    break
                scan_count += 1
                self.scan()
                now = time.time()
                if now - last_heartbeat >= 600:
                    print(f"[Watchdog] heartbeat scan_count={scan_count}", flush=True)
                    last_heartbeat = now
            except Exception as e:
                import traceback
                try:
                    print(f"[Watchdog] _run() 异常 ({type(e).__name__}) 继续运行: {e}", flush=True)
                    traceback.print_exc(file=sys.stderr)
                    sys.stderr.flush()
                except Exception:
                    pass  # 防 print 自身抛错把线程带走
                time.sleep(5)  # 防异常风暴
        print(f"[Watchdog] _run() 正常退出 scan_count={scan_count}", flush=True)

    def scan(self):
        """执行一次超时扫描，可被测试直接调用。conn 用 try/finally 兜底防泄漏。
        注意:如果 tasks 表没有 error_msg 列,UPDATE tasks 会抛 OperationalError,
        但 finally 会保证 conn.close()。
        """
        conn = get_db_connection()
        try:
            cursor = conn.cursor()

            # 查找所有 running 且有 started_at 的子任务
            cursor.execute("""
                SELECT st.id, st.task_id, st.started_at, st.runtime,
                       s.runtime as scenario_runtime
                FROM task_nodes st
                LEFT JOIN scenarios s ON s.id = st.scenario_id
                WHERE st.status = 'running' AND st.started_at IS NOT NULL
            """)
            rows = cursor.fetchall()

            now = datetime.now()
            timed_out_task_ids = set()

            for row in rows:
                started = datetime.strptime(str(row['started_at'])[:19], '%Y-%m-%d %H:%M:%S')
                runtime = row['runtime'] or row['scenario_runtime'] or 60
                buffer = max(300, runtime * 0.5)
                expected = runtime + buffer
                elapsed = (now - started).total_seconds()

                if elapsed > expected:
                    print(f"[Watchdog] 子任务 {row['id']} 超时 (已运行 {int(elapsed)}s，预期 {int(expected)}s)，标记为 timeout", flush=True)
                    conn.execute(
                        "UPDATE task_nodes SET status='timeout', finished_at=? WHERE id=?",
                        (now.strftime('%Y-%m-%d %H:%M:%S'), row['id'])
                    )
                    timed_out_task_ids.add(row['task_id'])

            # 更新受影响的任务状态
            for task_id in timed_out_task_ids:
                cursor.execute(
                    "SELECT status FROM task_nodes WHERE task_id=?", (task_id,)
                )
                all_statuses = [r['status'] for r in cursor.fetchall()]

                if any(s in ('running', 'pending') for s in all_statuses):
                    continue  # 还有子任务在跑，不更新任务状态

                has_success = 'completed' in all_statuses
                new_status = 'partial_failed' if has_success else 'failed'
                # D2 修复:不限定 status='running',改为"非终态都更新",确保 watchdog
                # 探测到子任务超时时能可靠更新 task 状态;同时所有终态(completed/failed/
                # cancelled/timeout/partial_failed)都不被 watchdog 覆盖,防止已结束的
                # task 被改写。终态集合必须列全。
                conn.execute(
                    "UPDATE tasks SET status=?, finished_at=?, error_msg=? "
                    "WHERE id=? AND status NOT IN "
                    "('completed','failed','cancelled','timeout','partial_failed','stopped','collect_failed','force_stopped','scheduled')",
                    (new_status, now.strftime('%Y-%m-%d %H:%M:%S'),
                     '子任务超时，可能是远端 FIO 进程挂起或网络中断', task_id)
                )

            conn.commit()
        finally:
            conn.close()
