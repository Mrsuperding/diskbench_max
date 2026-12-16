#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Watchdog 独立进程：由 fio-watchdog.service 调用，不在 gunicorn worker 内跑。
gunicorn sync worker 内的 daemon 线程在第一次 MySQL scan 后会永久卡死
(Round 12-13 四次重启四次复现，gunicorn 外跑完全正常)。
"""
import sys
import os
import time
import signal

# 强制 stdout/stderr 无缓冲,确保 systemd journalctl 实时看到日志
sys.stdout = os.fdopen(sys.stdout.fileno(), 'w', buffering=1)
sys.stderr = os.fdopen(sys.stderr.fileno(), 'w', buffering=1)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from services.monitoring.watchdog import TaskWatchdog

shutdown_requested = False


def handle_signal(signum, frame):
    global shutdown_requested
    shutdown_requested = True
    print(f'[WatchdogLoop] received signal {signum}, shutting down...', flush=True)


signal.signal(signal.SIGTERM, handle_signal)
signal.signal(signal.SIGINT, handle_signal)

watchdog = TaskWatchdog(interval=60)
watchdog.start()
print(f'[WatchdogLoop] pid={os.getpid()} started, interval=60s', flush=True)

try:
    _last_alive_log = time.time()
    while not shutdown_requested:
        time.sleep(1)
        if not watchdog._thread.is_alive():
            print('[WatchdogLoop] watchdog thread died unexpectedly!', flush=True)
            break
        now = time.time()
        if now - _last_alive_log >= 60:
            print(f'[WatchdogLoop] alive, thread={watchdog._thread.is_alive()}', flush=True)
            _last_alive_log = now
except KeyboardInterrupt:
    pass

watchdog.stop()
print('[WatchdogLoop] clean exit', flush=True)
