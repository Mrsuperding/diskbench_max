# -*- coding: utf-8 -*-
"""
增量采集模块

封装 FIO status_interval.log 增量读取、JSON 解析、瞬时指标差分计算、
零值填充等逻辑。
从 orchestrator.py 拆出，TaskEngine 保留实例方法作为转发以保持向后兼容。
"""
import json
import logging
from datetime import datetime, timedelta

from models.database import get_db_connection

logger = logging.getLogger(__name__)


class IncrementalCollector:
    """增量采集器：从 FIO status_interval.log 读取增量数据并写入 DB"""

    def __init__(self, log_func=None):
        """
        Args:
            log_func: 日志函数 log_func(task_id, message)
        """
        self._log_func = log_func

    def _log(self, task_id, message):
        if self._log_func:
            self._log_func(task_id, message)

    def collect_incremental_status_interval(self, task_id, ssh, status_interval_log_path,
                                            last_status_offset, job_subtask_map):
        """从 status_interval.log 读取增量 JSON 数据并写入 latency_samples 表。

        单子任务路径和合并组路径的公共增量采集方法。

        Args:
            task_id: 任务 ID
            ssh: 已建立的 SSH 连接（调用方管理生命周期）
            status_interval_log_path: 远端 status_interval.log 的完整路径
            last_status_offset: 上次读取的文件字节偏移量
            job_subtask_map: Job→子任务映射及差分状态列表

        Returns:
            (new_offset, updated_job_subtask_map)
        """
        new_offset, blocks = self.read_status_delta(ssh, status_interval_log_path, last_status_offset)
        if not blocks:
            return new_offset, job_subtask_map

        # 诊断日志：每轮读取的块数和 offset 推进
        blocks_elapsed = []
        for b in blocks:
            for j in b.get('jobs', []):
                blocks_elapsed.append(j.get('elapsed', -1))
                break
        logger.warning('[diag] read_status_delta: blocks=%d, offset %d→%d, elapsed=%s',
                       len(blocks), last_status_offset, new_offset, blocks_elapsed[:10])

        rows = []
        real_rows = 0
        fill_rows = 0
        skip_rows = 0
        for block in blocks:
            for job_idx, job in enumerate(block.get('jobs', [])):
                if job_idx >= len(job_subtask_map):
                    continue
                row = self.calc_instant_metrics(job, job_subtask_map[job_idx])
                if row:
                    if isinstance(row, list):
                        rows.extend(row)
                        fill_rows += len(row) - 1
                        real_rows += 1
                    else:
                        rows.append(row)
                        real_rows += 1
                else:
                    skip_rows += 1

        if rows:
            self.write_latency_samples(task_id, rows)
        self._log(task_id, f'[增量采集] {len(job_subtask_map)} 个子任务: +{len(rows)} 个数据点 (real={real_rows}, fill={fill_rows}, skip={skip_rows})')

        return new_offset, job_subtask_map

    @staticmethod
    def read_status_delta(ssh, log_path, last_offset):
        """SFTP 读取增量内容并解析为 JSON block 列表。

        FIO status_interval.log 每个周期输出一个 JSON 块，顶层 '}' 不缩进。
        用 line.rstrip() == '}' 分割，不用 depth 计数（教训 #28）。

        offset 策略：用 SFTP stat 获取文件实际大小，seek 到 last_offset 读取。
        - 不在远端起任何进程（tail/dd），避免僵尸进程
        - 输出有上限（limit=4MB），避免大文件一次性读取
        - 只取到最后一个完整换行，偏移按实际消费字节推进

        Returns:
            (new_offset, blocks) — 无新数据时 blocks 为空列表
        """
        MAX_READ = 4 * 1024 * 1024  # 4MB 上限

        try:
            sftp = ssh.client.open_sftp()
            try:
                file_size = sftp.stat(log_path).st_size
            except Exception:
                sftp.close()
                return last_offset, []

            if file_size <= last_offset:
                sftp.close()
                return last_offset, []

            # 文件被轮转/截断
            if file_size < last_offset:
                last_offset = 0

            read_len = min(file_size - last_offset, MAX_READ)
            with sftp.open(log_path, 'rb') as f:
                f.seek(last_offset)
                raw_data = f.read(read_len)
            sftp.close()

            if not raw_data:
                return last_offset, []

            new_content = raw_data.decode('utf-8', errors='replace')

        except FileNotFoundError:
            return last_offset, []
        except Exception as e:
            logger.warning('[diag] read_status_delta failed: off=%d err=%r', last_offset, e)
            return last_offset, []

        blocks = []
        current = []
        # 记录最后一个完整 '}' 在 new_content 中的字节偏移
        last_complete_end = 0

        for line in new_content.split('\n'):
            current.append(line)
            if line.rstrip() == '}':
                block_text = '\n'.join(current)
                try:
                    json.loads(block_text)  # 验证可解析
                    blocks.append(json.loads(block_text))
                    # 计算这个 block 在原始内容中的结束字节位置
                    # join 用的是 \n，所以字节数 = sum(len(line) + 1 for line in current)
                    block_bytes = sum(len(l.encode('utf-8')) + 1 for l in current)
                    last_complete_end += block_bytes
                except json.JSONDecodeError:
                    pass
                current = []

        # offset 只推进到最后一个完整 JSON 块的位置
        # 不完整的尾部内容下次重新读取
        if last_complete_end > 0:
            new_offset = last_offset + last_complete_end
        # else: 没有完整块，offset 不变，下次重新读

        return new_offset, blocks

    @staticmethod
    def calc_instant_metrics(job, st_map):
        """从 FIO status JSON 的单个 job 计算瞬时指标（差分）。

        差分公式：IOPS = Δtotal_ios / Δelapsed，BW 同理（io_bytes 转 MiB）。
        首个采样点无前值，直接取 FIO 输出的累计均值。

        当 FIO 跳秒（dt > 1）时，把 IO 增量均匀分配到跳过的每一秒，
        为每个秒都生成一个数据点，避免前端图表出现 IOPS 减半/翻倍的视觉抖动。

        Args:
            job: FIO status JSON 中的单个 job 对象
            st_map: 该子任务的前一次状态（prev_elapsed/prev_total_ios 等），会被就地更新

        Returns:
            dict（写入 latency_samples 的一行）或 list[dict]（dt>1 时多行）或 None（跳过重复/无数据）
        """
        elapsed = job.get('elapsed', 0)
        if elapsed <= st_map['prev_elapsed']:
            return None

        # 首次采样时从 DB 获取子任务启动时间，用于计算 timestamp
        if st_map['subtask_start_time'] is None:
            try:
                conn_tmp = get_db_connection()
                c_tmp = conn_tmp.cursor()
                c_tmp.execute('SELECT started_at FROM task_nodes WHERE id=?',
                              (st_map['sub_task_id'],))
                row = c_tmp.fetchone()
                conn_tmp.close()
                if row and row['started_at']:
                    st_map['subtask_start_time'] = datetime.strptime(
                        row['started_at'], '%Y-%m-%d %H:%M:%S')
            except Exception as e:
                logger.warning(f'[orchestrator] calc_instant_metrics: subtask start time lookup: {str(e)[:80]}')

        read_stats = job.get('read', {})
        write_stats = job.get('write', {})

        cur_ios_r = read_stats.get('total_ios', 0)
        cur_ios_w = write_stats.get('total_ios', 0)
        cur_bytes_r = read_stats.get('io_bytes', 0)
        cur_bytes_w = write_stats.get('io_bytes', 0)
        dt = elapsed - st_map['prev_elapsed']

 # 时延指标（clat_ns → us）
        # status_interval.log 中的 clat_ns.mean 是累计平均时延（从启动到当前），
        # 用加权差分计算瞬时时延：lat_instant = (cur_mean*cur_ios - prev_mean*prev_ios) / delta_ios
        # 这样时延能反映每秒波动（IOPS 下降时延上升，IOPS 恢复时延下降）
        read_clat = read_stats.get('clat_ns', {})
        write_clat = write_stats.get('clat_ns', {})
        pctile = read_clat.get('percentile', {}) or write_clat.get('percentile', {})

        cur_mean_r = read_clat.get('mean', 0) or 0
        cur_mean_w = write_clat.get('mean', 0) or 0
        # 保存原始 prev_elapsed（用于判断是否为首次采样），必须在引用前赋值
        prev_elapsed = st_map['prev_elapsed']
        # 瞬时时延差分计算（加权差分）
        if dt > 0 and prev_elapsed > 0:
            delta_ios_r = cur_ios_r - st_map['prev_total_ios_read']
            delta_ios_w = cur_ios_w - st_map['prev_total_ios_write']
            prev_mean_r = st_map.get('prev_lat_mean_read', 0)
            prev_mean_w = st_map.get('prev_lat_mean_write', 0)
            # 加权差分：瞬时时延 = (当前累计总时延 - 上次累计总时延) / ΔIO
            if delta_ios_r > 0:
                instant_mean_r = (cur_mean_r * cur_ios_r - prev_mean_r * st_map['prev_total_ios_read']) / delta_ios_r
            else:
                instant_mean_r = cur_mean_r
            if delta_ios_w > 0:
                instant_mean_w = (cur_mean_w * cur_ios_w - prev_mean_w * st_map['prev_total_ios_write']) / delta_ios_w
            else:
                instant_mean_w = cur_mean_w
            # read+write 加权合并
            total_delta = delta_ios_r + delta_ios_w
            if total_delta > 0:
                lat_avg_ns = (instant_mean_r * delta_ios_r + instant_mean_w * delta_ios_w) / total_delta
            else:
                lat_avg_ns = cur_mean_r or cur_mean_w
        else:
            # 首次采样：直接取累计均值
            lat_avg_ns = cur_mean_r or cur_mean_w

        # 保存当前累计均值供下次差分
        st_map['prev_lat_mean_read'] = cur_mean_r
        st_map['prev_lat_mean_write'] = cur_mean_w

        # 差分计算 IOPS / BW（有前值时用差分，否则取 FIO 累计均值）
        if dt > 0 and st_map['prev_elapsed'] > 0:
            # dt > 1: FIO 跳秒，把增量均匀分配到每一秒，避免减半/翻倍抖动
            delta_ios_r = cur_ios_r - st_map['prev_total_ios_read']
            delta_ios_w = cur_ios_w - st_map['prev_total_ios_write']
            delta_bytes_r = cur_bytes_r - st_map['prev_io_bytes_read']
            delta_bytes_w = cur_bytes_w - st_map['prev_io_bytes_write']

            iops_read = delta_ios_r / dt
            iops_write = delta_ios_w / dt
            bw_read = delta_bytes_r / dt / 1024 / 1024
            bw_write = delta_bytes_w / dt / 1024 / 1024
        else:
            iops_read = read_stats.get('iops', 0)
            iops_write = write_stats.get('iops', 0)
            bw_read = read_stats.get('bw', 0) / 1024 if 'bw' in read_stats else 0
            bw_write = write_stats.get('bw', 0) / 1024 if 'bw' in write_stats else 0

        # 更新前值（供下次差分）
        st_map['prev_elapsed'] = elapsed
        st_map['prev_total_ios_read'] = cur_ios_r
        st_map['prev_total_ios_write'] = cur_ios_w
        st_map['prev_io_bytes_read'] = cur_bytes_r
        st_map['prev_io_bytes_write'] = cur_bytes_w

        # dt > 1 且非首次采样：跳过的秒设为 NULL，IO 量归到当前秒
        # 不做均匀分配，因为 FIO 跳秒期间的 IO 产出不均匀，均匀分配会制造虚假数据
        if dt > 1 and prev_elapsed > 0:
            results = []
            for i in range(dt - 1):
                sec = prev_elapsed + 1 + i  # 跳过的秒
                ts = ''
                if st_map['subtask_start_time']:
                    ts = (st_map['subtask_start_time'] + timedelta(seconds=sec)).strftime('%Y-%m-%d %H:%M:%S')
                results.append({
                    'task_id': st_map['sub_task_id'],
                    'node_id': st_map['node_id'],
                    'second': sec,
                    'timestamp': ts,
                    'iops': None,  # NULL: 跳过的秒，不画点
                    'iops_read': None,
                    'iops_write': None,
                    'bw': None,
                    'bw_read': None,
                    'bw_write': None,
                    'lat_avg': lat_avg_ns / 1000,
                    'read_lat': read_clat.get('mean', 0) / 1000 if cur_ios_r > 0 else None,
                    'write_lat': write_clat.get('mean', 0) / 1000 if cur_ios_w > 0 else None,
                    'lat_p99': pctile.get('99.000000', 0) / 1000 if pctile else None,
                    'lat_p999': pctile.get('99.900000', 0) / 1000 if pctile else None,
                    'lat_p9999': pctile.get('99.990000', 0) / 1000 if pctile else None,
                    'lat_max': None,
                })
            # 当前秒：IO 总量归到这里
            ts = ''
            if st_map['subtask_start_time']:
                ts = (st_map['subtask_start_time'] + timedelta(seconds=elapsed)).strftime('%Y-%m-%d %H:%M:%S')
            results.append({
                'task_id': st_map['sub_task_id'],
                'node_id': st_map['node_id'],
                'second': elapsed,
                'timestamp': ts,
                'iops': iops_read + iops_write,
                'iops_read': iops_read,
                'iops_write': iops_write,
                'bw': bw_read + bw_write,
                'bw_read': bw_read,
                'bw_write': bw_write,
                'lat_avg': lat_avg_ns / 1000,
                'read_lat': read_clat.get('mean', 0) / 1000 if cur_ios_r > 0 else None,
                'write_lat': write_clat.get('mean', 0) / 1000 if cur_ios_w > 0 else None,
                'lat_p99': pctile.get('99.000000', 0) / 1000 if pctile else None,
                'lat_p999': pctile.get('99.900000', 0) / 1000 if pctile else None,
                'lat_p9999': pctile.get('99.990000', 0) / 1000 if pctile else None,
                'lat_max': None,
            })
            return results

        ts = ''
        if st_map['subtask_start_time']:
            ts = (st_map['subtask_start_time'] + timedelta(seconds=elapsed)).strftime('%Y-%m-%d %H:%M:%S')

        # 更新前值（供下次差分）
        st_map['prev_elapsed'] = elapsed
        st_map['prev_total_ios_read'] = cur_ios_r
        st_map['prev_total_ios_write'] = cur_ios_w
        st_map['prev_io_bytes_read'] = cur_bytes_r
        st_map['prev_io_bytes_write'] = cur_bytes_w

        return {
            'task_id': st_map['sub_task_id'],
            'node_id': st_map['node_id'],
            'second': elapsed,
            'timestamp': ts,
            'iops': iops_read + iops_write,
            'iops_read': iops_read,
            'iops_write': iops_write,
            'bw': bw_read + bw_write,
            'bw_read': bw_read,
            'bw_write': bw_write,
            'lat_avg': lat_avg_ns / 1000,
            'read_lat': read_clat.get('mean', 0) / 1000 if cur_ios_r > 0 else None,
            'write_lat': write_clat.get('mean', 0) / 1000 if cur_ios_w > 0 else None,
            'lat_p99': pctile.get('99.000000', 0) / 1000 if pctile else None,
            'lat_p999': pctile.get('99.900000', 0) / 1000 if pctile else None,
            'lat_p9999': pctile.get('99.990000', 0) / 1000 if pctile else None,
            'lat_max': None,  # NULL: 由最终 collector 从 clat.1.log 每秒窗口 max 填充
        }

    @staticmethod
    def write_latency_samples(task_id, rows):
        """批量写入 latency_samples 表。

        Args:
            task_id: 任务 ID（用于日志，不参与 SQL）
            rows: calc_instant_metrics 返回的 dict 列表
        """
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

    def fill_zero_samples(self, task_id, job_subtask_map, no_data_count, incremental_interval):
        """当检测到无数据时，填充零值行到 latency_samples 表。

        FIO hang 期间 status_interval.log 不增长，图表会出现空白间隙。
        此方法在无数据周期填充零值行，使图表显示 IOPS=0 而非空白。
        使用 INSERT OR REPLACE，真实数据恢复后自动覆盖零值。

        Args:
            task_id: 主任务 ID
            job_subtask_map: Job→子任务映射及差分状态列表
            no_data_count: 当前连续无数据次数（从 1 开始）
            incremental_interval: 增量采集间隔（秒）
        """
        rows = []
        for st_map in job_subtask_map:
            # 获取子任务启动时间（用于计算 timestamp）
            if st_map['subtask_start_time'] is None:
                try:
                    conn_tmp = get_db_connection()
                    c_tmp = conn_tmp.cursor()
                    c_tmp.execute('SELECT started_at FROM task_nodes WHERE id=?',
                                  (st_map['sub_task_id'],))
                    row = c_tmp.fetchone()
                    conn_tmp.close()
                    if row and row['started_at']:
                        st_map['subtask_start_time'] = datetime.strptime(
                            row['started_at'], '%Y-%m-%d %H:%M:%S')
                except Exception as e:
                    logger.warning(f'[orchestrator] fill_zero_samples: start time lookup: {str(e)[:80]}')

            # 计算本次填充的起始 second：
            # prev_elapsed 是最后收到真实数据的 elapsed
            # 第 1 次无数据填充 prev_elapsed+1 ~ prev_elapsed+incremental_interval
            # 第 2 次无数据填充 prev_elapsed+incremental_interval+1 ~ prev_elapsed+2*incremental_interval
            fill_start = st_map['prev_elapsed'] + (no_data_count - 1) * incremental_interval + 1
            for i in range(incremental_interval):
                elapsed = fill_start + i
                ts = ''
                if st_map['subtask_start_time']:
                    ts = (st_map['subtask_start_time'] + timedelta(seconds=elapsed)).strftime('%Y-%m-%d %H:%M:%S')
                rows.append({
                    'task_id': st_map['sub_task_id'],
                    'node_id': st_map['node_id'],
                    'second': elapsed,
                    'timestamp': ts,
                    'iops': 0, 'iops_read': 0, 'iops_write': 0,
                    'bw': 0, 'bw_read': 0, 'bw_write': 0,
                    'lat_avg': 0,
                    'read_lat': None, 'write_lat': None,
                    'lat_p99': None, 'lat_p999': None, 'lat_p9999': None, 'lat_max': None,
                })

        if rows:
            self.write_latency_samples(task_id, rows)
            self._log(task_id, f'[无数据补零] {len(rows)} 个数据点已填充为零值 (no_data_count={no_data_count})')