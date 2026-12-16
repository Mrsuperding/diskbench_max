# -*- coding: utf-8 -*-
"""
FIO log 增量采集器

从 FIO 的 --write_iops_log / --write_bw_log / --write_lat_log 输出文件
直接读取每秒数据，替代 status_interval.log 的 JSON 解析。

FIO log 文件格式（--log_avg_msec=1000，每秒一行）：
  iops.N.log: <msec>,<value>,<direction>,<bs>
    direction: 0=read, 1=write
    value: IOPS

  bw.N.log: <msec>,<value>,<direction>,<bs>
    value: KB/s

  clat.N.log: <msec>,<avg>,<max>,<direction>,<bs>,<samples>  (log_window_value=both)
    avg/max: 纳秒 (ns)

优势：
  1. FIO 实时写入磁盘，不依赖 stdout 轮询
  2. 每秒一行，无 JSON 解析错位问题
  3. 多 job 时按文件名区分（iops.1.log, iops.2.log），天然分离
  4. 数据格式固定，解析简单可靠
"""
import logging
from datetime import timedelta
from collections import defaultdict

from models.database import get_db_connection

logger = logging.getLogger(__name__)


class FioLogCollector:
    """从 FIO log 文件增量采集每秒数据，写入 latency_samples 表"""

    def __init__(self, log_func=None):
        self._log_func = log_func

    def _log(self, task_id, message):
        if self._log_func:
            self._log_func(task_id, message)

    def collect_incremental_fio_logs(self, task_id, ssh, subtask_dir,
                                     job_subtask_map, last_offsets):
        """从 FIO log 文件增量读取数据并写入 latency_samples 表。

        Args:
            task_id: 任务 ID
            ssh: SSH 连接
            subtask_dir: FIO 工作目录（含 fio_log_iops.N.log 等文件）
            job_subtask_map: [{sub_task_id, node_id, prev_second, subtask_start_time}, ...]
            last_offsets: {job_num: {iops: offset, bw: offset, clat: offset}}

        Returns:
            (new_offsets, rows_written)
        """
        rows = []
        new_offsets = dict(last_offsets)

        for job_idx, st_map in enumerate(job_subtask_map):
            job_num = job_idx + 1

            iops_path = f'{subtask_dir}/fio_log_iops.{job_num}.log'
            bw_path = f'{subtask_dir}/fio_log_bw.{job_num}.log'
            clat_path = f'{subtask_dir}/fio_log_clat.{job_num}.log'

            if job_num not in new_offsets:
                new_offsets[job_num] = {'iops': 0, 'bw': 0, 'clat': 0}

            iops_data = self._read_log_incremental(ssh, iops_path, new_offsets[job_num]['iops'])
            bw_data = self._read_log_incremental(ssh, bw_path, new_offsets[job_num]['bw'])
            clat_data = self._read_log_incremental(ssh, clat_path, new_offsets[job_num]['clat'])

            if not iops_data['lines'] and not bw_data['lines']:
                continue

            new_offsets[job_num]['iops'] += iops_data['bytes_read']
            new_offsets[job_num]['bw'] += bw_data['bytes_read']
            new_offsets[job_num]['clat'] += clat_data['bytes_read']

            merged = self._merge_log_data(iops_data['lines'], bw_data['lines'], clat_data['lines'])

            for sec, data in merged:
                if sec <= st_map.get('prev_second', 0):
                    continue

                ts = ''
                start_time = st_map.get('subtask_start_time')
                if start_time:
                    ts = (start_time + timedelta(seconds=sec)).strftime('%Y-%m-%d %H:%M:%S')

                row = {
                    'task_id': st_map['sub_task_id'],
                    'node_id': st_map['node_id'],
                    'second': sec,
                    'timestamp': ts,
                    'iops': data.get('iops_total'),
                    'iops_read': data.get('iops_read'),
                    'iops_write': data.get('iops_write'),
                    'bw': data.get('bw_total'),
                    'bw_read': data.get('bw_read'),
                    'bw_write': data.get('bw_write'),
                    'lat_avg': data.get('lat_avg'),
                    'read_lat': data.get('read_lat'),
                    'write_lat': data.get('write_lat'),
                    'lat_p99': None,
                    'lat_p999': None,
                    'lat_p9999': None,
                    'lat_max': data.get('lat_max'),
                }
                rows.append(row)
                st_map['prev_second'] = sec

        if rows:
            self._write_latency_samples(task_id, rows)
            self._log(task_id, f'[FIO log 增量采集] {len(job_subtask_map)} 个子任务: +{len(rows)} 个数据点')

        return new_offsets, len(rows)

    def _read_log_incremental(self, ssh, log_path, last_offset):
        """读取 FIO log 文件的增量内容。

        Returns:
            {'lines': [(second, {'value': float, 'direction': int, 'parts': [str]}), ...],
             'bytes_read': int}
        """
        if last_offset < 0:
            return {'lines': [], 'bytes_read': 0}

        rc, content = ssh.run_command(
            f'tail -c +{last_offset + 1} {log_path} 2>/dev/null',
            timeout=15
        )
        if rc != 0 or not content or not content.strip():
            return {'lines': [], 'bytes_read': 0}

        bytes_read = len(content.encode('utf-8'))

        lines = []
        for line in content.strip().split('\n'):
            line = line.strip()
            if not line:
                continue
            parts = line.split(',')
            if len(parts) < 3:
                continue
            try:
                msec = int(parts[0])
                value = float(parts[1])
                direction = int(parts[2])
            except (ValueError, IndexError):
                continue

            second = msec // 1000
            lines.append((second, {'value': value, 'direction': direction, 'parts': parts}))

        return {'lines': lines, 'bytes_read': bytes_read}

    def _merge_log_data(self, iops_lines, bw_lines, clat_lines):
        """合并 iops/bw/clat 三个 log 的数据，按 second 对齐。

        Returns:
            [(second, {iops_read, iops_write, iops_total, bw_read, bw_write, ...}), ...]
        """
        sec_data = defaultdict(dict)

        # iops: value = IOPS, direction 0=read 1=write
        for sec, data in iops_lines:
            if data['direction'] == 0:
                sec_data[sec]['iops_read'] = data['value']
            else:
                sec_data[sec]['iops_write'] = data['value']

        # bw: value = KB/s, 转 MiB/s
        for sec, data in bw_lines:
            bw_mib = data['value'] / 1024.0
            if data['direction'] == 0:
                sec_data[sec]['bw_read'] = bw_mib
            else:
                sec_data[sec]['bw_write'] = bw_mib

        # clat: value = ns, 转 us
        # --log_window_value=both 时有 6 列：msec, avg, max, direction, bs, samples
        for sec, data in clat_lines:
            parts = data['parts']
            avg_ns = float(parts[1]) if len(parts) > 1 else 0
            max_ns = float(parts[2]) if len(parts) > 2 else 0
            avg_us = avg_ns / 1000.0
            max_us = max_ns / 1000.0
            if data['direction'] == 0:
                sec_data[sec]['read_lat'] = avg_us
            else:
                sec_data[sec]['write_lat'] = avg_us
            sec_data[sec].setdefault('lat_avg', avg_us)
            sec_data[sec].setdefault('lat_max', max_us)

        result = []
        for sec in sorted(sec_data.keys()):
            d = sec_data[sec]
            iops_r = d.get('iops_read', 0) or 0
            iops_w = d.get('iops_write', 0) or 0
            bw_r = d.get('bw_read', 0) or 0
            bw_w = d.get('bw_write', 0) or 0

            d['iops_total'] = iops_r + iops_w
            d['bw_total'] = bw_r + bw_w

            # lat_avg: IOPS 加权平均
            read_lat = d.get('read_lat')
            write_lat = d.get('write_lat')
            if read_lat is not None and write_lat is not None and (iops_r + iops_w) > 0:
                d['lat_avg'] = (read_lat * iops_r + write_lat * iops_w) / (iops_r + iops_w)
            elif read_lat is not None:
                d['lat_avg'] = read_lat
            elif write_lat is not None:
                d['lat_avg'] = write_lat

            result.append((sec, d))

        return result

    @staticmethod
    def _write_latency_samples(task_id, rows):
        """批量写入 latency_samples 表"""
        conn = get_db_connection()
        c = conn.cursor()
        for r in rows:
            c.execute('''INSERT OR REPLACE INTO latency_samples
                (task_id, task_node_id, node_id, second, timestamp,
                 iops, iops_read, iops_write, bw, bw_read, bw_write,
                 lat_avg, read_lat, write_lat,
                 lat_p99, lat_p999, lat_p9999, lat_max)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (task_id, r['task_id'], r['node_id'], r['second'], r['timestamp'],
                 r['iops'], r['iops_read'], r['iops_write'],
                 r['bw'], r['bw_read'], r['bw_write'],
                 r['lat_avg'], r['read_lat'], r['write_lat'],
                 r['lat_p99'], r['lat_p999'], r['lat_p9999'], r['lat_max']))
        conn.commit()
        conn.close()
