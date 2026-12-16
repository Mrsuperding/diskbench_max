#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
ClickHouse 客户端封装
通过跳板机 SSH 隧道连接 ClickHouse，提供数据读写接口
"""
import time
import logging
import socket
import threading
from typing import List, Dict, Optional

import paramiko
try:
    import clickhouse_connect
except ImportError:
    clickhouse_connect = None

import config

logger = logging.getLogger(__name__)


class ClickHouseClient:
    """ClickHouse 客户端，支持 SSH 隧道和自动重连"""

    def __init__(self):
        self._client = None
        self._ssh = None
        self._transport = None
        self._server_socket = None
        self._forward_thread = None
        self._lock = threading.Lock()

    def _build_ssh_tunnel(self):
        """
        通过跳板机建立 SSH 隧道到 ClickHouse HTTP 端口
        使用 paramiko direct-tcpip 转发
        """
        # 关闭旧连接
        if self._server_socket:
            try:
                self._server_socket.close()
            except:
                pass
        if self._ssh:
            try:
                self._ssh.close()
            except:
                pass

        # 连接跳板机
        logger.info(f"Connecting to jump host {config.CLICKHOUSE_JUMP_HOST}:22...")
        self._ssh = paramiko.SSHClient()
        self._ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        max_retries = 3
        for attempt in range(max_retries):
            try:
                self._ssh.connect(
                    config.CLICKHOUSE_JUMP_HOST,
                    port=22,
                    username=config.CLICKHOUSE_JUMP_USER,
                    password=config.CLICKHOUSE_JUMP_PASSWORD,
                    timeout=10
                )
                self._ssh.get_transport().set_keepalive(30)
                logger.info("SSH connection established")
                break
            except Exception as e:
                if attempt < max_retries - 1:
                    wait_time = 3 * (2 ** attempt)
                    logger.warning(f"SSH connect failed (attempt {attempt + 1}): {e}, retrying in {wait_time}s...")
                    time.sleep(wait_time)
                else:
                    raise

        self._transport = self._ssh.get_transport()

        # 创建本地 socket 监听（处理端口冲突）
        self._server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._server_socket.bind(('127.0.0.1', config.CLICKHOUSE_LOCAL_PORT))
            logger.info(f"Local port {config.CLICKHOUSE_LOCAL_PORT} is listening")
        except OSError:
            # 端口被占用，尝试其他端口
            import random
            alt_port = random.randint(18124, 18200)
            self._server_socket.bind(('127.0.0.1', alt_port))
            logger.warning(f"Port {config.CLICKHOUSE_LOCAL_PORT} in use, using {alt_port}")
            config.CLICKHOUSE_LOCAL_PORT = alt_port
        self._server_socket.listen(5)

        # 启动端口转发线程
        def forward_handler():
            while True:
                try:
                    client_sock, addr = self._server_socket.accept()
                    try:
                        remote_chan = self._transport.open_channel(
                            'direct-tcpip',
                            (config.CLICKHOUSE_HOST, config.CLICKHOUSE_HTTP_PORT),
                            addr
                        )
                    except Exception as e:
                        logger.error(f"Failed to open remote channel: {e}")
                        client_sock.close()
                        continue

                    def forward(src, dst):
                        try:
                            while True:
                                data = src.recv(4096)
                                if not data:
                                    break
                                dst.sendall(data)
                        except:
                            pass
                        finally:
                            try:
                                src.close()
                            except:
                                pass
                            try:
                                dst.close()
                            except:
                                pass

                    threading.Thread(target=forward, args=(client_sock, remote_chan), daemon=False).start()
                    threading.Thread(target=forward, args=(remote_chan, client_sock), daemon=False).start()
                except Exception as e:
                    logger.error(f"Forward handler error: {e}")
                    break

        self._forward_thread = threading.Thread(target=forward_handler, daemon=False)
        self._forward_thread.start()

        # 等待 socket 就绪
        time.sleep(0.5)

        # 创建 clickhouse-connect 客户端
        logger.info(f"Connecting to ClickHouse at 127.0.0.1:{config.CLICKHOUSE_LOCAL_PORT}...")
        self._client = clickhouse_connect.get_client(
            host='127.0.0.1',
            port=config.CLICKHOUSE_LOCAL_PORT,
            username=config.CLICKHOUSE_USER,
            password=config.CLICKHOUSE_PASSWORD,
            database=config.CLICKHOUSE_DATABASE
        )
        logger.info("ClickHouse client connected")

    def _check_tunnel_alive(self):
        """检查隧道是否存活"""
        if self._client:
            try:
                # 发送一个简单的查询测试
                self._client.command('SELECT 1')
                return True
            except:
                return False
        return False

    def _ensure_tunnel(self):
        """确保隧道存活，断开则重建"""
        with self._lock:
            if not self._check_tunnel_alive():
                logger.info("Tunnel is dead or never built, building...")
                self._build_ssh_tunnel()

    def _get_client(self):
        """获取 clickhouse-connect 客户端，自动建隧道"""
        self._ensure_tunnel()
        return self._client

    def insert_latency_samples(self, rows: List[Dict], task_id: int, sub_task_id: int, device: str = '') -> int:
        """
        批量写入 latency_samples
        rows: merge_logs 输出的 list[dict]，NULL 值保持 None
        返回写入行数
        """
        self._ensure_tunnel()

        columns = [
            'task_id', 'sub_task_id', 'node_id', 'device', 'second', 'timestamp',
            'iops', 'iops_read', 'iops_write',
            'bw', 'bw_read', 'bw_write',
            'lat_avg', 'read_lat', 'write_lat',
            'lat_p99', 'lat_p999', 'lat_p9999', 'lat_max',
            'sample_quality'
        ]

        data = []
        for row in rows:
            data.append([
                task_id,
                sub_task_id,
                row.get('node_id', 0),
                device,
                row['second'],
                row['timestamp'],
                row.get('iops'),
                row.get('iops_read'),
                row.get('iops_write'),
                row.get('bw'),
                row.get('bw_read'),
                row.get('bw_write'),
                row.get('lat_avg'),
                row.get('read_lat'),
                row.get('write_lat'),
                row.get('lat_p99'),
                row.get('lat_p999'),
                row.get('lat_p9999'),
                row.get('lat_max'),
                'complete'
            ])

        self._client.insert('data_lake.latency_samples', data, column_names=columns)
        return len(data)

    def insert_iostat_samples(self, rows: List[Dict], task_id: int, sub_task_id: int) -> int:
        """
        批量写入 iostat_samples
        rows: iostat 采集的 list[dict]
        返回写入行数
        """
        self._ensure_tunnel()

        columns = [
            'task_id', 'sub_task_id', 'device', 'source_device', 'second', 'timestamp',
            'r_iops', 'w_iops', 'r_bw_kbs', 'w_bw_kbs',
            'r_await_ms', 'w_await_ms', 'await_ms', 'aqu_sz', 'util_pct', 'tps',
            'raw_json', 'collector_status'
        ]

        data = []
        for row in rows:
            # sub_task_id NULL → 0 转换（ClickHouse UInt32 不允许 NULL）
            sub_tid = row.get('sub_task_id') or 0
            data.append([
                task_id,
                sub_tid,
                row['device'],
                row.get('source_device'),
                row['second'],
                row.get('timestamp'),
                row.get('r_iops'),
                row.get('w_iops'),
                row.get('r_bw_kbs'),
                row.get('w_bw_kbs'),
                row.get('r_await_ms'),
                row.get('w_await_ms'),
                row.get('await_ms'),
                row.get('aqu_sz'),
                row.get('util_pct'),
                row.get('tps'),
                row.get('raw_json'),
                row.get('collector_status', 'ok')
            ])

        self._client.insert('data_lake.iostat_samples', data, column_names=columns)
        return len(data)

    def count_samples(self, table: str, sub_task_id: int) -> int:
        """COUNT 校验"""
        self._ensure_tunnel()
        sql = f"SELECT COUNT(*) FROM data_lake.{table} WHERE sub_task_id = {{sub_task_id:UInt32}}"
        return self._client.query(sql, parameters={'sub_task_id': sub_task_id}).result_rows[0][0]

    def get_latency_samples(self, task_id: int, sub_task_id: int = None, resolution: int = 0) -> List[Dict]:
        """
        读取 latency_samples + 降采样
        resolution=0: 自动计算（根据数据总量）
        resolution=1: 原始秒级数据
        resolution=N: N秒级聚合
        """
        self._ensure_tunnel()

        if sub_task_id is not None:
            where_clause = "WHERE task_id = {task_id:UInt32} AND sub_task_id = {sub_task_id:UInt32}"
        else:
            where_clause = "WHERE task_id = {task_id:UInt32}"

        # resolution=0 时自动计算
        if resolution <= 0:
            count_sql = f"SELECT COUNT(*) as cnt FROM data_lake.latency_samples {where_clause}"
            count_result = self._client.query(count_sql, parameters={
                'task_id': task_id,
                'sub_task_id': sub_task_id or 0
            })
            total = count_result.result_rows[0][0]

            if total <= 500:
                resolution = 1
            elif total <= 3000:
                resolution = 5
            elif total <= 18000:
                resolution = 30
            else:
                resolution = 300

        if resolution == 1:
            sql = f"""
            SELECT
                sub_task_id, task_id, node_id, device, second, timestamp,
                iops, iops_read, iops_write,
                bw, bw_read, bw_write,
                lat_avg, read_lat, write_lat,
                lat_p99, lat_p999, lat_p9999, lat_max,
                sample_quality
            FROM data_lake.latency_samples
            {where_clause}
            ORDER BY second
            """
        else:
            # 使用不与基础列名冲突的别名，避免 ClickHouse 将 avg(iops) AS iops
            # 和 sumOrNull(lat_avg * iops) 解释为嵌套聚合
            # Bug 2 fix: 添加 sub_task_id 到 GROUP BY 和 SELECT
            sql = f"""
            SELECT
                sub_task_id,
                intDiv(second, {{resolution:UInt32}}) * {{resolution:UInt32}} AS second,
                min(timestamp) AS timestamp,
                avg(iops) AS iops_avg,
                avg(iops_read) AS iops_read_avg,
                avg(iops_write) AS iops_write_avg,
                avg(bw) AS bw_avg,
                avg(read_lat) AS read_lat_avg,
                avg(write_lat) AS write_lat_avg,
                sumOrNull(lat_avg * iops) / nullIf(sumOrNull(iops), 0) AS lat_avg,
                max(lat_p99) AS lat_p99,
                max(lat_p999) AS lat_p999,
                max(lat_p9999) AS lat_p9999,
                max(lat_max) AS lat_max
            FROM data_lake.latency_samples
            {where_clause}
            GROUP BY sub_task_id, second
            ORDER BY second
            """

        result = self._client.query(sql, parameters={
            'task_id': task_id,
            'sub_task_id': sub_task_id or 0,
            'resolution': resolution
        })

        # 将结果字段重命名为前端期望的名称（保持 API 兼容）
        rows = [dict(zip(result.column_names, row)) for row in result.result_rows]
        for row in rows:
            if 'iops_avg' in row:
                row['iops'] = row.pop('iops_avg')
            if 'iops_read_avg' in row:
                row['iops_read'] = row.pop('iops_read_avg')
            if 'iops_write_avg' in row:
                row['iops_write'] = row.pop('iops_write_avg')
            if 'bw_avg' in row:
                row['bw'] = row.pop('bw_avg')
            if 'read_lat_avg' in row:
                row['read_lat'] = row.pop('read_lat_avg')
            if 'write_lat_avg' in row:
                row['write_lat'] = row.pop('write_lat_avg')

        return rows

    def get_iostat_samples(self, task_id: int, device: str = None, started_at: str = None, finished_at: str = None, resolution: int = 0) -> List[Dict]:
        """
        读取 iostat_samples + 降采样
        resolution=0: 自动计算（根据数据总量）
        resolution=1: 原始秒级数据
        resolution=N: N秒级聚合

        当传入 device/started_at/finished_at 时，按时间窗口+设备过滤（替代 sub_task_id）
        """
        self._ensure_tunnel()

        if device and started_at and finished_at:
            where_clause = "WHERE task_id = {task_id:UInt32} AND device = {device:String} AND timestamp >= {started_at:String} AND timestamp <= {finished_at:String}"
        else:
            where_clause = "WHERE task_id = {task_id:UInt32}"

        # resolution=0 时自动计算
        if resolution <= 0:
            count_sql = f"SELECT COUNT(*) as cnt FROM data_lake.iostat_samples {where_clause}"
            params = {'task_id': task_id}
            if device and started_at and finished_at:
                params.update({'device': device, 'started_at': started_at, 'finished_at': finished_at})
            count_result = self._client.query(count_sql, parameters=params)
            total = count_result.result_rows[0][0]

            if total <= 500:
                resolution = 1
            elif total <= 3000:
                resolution = 5
            elif total <= 18000:
                resolution = 30
            else:
                resolution = 300

        if resolution == 1:
            sql = f"""
            SELECT * FROM data_lake.iostat_samples
            {where_clause}
            ORDER BY second
            """
        else:
            sql = f"""
            SELECT
                intDiv(second, {{resolution:UInt32}}) * {{resolution:UInt32}} AS second,
                min(timestamp) AS timestamp,
                avg(r_iops) AS r_iops,
                avg(w_iops) AS w_iops,
                avg(r_bw_kbs) AS r_bw_kbs,
                avg(w_bw_kbs) AS w_bw_kbs,
                avg(r_await_ms) AS r_await_ms,
                avg(w_await_ms) AS w_await_ms,
                avg(await_ms) AS await_ms,
                max(aqu_sz) AS aqu_sz,
                max(util_pct) AS util_pct,
                avg(tps) AS tps
            FROM data_lake.iostat_samples
            {where_clause}
            GROUP BY second
            ORDER BY second
            """

        params = {'task_id': task_id, 'resolution': resolution}
        if device and started_at and finished_at:
            params.update({'device': device, 'started_at': started_at, 'finished_at': finished_at})

        result = self._client.query(sql, parameters=params)

        return [dict(zip(result.column_names, row)) for row in result.result_rows]

    def delete_samples(self, table: str, sub_task_id: int):
        """补写前清理"""
        self._ensure_tunnel()
        sql = f"DELETE FROM data_lake.{table} WHERE sub_task_id = {{sub_task_id:UInt32}}"
        self._client.command(sql, parameters={'sub_task_id': sub_task_id})

    def close(self):
        """关闭隧道和客户端（仅在 Flask  shutdown 时调用）"""
        if self._client:
            try:
                self._client.close()
            except:
                pass
        if self._server_socket:
            try:
                self._server_socket.close()
            except:
                pass
        if self._ssh:
            try:
                self._ssh.close()
            except:
                pass


# 模块级单例
_instance = None

def get_clickhouse_client():
    """获取 ClickHouse 客户端单例（sqlite 模式或 clickhouse_connect 未安装时返回 None）"""
    import os
    backend = os.environ.get('STORAGE_BACKEND', 'clickhouse')
    if backend == 'sqlite':
        return None
    if clickhouse_connect is None:
        logger.warning("clickhouse_connect not installed, ClickHouse backend unavailable")
        return None
    global _instance
    if _instance is None:
        _instance = ClickHouseClient()
    return _instance
