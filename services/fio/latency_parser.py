# -*- coding: utf-8 -*-
"""
FIO 秒级延迟数据解析服务
兼容 FIO 2.x 和 3.x 的文本输出格式
"""
import re


class LatencyParser:
    """从 FIO --status-interval=1 的文本输出中解析秒级延迟数据"""

    @staticmethod
    def _parse_direction(text):
        """
        解析单个方向（read 或 write）的数据
        
        Args:
            text: 包含单个方向数据的文本块
            
        Returns:
            {'iops': float, 'bw': float, 'lat_avg': float, 'lat_p99': float, ...} 或 None
        """
        result = {'iops': 0, 'bw': 0, 'lat_avg': 0, 'lat_p99': 0, 'lat_p999': 0, 'lat_p9999': 0, 'lat_max': 0, 'io_kb': 0}
        
        # 提取累计 IO
        io_match = re.search(r'io=([0-9.]+)\s*(KB|MB|GB|B)', text)
        if io_match:
            io_val = float(io_match.group(1))
            io_unit = io_match.group(2)
            if io_unit == 'B':
                io_val = io_val / 1024.0
            elif io_unit == 'MB':
                io_val = io_val * 1024.0
            elif io_unit == 'GB':
                io_val = io_val * 1024.0 * 1024.0
            result['io_kb'] = io_val
        
        # 提取 IOPS（兼容大小写）
        # FIO 3.x: "IOPS=14023"  or  "IOPS=14023,"
        # FIO 2.x: "iops=14023," in "read : io=..., bw=..., iops=14023, runt=..."
        iops_match = re.search(r'[Ii][Oo][Pp][Ss]=([0-9.]+)', text)
        if iops_match:
            result['iops'] = float(iops_match.group(1))
        
        # 提取 BW（兼容多种格式）
        # FIO 3.x: "BW=6218KiB/s" 或 "BW=224.5MiB/s" 或 "BW=170B/s"
        # FIO 2.x: "bw=223396KB/s"
        # 支持纯 B/s（无前缀）、KiB/s、MiB/s、GiB/s
        bw_match = re.search(r'[Bb][Ww]=([0-9.]+)\s*([KMG]?i?B)/s', text)
        if bw_match:
            bw_val = float(bw_match.group(1))
            bw_unit = bw_match.group(2)
            if bw_unit in ('MiB', 'MB'):
                result['bw'] = bw_val
            elif bw_unit in ('KiB', 'KB'):
                result['bw'] = bw_val / 1024.0
            elif bw_unit in ('GiB', 'GB'):
                result['bw'] = bw_val * 1024.0
            elif bw_unit in ('B', 'iB'):
                result['bw'] = bw_val / (1024.0 * 1024.0)
        
        # 提取 clat avg
        clat_match = re.search(r'clat \((\w+)\):.*avg=\s*([0-9.]+)', text)
        if clat_match:
            unit = clat_match.group(1)
            avg = float(clat_match.group(2))
            if unit == 'nsec':
                avg = avg / 1000.0
            elif unit == 'msec':
                avg = avg * 1000.0
            result['lat_avg'] = avg

        # 提取 clat max (支持 K/M 后缀，如 "1726.8K")
        clat_max_match = re.search(r'clat \((\w+)\):.*max=\s*([0-9.]+)([KMG]?)', text)
        if clat_max_match:
            unit = clat_max_match.group(1)
            max_val = float(clat_max_match.group(2))
            suffix = clat_max_match.group(3)
            # Handle K/M/G suffixes
            if suffix == 'K':
                max_val = max_val * 1000.0
            elif suffix == 'M':
                max_val = max_val * 1000000.0
            elif suffix == 'G':
                max_val = max_val * 1000000000.0
            # Convert to usec base unit
            if unit == 'nsec':
                max_val = max_val / 1000.0
            elif unit == 'msec':
                max_val = max_val * 1000.0
            result['lat_max'] = max_val

        # 提取 clat/lat percentiles（兼容 FIO 2.x 的 "lat percentiles" 和 FIO 3.x 的 "clat percentiles"）
        perc_unit_match = re.search(r'(clat |lat )?percentiles \((\w+)\)', text)
        perc_unit = perc_unit_match.group(2) if perc_unit_match else 'usec'
        
        def convert_perc(val, unit):
            if unit == 'nsec':
                return val / 1000.0
            elif unit == 'msec':
                return val * 1000.0
            return val  # usec
        
        p99_match = re.search(r'99\.00th=\[\s*(\d+)', text)
        p999_match = re.search(r'99\.90th=\[\s*(\d+)', text)
        p9999_match = re.search(r'99\.99th=\[\s*(\d+)', text)
        
        if p99_match:
            result['lat_p99'] = convert_perc(float(p99_match.group(1)), perc_unit)
        if p999_match:
            result['lat_p999'] = convert_perc(float(p999_match.group(1)), perc_unit)
        if p9999_match:
            result['lat_p9999'] = convert_perc(float(p9999_match.group(1)), perc_unit)
        
        return result if result['iops'] > 0 else None

    @staticmethod
    def _split_directions(segment):
        """
        把一个统计段拆分成 read 和 write 两部分
        
        FIO 输出格式：
        FIO 3.x:
          read: IOPS=14023, BW=...
            clat (usec): ...
            lat percentiles (usec):
             | 99.00th=...
          write: IOPS=14006, BW=...
            clat (usec): ...
            lat percentiles (usec):
             | 99.00th=...
        
        FIO 2.x:
          read : io=..., bw=..., iops=..., runt=...
            clat (usec): ...
            clat percentiles (usec):
             | 99.00th=...
          write: io=..., bw=..., iops=..., runt=...
            clat (usec): ...
            clat percentiles (usec):
             | 99.00th=...
        """
        directions = []
        
        # 找 read 和 write 段的起始位置
        # 兼容 "read:" "read :" "write:" "write :"
        positions = []
        for m in re.finditer(r'^  (read|write)\s*:', segment, re.MULTILINE):
            positions.append((m.start(), m.group(1)))
        
        if not positions:
            # 没找到 read/write 标记，整段作为一个方向
            return [('unknown', segment)]
        
        for i, (pos, direction) in enumerate(positions):
            if i + 1 < len(positions):
                text = segment[pos:positions[i+1][0]]
            else:
                # 最后一个方向，截取到 "lat (usec)" 或 "cpu" 行之前
                text = segment[pos:]
                # 找到 "lat (usec) :" 或 "lat (msec) :" 汇总行（包含百分比分布）作为结束
                # 区分两种 lat 行：
                #   IO latency 行: "     lat (usec): min=..., max=..., avg=..."  无百分比
                #   汇总分布行:    "    lat (usec) : 250=4.18%, 500=44.50%"      有百分比 %
                end_match = re.search(r'^\s+lat \(\w+\)\s*:.*\d+\.\d+%', text, re.MULTILINE)
                if end_match:
                    text = text[:end_match.start()]
            
            directions.append((direction, text))
        
        return directions

    @staticmethod
    def parse_interval_file(text_content, bs_hint=None):
        """
        解析 FIO 文本输出，提取每秒的延迟数据

        支持：
        - FIO 2.x 和 3.x 格式
        - 纯读、纯写、混合读写
        - 混合读写时：IOPS/BW 求和，lat_avg 按 delta_ios 加权平均，P99/P999/P9999 取最大值

        Args:
            text_content: FIO 文本输出
            bs_hint: 可选的块大小提示（如 '4k', '64k', '1m'），用于修正 IOPS 计算
        """
        # 按 "groupid=0" 分段
        segments = re.split(r'(?=.+\(groupid=0)', text_content)
        segments = [s.strip() for s in segments if 'groupid=0' in s]

        samples = []
        for i, segment in enumerate(segments):
            sample = {
                'second': i + 1,
                'iops': 0, 'bw': 0,
                'lat_avg': None, 'lat_p99': None, 'lat_p999': None, 'lat_p9999': None, 'lat_max': None,
                'timestamp': '',
            }

            # 提取节点本地时间戳
            time_match = re.search(r'pid=\d+:\s+(.+?\d{4})\s*$', segment, re.MULTILINE)
            if time_match:
                sample['timestamp'] = time_match.group(1).strip()

            # 拆分 read/write 方向
            directions = LatencyParser._split_directions(segment)

            # Parse each direction separately for delta computation
            dir_results = {}
            for direction, dir_text in directions:
                dir_result = LatencyParser._parse_direction(dir_text)
                if dir_result is not None:
                    dir_results[direction] = dir_result

            # Extract bs_kb for delta IO count computation
            if bs_hint:
                bs_str = str(bs_hint).lower().strip()
                if bs_str.endswith('m'):
                    bs_kb = float(bs_str[:-1]) * 1024
                elif bs_str.endswith('k'):
                    bs_kb = float(bs_str[:-1])
                else:
                    bs_kb = float(bs_str) / 1024
            else:
                # Fallback: estimate from first available direction
                bs_kb = 4
                for d in dir_results.values():
                    if d['iops'] > 0 and d.get('io_kb', 0) > 0:
                        bs_kb = d['io_kb'] / d['iops']
                        break

            # Compute delta lat_avg per direction, then combine
            total_iops = sum(d['iops'] for d in dir_results.values())
            total_bw = sum(d['bw'] for d in dir_results.values())
            total_io_kb = sum(d.get('io_kb', 0) for d in dir_results.values())

            # Store cumulative values for this sample (for later delta computation)
            sample['_cum_read_io_kb'] = dir_results.get('read', {}).get('io_kb', 0)
            sample['_cum_write_io_kb'] = dir_results.get('write', {}).get('io_kb', 0)
            sample['_cum_read_lat_avg'] = dir_results.get('read', {}).get('lat_avg', 0)
            sample['_cum_write_lat_avg'] = dir_results.get('write', {}).get('lat_avg', 0)
            sample['_cum_read_ios'] = sample['_cum_read_io_kb'] / bs_kb if bs_kb > 0 else 0
            sample['_cum_write_ios'] = sample['_cum_write_io_kb'] / bs_kb if bs_kb > 0 else 0

            # For boundary detection (first sample uses cumulative directly)
            is_first = (i == 0)

            # Compute delta lat_avg using previous sample's cumulative values
            if is_first and total_iops > 0:
                # First sample: use cumulative avg as initial value (boundary)
                weighted_lat_sum = 0
                for d in dir_results.values():
                    weighted_lat_sum += d['iops'] * d['lat_avg']
                sample['lat_avg'] = round(weighted_lat_sum / total_iops, 2) if total_iops > 0 else None
                sample['_is_boundary'] = True
            else:
                # Delta computation requires previous sample
                sample['_is_boundary'] = False

            # lat_max: take max from all directions
            max_lat_max = 0
            for d in dir_results.values():
                max_lat_max = max(max_lat_max, d.get('lat_max', 0))
            sample['lat_max'] = round(max_lat_max, 2) if max_lat_max > 0 else None

            # Directly extract percentile data from entire segment (compatible with FIO 2.x)
            all_perc_units = re.findall(r'(clat |lat )?percentiles \((\w+)\)', segment)
            perc_unit = all_perc_units[-1][1] if all_perc_units else 'usec'

            def convert_perc(val, unit):
                if unit == 'nsec':
                    return val / 1000.0
                elif unit == 'msec':
                    return val * 1000.0
                return val

            # Extract all 99.00th and take max
            max_p99 = 0
            for p99_m in re.finditer(r'99\.00th=\[\s*(\d+)', segment):
                max_p99 = max(max_p99, convert_perc(float(p99_m.group(1)), perc_unit))

            max_p999 = 0
            for p999_m in re.finditer(r'99\.90th=\[\s*(\d+)', segment):
                max_p999 = max(max_p999, convert_perc(float(p999_m.group(1)), perc_unit))

            max_p9999 = 0
            for p9999_m in re.finditer(r'99\.99th=\[\s*(\d+)', segment):
                max_p9999 = max(max_p9999, convert_perc(float(p9999_m.group(1)), perc_unit))

            sample['lat_p99'] = round(max_p99, 2) if max_p99 > 0 else None
            sample['lat_p999'] = round(max_p999, 2) if max_p999 > 0 else None
            sample['lat_p9999'] = round(max_p9999, 2) if max_p9999 > 0 else None

            sample['iops'] = round(total_iops, 2)
            sample['bw'] = round(total_bw, 2)
            sample['_io_kb'] = round(total_io_kb, 2)

            samples.append(sample)

        # Separate summary (last segment) from samples - summary keeps cumulative values
        summary = None
        if len(samples) >= 1:
            summary = samples.pop()
            # Summary retains the cumulative lat_avg from the last segment as final value
            # Compute summary lat_avg from cumulative counters (weighted by total IOs)
            sum_read_ios = summary.get('_cum_read_ios', 0)
            sum_write_ios = summary.get('_cum_write_ios', 0)
            sum_read_lat = summary.get('_cum_read_lat_avg', 0)
            sum_write_lat = summary.get('_cum_write_lat_avg', 0)
            total_ios = sum_read_ios + sum_write_ios
            if total_ios > 0:
                summary_lat = (sum_read_lat * sum_read_ios + sum_write_lat * sum_write_ios) / total_ios
                summary['lat_avg'] = round(summary_lat, 2)
            else:
                summary['lat_avg'] = round((sum_read_lat + sum_write_lat) / 2, 2) if (sum_read_lat > 0 or sum_write_lat > 0) else 0

        # Compute delta lat_avg for non-boundary samples using cumulative counters
        if len(samples) >= 2:
            # Determine bs_kb from bs_hint or estimate
            if bs_hint:
                bs_str = str(bs_hint).lower().strip()
                if bs_str.endswith('m'):
                    bs_kb = float(bs_str[:-1]) * 1024
                elif bs_str.endswith('k'):
                    bs_kb = float(bs_str[:-1])
                else:
                    bs_kb = float(bs_str) / 1024
            else:
                first = samples[0]
                if first.get('_cum_read_io_kb', 0) > 0:
                    bs_kb = first['_cum_read_io_kb'] / (first['_cum_read_ios'] if first['_cum_read_ios'] > 0 else 1)
                elif first.get('_cum_write_io_kb', 0) > 0:
                    bs_kb = first['_cum_write_io_kb'] / (first['_cum_write_ios'] if first['_cum_write_ios'] > 0 else 1)
                else:
                    bs_kb = 4

            # Validate bs_kb
            if bs_kb < 0.5 or bs_kb > 4096:
                bs_kb = 4

            for i in range(1, len(samples)):
                prev = samples[i - 1]
                curr = samples[i]

                # Get cumulative values per direction
                prev_read_io = prev.get('_cum_read_io_kb', 0)
                curr_read_io = curr.get('_cum_read_io_kb', 0)
                prev_write_io = prev.get('_cum_write_io_kb', 0)
                curr_write_io = curr.get('_cum_write_io_kb', 0)

                prev_read_ios = prev.get('_cum_read_ios', 0)
                curr_read_ios = curr.get('_cum_read_ios', 0)
                prev_write_ios = prev.get('_cum_write_ios', 0)
                curr_write_ios = curr.get('_cum_write_ios', 0)

                prev_read_lat = prev.get('_cum_read_lat_avg', 0)
                curr_read_lat = curr.get('_cum_read_lat_avg', 0)
                prev_write_lat = prev.get('_cum_write_lat_avg', 0)
                curr_write_lat = curr.get('_cum_write_lat_avg', 0)

                # Compute delta IO counts
                read_delta_ios = curr_read_ios - prev_read_ios if curr_read_ios > prev_read_ios else 0
                write_delta_ios = curr_write_ios - prev_write_ios if curr_write_ios > prev_write_ios else 0

                # Compute delta latency per direction
                def compute_delta_lat(prev_avg, prev_ios, curr_avg, curr_ios):
                    delta_ios = curr_ios - prev_ios
                    if delta_ios <= 0:
                        return None
                    return (curr_avg * curr_ios - prev_avg * prev_ios) / delta_ios

                read_delta_lat = compute_delta_lat(prev_read_lat, prev_read_ios, curr_read_lat, curr_read_ios)
                write_delta_lat = compute_delta_lat(prev_write_lat, prev_write_ios, curr_write_lat, curr_write_ios)

                # Combine weighted by delta_ios
                total_delta_ios = (read_delta_ios if read_delta_ios > 0 else 0) + (write_delta_ios if write_delta_ios > 0 else 0)

                if total_delta_ios > 0:
                    if read_delta_lat is not None and write_delta_lat is not None:
                        combined_lat = (read_delta_lat * read_delta_ios + write_delta_lat * write_delta_ios) / total_delta_ios
                    elif read_delta_lat is not None:
                        combined_lat = read_delta_lat
                    elif write_delta_lat is not None:
                        combined_lat = write_delta_lat
                    else:
                        combined_lat = None
                    curr['lat_avg'] = round(combined_lat, 2) if combined_lat is not None else None
                else:
                    curr['lat_avg'] = None

        # Step 3: Set P99/P999/P9999/lat_max to NULL in sampling layer (only keep in summary)
        for s in samples:
            s['lat_p99'] = None
            s['lat_p999'] = None
            s['lat_p9999'] = None
            s['lat_max'] = None

        def _cleanup_internal_fields(samples):
            """统一清理内部临时字段，必须在所有 delta 计算完成后调用"""
            internal_keys = [
                '_io_kb', '_cum_read_io_kb', '_cum_write_io_kb',
                '_cum_read_lat_avg', '_cum_write_lat_avg',
                '_cum_read_ios', '_cum_write_ios',
                '_is_boundary',
            ]
            for s in samples:
                for k in internal_keys:
                    s.pop(k, None)

        # Fix IOPS/BW delta only if runt bug detected
        if len(samples) >= 2:
            iops_values = [s['iops'] for s in samples if s['iops'] > 0]
            summary_iops = summary.get('iops', 0) if summary else 0

            need_delta_recalc = False
            if iops_values and summary_iops > 0:
                median_iops = sorted(iops_values)[len(iops_values) // 2]
                if median_iops < summary_iops * 0.5:
                    need_delta_recalc = True

            if need_delta_recalc:
                if bs_hint:
                    bs_str = str(bs_hint).lower().strip()
                    if bs_str.endswith('m'):
                        bs_kb = float(bs_str[:-1]) * 1024
                    elif bs_str.endswith('k'):
                        bs_kb = float(bs_str[:-1])
                    else:
                        bs_kb = float(bs_str) / 1024
                else:
                    first = samples[0]
                    if first['iops'] > 0 and first.get('_io_kb', 0) > 0:
                        bs_kb = first['_io_kb'] / first['iops']
                    else:
                        bs_kb = 4
                    if bs_kb < 0.5 or bs_kb > 4096:
                        bs_kb = 4

                for i in range(1, len(samples)):
                    prev_io = samples[i - 1].get('_io_kb', 0)
                    curr_io = samples[i].get('_io_kb', 0)
                    if prev_io > 0 and curr_io > prev_io:
                        delta_io_kb = curr_io - prev_io
                        samples[i]['iops'] = round(delta_io_kb / bs_kb, 2)
                        samples[i]['bw'] = round(delta_io_kb / 1024.0, 2)

        # Clean up internal fields after all delta computations are done
        _cleanup_internal_fields(samples)

        # Summary: keep cumulative values as-is (final accumulated state)
        if summary is None:
            summary = samples[-1] if samples else {}

        return {
            'samples': samples,
            'summary': summary,
        }
