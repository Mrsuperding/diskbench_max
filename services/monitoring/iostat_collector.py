"""
IostatCollector — task/node 级 iostat 并发采集器

设计要点：
1. 一个 task 只启动一个 collector，采集该 task 涉及的所有设备
2. 每 IOSTAT_INTERVAL 秒执行一次 iostat，一次命令采集所有目标设备
3. 独立 SSH 连接，不与 FIO 子任务共用
4. 异常不影响 FIO 主流程（全程 try-except，只记日志）
5. daemon 线程，task 结束后自动停止
"""
from services.analytics.clickhouse_client import get_clickhouse_client

import threading
import time
import json
import logging
from datetime import datetime
from typing import List, Dict, Optional

from services.monitoring.iostat_parser import parse_iostat_output, detect_iostat_capabilities
from services.monitoring.time_base import wallclock_to_relative_second
from services.fio.config import IOSTAT_ENABLED, IOSTAT_INTERVAL

logger = logging.getLogger(__name__)

# CH 错误日志节流：同一错误前缀 60 秒内只打印一次
_ch_error_last_log = {}

def _log_ch_error_throttled(msg, interval=60):
    """同一错误 60 秒内只打印一次"""
    key = msg[:50]
    now = time.time()
    if key not in _ch_error_last_log or now - _ch_error_last_log[key] > interval:
        _ch_error_last_log[key] = now
        logger.warning(f'[CH] {msg}')
        return True
    return False


class IostatCollector:
    """task 级 iostat 采集器"""

    def __init__(self, task_id: int, node_info: dict, target_devices: List[str],
                 db_writer=None, default_task_node_id: int = 0):
        """
        Args:
            task_id: 任务 ID
            node_info: SSH 连接参数（与 _build_ssh 接受的格式一致）
            target_devices: 要监控的设备列表，如 ['sdb', 'sdc']
            db_writer: 可选的自定义写入函数（用于测试注入）
            default_task_node_id: 默认 task_node_id（当设备映射未更新时使用）
        """
        self.task_id = task_id
        self.node_info = node_info
        self.target_devices = target_devices
        self.db_writer = db_writer
        self.default_task_node_id = default_task_node_id

        self._stop_event = threading.Event()
        self._thread = None
        self._ssh = None
        self._sample_count = 0
        self._start_time = None
        self._task_start_ts = None  # 任务开始时间的墙钟时间戳，用于统一时间基准

        # 设备 → 当前运行中的 task_node_id 映射（由 task_engine 更新）
        self._device_subtask_map: Dict[str, int] = {}
        self._map_lock = threading.Lock()

        # iostat 能力（首次采集时探测）
        self._capabilities = None

        # 复用 SSH 模式的状态
        self._iostat_log_path = None
        self._iostat_pid_path = None
        self._iostat_read_offset = 0
        self._iostat_buf = ''
        self._iostat_second = 0

    def update_device_mapping(self, device: str, task_node_id: int):
        """task_engine 调用：更新设备→task_node_id 映射

        Args:
            device: 设备名（如 'sdy'）
            task_node_id: task_nodes.id（executor 传入 st['id']）
        """
        with self._map_lock:
            self._device_subtask_map[device] = task_node_id

    def clear_device_mapping(self, device: str):
        """task_engine 调用：子任务结束后清除映射"""
        with self._map_lock:
            self._device_subtask_map.pop(device, None)

    def start(self):
        """启动采集线程（独立 SSH 模式，用于非跳板机场景）"""
        if not IOSTAT_ENABLED:
            logger.info(f'[iostat] task {self.task_id}: iostat 采集已关闭')
            return

        if not self.target_devices:
            logger.warning(f'[iostat] task {self.task_id}: 无目标设备，跳过')
            return

        self._stop_event.clear()
        self._start_time = datetime.now()
        self._task_start_ts = self._start_time.strftime('%Y-%m-%d %H:%M:%S')
        self._thread = threading.Thread(
            target=self._collect_loop,
            name=f'iostat-task-{self.task_id}',
            daemon=True
        )
        self._thread.start()
        logger.info(f'[iostat] task {self.task_id}: 采集线程已启动, '
                     f'devices={self.target_devices}, interval={IOSTAT_INTERVAL}s')

    # === 复用 FIO SSH 连接模式 ===

    def start_remote_with_ssh(self, ssh, task_id):
        """占位方法，iostat 由 _poll_until_done 启动"""
        pass

    def read_and_parse_incremental(self, ssh):
        """通过 SFTP 读取 iostat 日志增量并解析入库（复用 FIO SSH 连接）

        使用 SFTP 的 stat + seek + read，不在远端起任何进程（避免僵尸 tail/dd）。
        输出有上限（4MB），偏移按实际消费字节推进。
        """
        if not self._iostat_log_path:
            return

        MAX_READ = 4 * 1024 * 1024  # 4MB 上限

        try:
            sftp = ssh.client.open_sftp()
            try:
                file_size = sftp.stat(self._iostat_log_path).st_size
            except Exception:
                sftp.close()
                return

            if file_size <= self._iostat_read_offset:
                sftp.close()
                return  # 没有新数据

            # 文件被轮转/截断
            if file_size < self._iostat_read_offset:
                self._iostat_read_offset = 0

            read_len = min(file_size - self._iostat_read_offset, MAX_READ)
            with sftp.open(self._iostat_log_path, 'rb') as f:
                f.seek(self._iostat_read_offset)
                raw_data = f.read(read_len)
            sftp.close()

            if not raw_data:
                return

            # 只取到最后一个完整行
            data_str = raw_data.decode('utf-8', errors='replace')
            cut = data_str.rfind('\n')
            if cut >= 0:
                new_content = data_str[:cut + 1]
                self._iostat_read_offset += len(new_content.encode('utf-8'))
            else:
                new_content = data_str
                self._iostat_read_offset += len(raw_data)

            self._iostat_buf += new_content
            if new_content.strip():
                logger.info(f'[iostat] task {self.task_id}: 读取成功, {len(new_content)} bytes, offset={self._iostat_read_offset}')
        except FileNotFoundError:
            logger.debug(f'[iostat] task {self.task_id}: iostat.log 不存在')
        except Exception as e:
            logger.warning(f'[iostat] task {self.task_id}: SFTP 读取失败: {str(e)[:80]}')

        # 用 'Device' 行作为段分隔符解析（iostat -y 只输出一次 Linux 头行）
        while True:
            dev_idx = self._iostat_buf.find('Device')
            if dev_idx < 0:
                break
            next_dev_idx = self._iostat_buf.find('Device', dev_idx + 6)
            if next_dev_idx < 0:
                break  # 等待更多数据
            segment = self._iostat_buf[:next_dev_idx]
            self._iostat_buf = self._iostat_buf[next_dev_idx:]
            results = parse_iostat_output(segment, target_devices=self.target_devices)
            if results:
                self._write_results(results, self._iostat_second)
                self._iostat_second += 1  # 远端 iostat 每 1 秒输出一次
                logger.warning(f'[iostat] task {self.task_id}: parsed {len(results)} devices, second={self._iostat_second - 1}')
            else:
                logger.warning(f'[iostat] task {self.task_id}: parse returned empty, segment_len={len(segment)}, buf_len={len(self._iostat_buf)}')

    def stop_remote(self, ssh=None):
        """停止远端 iostat 进程（复用 SSH 模式）"""
        if ssh and self._iostat_pid_path:
            try:
                ssh.run_command(
                    f'kill $(cat {self._iostat_pid_path} 2>/dev/null) 2>/dev/null || true; '
                    f'pkill -f "iostat -x -y -d" || true',
                    timeout=5)
            except Exception:
                pass
        self._iostat_log_path = None

    def stop(self, timeout=10):
        """停止采集线程"""
        if self._thread is None or not self._thread.is_alive():
            return

        self._stop_event.set()
        self._thread.join(timeout=timeout)

        if self._ssh:
            try:
                self._ssh.close()
            except Exception:
                pass
            self._ssh = None

        logger.info(f'[iostat] task {self.task_id}: 采集线程已停止, '
                     f'共采集 {self._sample_count} 个样本')

    def _collect_loop(self):
        """采集主循环 — 后台文件模式

        1. 在远端启动 iostat 后台进程，输出重定向到文件
        2. 采集器每 IOSTAT_INTERVAL 秒读取文件增量
        3. 任务结束后 kill iostat 进程
        这样 iostat 在远端持续每秒输出，采集器只读文件，零数据丢失。
        """
        try:
            self._init_ssh()
            if self._ssh is None:
                return

            # 跳过 _probe_capabilities（节省 channel，前置检查已验证 iostat 可用）
            self._capabilities = {'available': True, 'supports_y': True}

            devices_str = ' '.join(self.target_devices)
            iostat_log = f'/tmp/fio_platform/task_{self.task_id}/iostat.log'
            iostat_pid = f'/tmp/fio_platform/task_{self.task_id}/iostat.pid'

            # 启动 iostat 后台进程（用 run_command，兼容跳板机）
            try:
                self._ssh.run_command(
                    f'mkdir -p /tmp/fio_platform/task_{self.task_id} && '
                    f'nohup setsid bash -c \'LC_ALL=C iostat -x -y -d {devices_str} 1 > {iostat_log} 2>/dev/null\' & '
                    f'echo $! > {iostat_pid}',
                    timeout=10)
                logger.info(f'[iostat] task {self.task_id}: iostat 后台进程已启动, log={iostat_log}')
            except Exception as e:
                logger.error(f'[iostat] task {self.task_id}: 启动 iostat 失败: {e}')
                return

            # 等待 iostat 产生第一行数据
            time.sleep(2)

            second = 0
            last_offset = 0
            buf = ''
            _consecutive_errors = 0

            while not self._stop_event.is_set():
                _loop_start = time.time()
                try:
                    # 用 SFTP 读取文件增量（避免 run_command 开新 channel）
                    try:
                        sftp = self._ssh.client.open_sftp()
                        # 获取文件大小
                        try:
                            file_size = sftp.stat(iostat_log).st_size
                        except Exception:
                            file_size = 0

                        if file_size > last_offset:
                            read_len = min(file_size - last_offset, 4 * 1024 * 1024)  # 4MB上限
                            with sftp.open(iostat_log, 'rb') as f:
                                f.seek(last_offset)
                                raw = f.read(read_len)
                            content = raw.decode('utf-8', errors='replace')
                            # 只取到最后一个完整行
                            cut = content.rfind('\n')
                            if cut >= 0:
                                content = content[:cut + 1]
                                last_offset += len(content.encode('utf-8'))
                            else:
                                last_offset += len(raw)
                            buf += content
                        sftp.close()
                    except Exception as sftp_err:
                        # SFTP 失败时不再 fallback 到 dd（避免僵尸进程）
                        logger.warning(f'[iostat] task {self.task_id}: SFTP 读取失败, 跳过本轮: {sftp_err}')

                    # 用 'Linux' 行作为段分隔符解析
                    while True:
                        linux_idx = buf.find('Linux')
                        if linux_idx < 0:
                            break
                        next_linux_idx = buf.find('Linux', linux_idx + 5)
                        if next_linux_idx < 0:
                            break
                        segment = buf[:next_linux_idx]
                        buf = buf[next_linux_idx:]
                        results = parse_iostat_output(segment, target_devices=self.target_devices)
                        if results:
                            self._write_results(results, second)
                            second += 1  # 远端 iostat 每 1 秒输出一次

                    _consecutive_errors = 0
                except Exception as e:
                    _consecutive_errors += 1
                    logger.warning(f'[iostat] task {self.task_id}: 读取异常({_consecutive_errors}): {e}')
                    if _consecutive_errors >= 3 or 'NoneType' in str(e) or 'closed' in str(e).lower():
                        logger.info(f'[iostat] task {self.task_id}: SSH 断连，重连...')
                        try:
                            if self._ssh:
                                self._ssh.close()
                        except Exception:
                            pass
                        self._ssh = None
                        time.sleep(5)
                        self._init_ssh()
                        if self._ssh is not None:
                            _consecutive_errors = 0

                elapsed = time.time() - _loop_start
                wait = max(0, IOSTAT_INTERVAL - elapsed)
                self._stop_event.wait(timeout=wait)

        except Exception as e:
            logger.error(f'[iostat] task {self.task_id}: 采集线程异常退出: {e}')
        finally:
            # kill 远端 iostat 进程
            try:
                if self._ssh:
                    self._ssh.run_command(
                        f'kill $(cat {iostat_pid} 2>/dev/null) 2>/dev/null || true; '
                        f'pkill -f "iostat -x -y -d {devices_str}" || true',
                        timeout=5)
            except Exception:
                pass
            if self._ssh:
                try:
                    self._ssh.close()
                except Exception:
                    pass
                self._ssh = None

    def _init_ssh(self):
        """建立独立的 SSH 连接（支持跳板机）"""
        try:
            from services.ssh.service import SSHService
            from services.task_engine.orchestrator import TaskEngine
            ssh_service = TaskEngine._build_ssh(self.node_info)
            # _build_ssh 返回已连接的 SSHService
            self._ssh = ssh_service
            logger.info(f'[iostat] task {self.task_id}: SSH 连接成功')
        except Exception as e:
            logger.error(f'[iostat] task {self.task_id}: SSH 连接失败: {e}')
            self._ssh = None

    def _probe_capabilities(self):
        """探测远端 iostat 能力（失败时默认可用，不阻塞采集）"""
        try:
            rc, ver_out = self._ssh.run_command('iostat -V 2>&1 | head -1', timeout=10)
            rc2, probe_out = self._ssh.run_command(
                'LC_ALL=C iostat -x 1 1 2>/dev/null', timeout=15)
            self._capabilities = detect_iostat_capabilities(probe_out, ver_out)
            if not self._capabilities['available']:
                self._capabilities = {'available': True, 'supports_y': True}
        except Exception as e:
            logger.warning(f'[iostat] task {self.task_id}: 能力探测失败(默认可用): {e}')
            self._capabilities = {'available': True, 'supports_y': True}

    def _write_results(self, results, second):
        """将解析结果写入数据库

        Args:
            results: parse_iostat_output 返回的解析结果列表
            second: iostat 输出的序号（从 0 开始，每秒 +1），
                    直接用作 DB 的 second 值，与 FIO elapsed 在同一时间轴上。
                    不用 datetime.now() 计算 rel_second，因为同一次
                    read_and_parse_incremental 调用会解析多个 segment，
                    datetime.now() 对所有 segment 返回相同的秒值导致数据覆盖。
        """
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        with self._map_lock:
            current_map = dict(self._device_subtask_map)

        for r in results:
            device = r['device']
            task_node_id = current_map.get(device, self.default_task_node_id)

            row = {
                'task_id': self.task_id,
                'task_node_id': task_node_id,
                'sub_task_id': None,
                'device': device,
                'source_device': r.get('source_device', device),
                'second': second,
                'timestamp': timestamp,
                'r_iops': r.get('r_iops'),
                'w_iops': r.get('w_iops'),
                'r_bw_kbs': r.get('r_bw_kbs'),
                'w_bw_kbs': r.get('w_bw_kbs'),
                'r_await_ms': r.get('r_await_ms'),
                'w_await_ms': r.get('w_await_ms'),
                'await_ms': r.get('await_ms'),
                'aqu_sz': r.get('aqu_sz'),
                'util_pct': r.get('util_pct'),
                'tps': r.get('tps'),
                'is_valid': r.get('is_valid', True),
                'raw_json': r.get('raw_json'),
                'collector_status': r.get('collector_status', 'ok'),
            }

            self._write_sample(row)
            self._sample_count += 1

    def _collect_once(self, second: int):
        """执行一次 iostat 采集"""
        if not self._capabilities or not self._capabilities['available']:
            return

        # 构建命令：一次采集所有目标设备
        # 用 `1 2` 采 2 秒取第二段（-y 跳过首段统计），确保拿到 1 秒的稳定数据
        devices_str = ' '.join(self.target_devices)

        if self._capabilities.get('supports_y'):
            cmd = f'LC_ALL=C iostat -x -y -d {devices_str} 1 2 2>/dev/null'
        else:
            cmd = f'LC_ALL=C iostat -x -d {devices_str} 1 2 2>/dev/null'

        rc, stdout = self._ssh.run_command(cmd, timeout=IOSTAT_INTERVAL + 10)

        if not stdout or not stdout.strip():
            return

        results = parse_iostat_output(stdout, target_devices=self.target_devices)

        if not results:
            return

        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        # 获取当前设备→子任务映射快照
        with self._map_lock:
            current_map = dict(self._device_subtask_map)

        for r in results:
            device = r['device']
            task_node_id = current_map.get(device, self.default_task_node_id)

            row = {
                'task_id': self.task_id,
                'task_node_id': task_node_id,
                'sub_task_id': None,
                'device': device,
                'source_device': r.get('source_device', device),
                'second': second,
                'timestamp': timestamp,
                'r_iops': r.get('r_iops'),
                'w_iops': r.get('w_iops'),
                'r_bw_kbs': r.get('r_bw_kbs'),
                'w_bw_kbs': r.get('w_bw_kbs'),
                'r_await_ms': r.get('r_await_ms'),
                'w_await_ms': r.get('w_await_ms'),
                'await_ms': r.get('await_ms'),
                'aqu_sz': r.get('aqu_sz'),
                'util_pct': r.get('util_pct'),
                'tps': r.get('tps'),
                'is_valid': r.get('is_valid', True),
                'raw_json': r.get('raw_json'),
                'collector_status': r.get('collector_status', 'ok'),
            }

            self._write_sample(row)
            self._sample_count += 1

    def _write_sample(self, row: dict):
        """写入一条 iostat 采样到数据库"""
        if self.db_writer:
            self.db_writer(row)
            return

        try:
            from models.database import get_db_connection
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO iostat_samples
                (task_id, task_node_id, sub_task_id, device, source_device, second, timestamp,
                 r_iops, w_iops, r_bw_kbs, w_bw_kbs,
                 r_await_ms, w_await_ms, await_ms, aqu_sz, util_pct, tps,
                 is_valid, raw_json, collector_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                row['task_id'], row.get('task_node_id', 0), row.get('sub_task_id'),
                row['device'],
                row.get('source_device'), row['second'], row['timestamp'],
                row.get('r_iops'), row.get('w_iops'),
                row.get('r_bw_kbs'), row.get('w_bw_kbs'),
                row.get('r_await_ms'), row.get('w_await_ms'),
                row.get('await_ms'), row.get('aqu_sz'),
                row.get('util_pct'), row.get('tps'),
                row.get('is_valid', True),
                row.get('raw_json'), row.get('collector_status', 'ok'),
            ))
            conn.commit()

            # === ClickHouse Dual-Write (iostat) ===
            try:
                ch_client = get_clickhouse_client()
                if ch_client is not None:
                    # sub_task_id NULL -> 0 conversion handled in clickhouse_client
                    ch_row = dict(row)
                    if ch_row.get('sub_task_id') is None:
                        ch_row['sub_task_id'] = 0
                    if ch_row.get('task_node_id') is None:
                        ch_row['task_node_id'] = 0
                    ch_count = ch_client.insert_iostat_samples([ch_row], row['task_id'], ch_row['sub_task_id'])
                # else: sqlite mode, skip CH sync
            except Exception as e:
                _log_ch_error_throttled(f'iostat write failed: {e}')
            # === END ClickHouse Dual-Write ===

            conn.close()
        except Exception as e:
            logger.warning(f'[iostat] task {self.task_id}: 写入失败: {e}')
