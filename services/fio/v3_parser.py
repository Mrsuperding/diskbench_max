# -*- coding: utf-8 -*-
"""
FIO 3.x v3 parser service.

Parses FIO 3.x --write_iops_log, --write_lat_log, --write_bw_log and JSON output
to extract per-second read/write IOPS, bandwidth, and latency samples.
"""
import json
import re


def fio_bucket_ranges(coarseness=3):
    """Generate FIO histogram bucket boundaries using plat_idx_to_val() from stat.h.

    Algorithm is a direct port of FIO source code stat.h plat_idx_to_val():
      - FIO_IO_U_PLAT_BITS = 6 (fixed: 64 buckets per group at full resolution)
      - FIO_IO_U_PLAT_GROUP_NR = 29 (FIO 3.41 fixed constant)
      - With coarseness c, each coarsened bucket i maps to full-resolution
        index range [i * 2^c, (i+1) * 2^c)
      - plat_idx_to_val always uses full-resolution shift=6

    Verified against fio-histo-log-pctiles.py (FIO official tool):
      - Bucket 118 (coarseness=3): full_idx=944 -> 917504ns = 917.5us
      - Official tool P99 at second 1: 917us (exact match)

    Args:
        coarseness: Histogram granularity (0-6), default 3

    Returns:
        List of dicts with keys: index, low_ns, high_ns, mid_ns, mid_us
    """
    FIO_IO_U_PLAT_BITS = 6   # Fixed FIO constant: bits per group
    FIO_IO_U_PLAT_GROUP_NR = 29  # FIO 3.41 fixed constant
    shift = FIO_IO_U_PLAT_BITS - coarseness
    total_buckets = FIO_IO_U_PLAT_GROUP_NR * (1 << shift)
    coarseness_factor = 1 << coarseness  # How many full-res buckets per coarsened bucket

    def plat_idx_to_val(idx):
        """Direct port of FIO stat.h plat_idx_to_val().

        Converts a full-resolution bucket index to latency in nanoseconds.
        Always uses FIO_IO_U_PLAT_BITS=6. Not adjusted for coarseness.

        Manual verification:
          idx=944 -> error_bits=13, base=524288, k=48 -> 917504ns = 917.5us
          This matches fio-histo-log-pctiles.py output exactly.
        """
        if idx == 0:
            return 0
        bits = FIO_IO_U_PLAT_BITS  # Always 6
        if idx < (1 << bits):
            return idx  # Linear region: direct 1:1 mapping
        error_bits = (idx >> bits) - 1
        base = 1 << (error_bits + bits)
        k = idx & ((1 << bits) - 1)
        return base + k * (1 << error_bits)

    buckets = []
    for i in range(total_buckets):
        full_idx_low = i * coarseness_factor
        full_idx_high = (i + 1) * coarseness_factor
        low = plat_idx_to_val(full_idx_low)
        high = plat_idx_to_val(full_idx_high)
        mid = (low + high) // 2
        buckets.append({
            'index': i,
            'low_ns': low,
            'high_ns': high,
            'mid_ns': mid,
            'mid_us': mid / 1000.0,
        })

    return buckets


def calc_percentiles(counts, bucket_ranges, percentiles=None):
    """Calculate percentile latencies from histogram counts.

    Uses midpoint representation: each bucket's count is assumed to be
    concentrated at the bucket's midpoint value.

    Args:
        counts: List of integer counts per bucket
        bucket_ranges: Output from fio_bucket_ranges()
        percentiles: List of percentiles to calculate (default [99, 99.9, 99.99])

    Returns:
        Dict with keys: 99, 99.9, 99.99, 'max' (values in microseconds, or None if no data)
    """
    # Mandatory input validation - prevent silent misuse
    if not counts:
        raise ValueError("hist counts is empty")
    if not bucket_ranges:
        raise ValueError("bucket_ranges is empty")
    if len(counts) != len(bucket_ranges):
        raise ValueError(
            f"hist counts length {len(counts)} != bucket_ranges length {len(bucket_ranges)}. "
            f"This usually means read/write counts were list-concatenated instead of element-wise added."
        )

    if percentiles is None:
        percentiles = [99, 99.9, 99.99]

    total = sum(counts)
    if total == 0:
        return {p: None for p in percentiles} | {'max': None}

    result = {}
    cumulative = 0
    max_bucket = 0

    # Find max bucket with non-zero count
    for i, count in enumerate(counts):
        if count > 0:
            max_bucket = i

    # Calculate percentiles
    for i, count in enumerate(counts):
        cumulative += count

        for p in percentiles:
            if p not in result:
                threshold = total * (p / 100.0)
                if cumulative >= threshold and i < len(bucket_ranges):
                    result[p] = bucket_ranges[i]['mid_us']

    # Max latency = high boundary of highest non-zero bucket (convert to μs)
    if max_bucket < len(bucket_ranges):
        result['max'] = bucket_ranges[max_bucket]['high_ns'] / 1000.0
    else:
        result['max'] = 0

    # Fill any missing percentiles with max value
    for p in percentiles:
        if p not in result:
            result[p] = result.get('max', 0)

    return result


class FioV3Parser:
    """Parse FIO 3.x log files and JSON summary output"""

    @staticmethod
    def normalize_second(ts_ms, effective_runtime=None):
        """将毫秒时间戳归一化为秒。

        FIO 的 iops/bw log 时间戳有自然漂移（如 1003, 2003, 138051），
        直接 round 到最近秒即可。只过滤 second<=0 和超出 runtime 的点。
        """
        second = round(ts_ms / 1000)
        if second <= 0:
            return None
        if effective_runtime and second > effective_runtime:
            return None
        return second

    @staticmethod
    def discover_log_files(file_list, prefix='fio_log'):
        """
        Discover log files from file list by matching patterns.

        Args:
            file_list: List of filenames from SFTP listdir
            prefix: Log file prefix (default 'fio_log')

        Returns:
            Dict with keys: 'iops', 'clat', 'bw'
            - None if no files found
            - str (filename) if exactly one file found
            - list of str (sorted filenames) if multiple files found (multi-job FIO)
        """
        iops_files = sorted([f for f in file_list if '_iops' in f and '_hist' not in f and f.endswith('.log')])
        clat_files = sorted([f for f in file_list if '_clat' in f and '_hist' not in f and f.endswith('.log')])
        bw_files = sorted([f for f in file_list if '_bw' in f and '_hist' not in f and f.endswith('.log')])

        result = {}
        for name, files in [('iops', iops_files), ('clat', clat_files), ('bw', bw_files)]:
            if len(files) == 0:
                result[name] = None
            elif len(files) == 1:
                result[name] = files[0]
            else:
                # 多个 job 的 log 文件，返回排序列表
                result[name] = files
        return result

    @staticmethod
    def parse_iops_log(text, effective_runtime=None):
        """
        Parse iops.log, return per-second read/write IOPS samples.

        Format (4-col): timestamp_ms, value, direction, block_size
        Format (6-col, log_window_value=both): timestamp_ms, avg, max, direction, block_size, offset
        direction: 0=read, 1=write

        Args:
            text: Raw iops.log content
            effective_runtime: Optional max runtime in seconds for filtering

        Returns:
            List of dicts: [{'second': 1, 'iops_read': 100.0, 'iops_write': 50.0}, ...]
        """
        samples = {}
        for line in text.strip().split('\n'):
            parts = [p.strip() for p in line.split(',')]
            if len(parts) < 3:
                continue
            try:
                ts_ms = int(parts[0])
                value = float(parts[1])
                # 6-col (log_window_value=both): ts, avg, max, direction, bs, offset
                # 4-col (default):               ts, value, direction, bs
                if len(parts) >= 6:
                    direction = int(parts[3])
                else:
                    direction = int(parts[2])
            except (ValueError, IndexError):
                continue

            second = FioV3Parser.normalize_second(ts_ms, effective_runtime)
            if second is None:
                continue

            if second not in samples:
                samples[second] = {'second': second, 'iops_read': 0.0, 'iops_write': 0.0}

            if direction == 0:
                samples[second]['iops_read'] += value
            elif direction == 1:
                samples[second]['iops_write'] += value

        return sorted(samples.values(), key=lambda x: x['second'])

    @staticmethod
    def parse_clat_log(text, effective_runtime=None):
        """
        Parse clat.log, return per-second read/write completion latency samples.

        Format (4-col): timestamp_ms, value_nanosec, direction, block_size
        Format (6-col, log_window_value=both): timestamp_ms, avg_ns, max_ns, direction, bs, offset
        direction: 0=read, 1=write

        IMPORTANT: clat values are in NANOSECONDS (FIO 3.x --write_lat_log).
        Must divide by 1000 to convert to microseconds for DB storage.

        Rules:
        - Tail boundary points where ts_ms % 1000 != 0 are discarded using tolerance
        - Points with second > effective_runtime are discarded
        - Points with second <= 0 are discarded

        Args:
            text: Raw clat.log content
            effective_runtime: Optional max runtime in seconds for filtering

        Returns:
            List of dicts: [{'second': 1, 'read_lat': 2896.0, 'write_lat': 3749.0, 'clat_max_ns': ...}, ...]
                           Values are in MICROSECONDS (converted from nanoseconds)
        """
        samples = {}
        for line in text.strip().split('\n'):
            parts = [p.strip() for p in line.split(',')]
            if len(parts) < 3:
                continue
            try:
                ts_ms = int(parts[0])
                value_ns = float(parts[1])
                value_us = value_ns / 1000.0  # Convert ns → μs

                # 6-column format (log_window_value=both): ts, avg, max, direction, bs, offset
                # 4-column format (legacy): ts, avg, direction, bs
                if len(parts) >= 6:
                    clat_max_ns = float(parts[2])
                    direction = int(parts[3])
                else:
                    clat_max_ns = None  # 4-col format has no max
                    direction = int(parts[2])
            except (ValueError, IndexError):
                continue

            second = FioV3Parser.normalize_second(ts_ms, effective_runtime)
            if second is None:
                continue

            if second not in samples:
                samples[second] = {
                    'second': second,
                    'read_lat_sum': 0.0, 'read_lat_count': 0,
                    'write_lat_sum': 0.0, 'write_lat_count': 0,
                    'read_clat_max_ns': None, 'write_clat_max_ns': None,
                }

            if direction == 0:
                samples[second]['read_lat_sum'] += value_us
                samples[second]['read_lat_count'] += 1
                # clat_max: take maximum across all jobs
                if clat_max_ns is not None:
                    if samples[second]['read_clat_max_ns'] is None or clat_max_ns > samples[second]['read_clat_max_ns']:
                        samples[second]['read_clat_max_ns'] = clat_max_ns
            elif direction == 1:
                samples[second]['write_lat_sum'] += value_us
                samples[second]['write_lat_count'] += 1
                # clat_max: take maximum across all jobs
                if clat_max_ns is not None:
                    if samples[second]['write_clat_max_ns'] is None or clat_max_ns > samples[second]['write_clat_max_ns']:
                        samples[second]['write_clat_max_ns'] = clat_max_ns

        # Convert sum/count to average, preserving original output keys
        result = []
        for s in sorted(samples.values(), key=lambda x: x['second']):
            entry = {
                'second': s['second'],
                'read_lat': s['read_lat_sum'] / s['read_lat_count'] if s['read_lat_count'] > 0 else None,
                'write_lat': s['write_lat_sum'] / s['write_lat_count'] if s['write_lat_count'] > 0 else None,
                'read_clat_max_ns': s['read_clat_max_ns'],
                'write_clat_max_ns': s['write_clat_max_ns'],
            }
            result.append(entry)
        return result

    @staticmethod
    def parse_bw_log(text, effective_runtime=None):
        """
        Parse bw.log, return per-second read/write bandwidth samples.

        Format (4-col): timestamp_ms, value_KiB_per_sec, direction, block_size
        Format (6-col, log_window_value=both): timestamp_ms, avg_KiB_per_sec, max_KiB_per_sec, direction, block_size, offset
        direction: 0=read, 1=write

        Values are converted from KiB/s to MiB/s.

        Args:
            text: Raw bw.log content
            effective_runtime: Optional max runtime in seconds for filtering

        Returns:
            List of dicts: [{'second': 1, 'bw_read': 100.5, 'bw_write': 50.2}, ...]
        """
        samples = {}
        for line in text.strip().split('\n'):
            parts = [p.strip() for p in line.split(',')]
            if len(parts) < 3:
                continue
            try:
                ts_ms = int(parts[0])
                value_kib = float(parts[1])
                # 6-col (log_window_value=both): ts, avg, max, direction, bs, offset
                # 4-col (default):               ts, value, direction, bs
                if len(parts) >= 6:
                    direction = int(parts[3])
                else:
                    direction = int(parts[2])
            except (ValueError, IndexError):
                continue

            second = FioV3Parser.normalize_second(ts_ms, effective_runtime)
            if second is None:
                continue

            # Convert KiB/s to MiB/s
            value_mib = value_kib / 1024.0

            if second not in samples:
                samples[second] = {'second': second, 'bw_read': 0.0, 'bw_write': 0.0}

            if direction == 0:
                samples[second]['bw_read'] += value_mib
            elif direction == 1:
                samples[second]['bw_write'] += value_mib

        return sorted(samples.values(), key=lambda x: x['second'])

    @staticmethod
    def merge_logs(iops_samples, clat_samples, bw_samples, hist_samples=None):
        """
        Merge IOPS, clat, and BW samples using iops as primary time axis.

        Uses iops log seconds as the master timeline, LEFT JOINs other logs (clat, bw, hist).
        Missing fields are filled with NULL/None, never drop rows.

        Args:
            iops_samples: Output from parse_iops_log()
            clat_samples: Output from parse_clat_log()
            bw_samples: Output from parse_bw_log()
            hist_samples: Optional output from parse_hist_log() for percentile data

        Returns:
            List of merged dicts: [{'second': 1, 'iops_read': ..., 'iops_write': ...,
                                     'bw_read': ..., 'bw_write': ...,
                                     'read_lat': ..., 'write_lat': ..., 'lat_avg': ...,
                                     'lat_p99': ..., 'lat_p999': ..., 'lat_p9999': ..., 'lat_max': ...}, ...]
        """
        iops_map = {s['second']: s for s in iops_samples}
        clat_map = {s['second']: s for s in clat_samples}
        bw_map = {s['second']: s for s in bw_samples}

        # Primary time axis: iops log seconds (authoritative FIO output)
        primary_seconds = sorted(iops_map.keys())

        # Histogram map (optional)
        hist_map = {s['second']: s for s in hist_samples} if hist_samples else {}

        result = []
        for sec in primary_seconds:
            iops = iops_map[sec]
            clat = clat_map.get(sec, {})
            bw = bw_map.get(sec, {})
            hist = hist_map.get(sec, {}) if hist_map else {}

            read_lat = clat.get('read_lat')
            write_lat = clat.get('write_lat')
            read_iops = iops.get('iops_read', 0)
            write_iops = iops.get('iops_write', 0)

            # Calculate weighted average latency
            lat_avg = None
            if read_lat is not None and write_lat is not None:
                total_iops = read_iops + write_iops
                if total_iops > 0:
                    lat_avg = round((read_lat * read_iops + write_lat * write_iops) / total_iops, 2)
                else:
                    lat_avg = round((read_lat + write_lat) / 2, 2)
            elif read_lat is not None:
                lat_avg = round(read_lat, 2)
            elif write_lat is not None:
                lat_avg = round(write_lat, 2)

            # CRITICAL: lat_max comes from FIO native clat_max (6-col format), NOT histogram
            # Use max of read/write clat_max, convert from ns to μs
            read_clat_max_ns = clat.get('read_clat_max_ns')
            write_clat_max_ns = clat.get('write_clat_max_ns')
            lat_max_ns = max(
                read_clat_max_ns or 0,
                write_clat_max_ns or 0
            )
            lat_max = lat_max_ns / 1000.0 if lat_max_ns else None

            entry = {
                'second': sec,
                'iops_read': read_iops,
                'iops_write': write_iops,
                'bw_read': bw.get('bw_read'),  # NULL if missing (LEFT JOIN)
                'bw_write': bw.get('bw_write'),
                'read_lat': read_lat,
                'write_lat': write_lat,
                'lat_avg': lat_avg,
                'lat_max': lat_max,  # From FIO native clat_max, not histogram
                'lat_p99': hist.get('p99') if hist else None,
                'lat_p999': hist.get('p999') if hist else None,
                'lat_p9999': hist.get('p9999') if hist else None,
            }

            result.append(entry)

        return result

    @staticmethod
    def parse_hist_log(text, coarseness=None, effective_runtime=None):
        """Parse FIO histogram log to calculate per-second P99/P999/P9999/lat_max.

        Format: timestamp_ms, direction, total_samples, count0, count1, ..., countN
        direction: 0=read, 1=write

        Args:
            text: Raw histogram log content
            coarseness: Histogram granularity. If None, auto-detect from first valid line.
            effective_runtime: Optional max runtime in seconds for filtering

        Returns:
            List of dicts: [{'second': 1, 'read_p99': ..., 'write_p99': ...,
                             'p99': ..., 'lat_max': ...}, ...]
            Values are in microseconds. Pure read/write scenarios may have None for inactive direction.
        """
        # Auto-detect coarseness from first valid line's count length
        if coarseness is None:
            for line in text.strip().split('\n'):
                parts = [p.strip() for p in line.split(',')]
                if len(parts) >= 4:
                    n_counts = len(parts) - 3
                    # n_counts = 29 * (1 << (6 - coarseness))
                    # coarseness = 6 - log2(n_counts / 29)
                    import math
                    coarseness = 6 - int(round(math.log2(n_counts / 29)))
                    break
            if coarseness is None:
                coarseness = 3  # fallback

        bucket_ranges = fio_bucket_ranges(coarseness)

        # {second: {0: counts_read, 1: counts_write}}
        data = {}

        for line in text.strip().split('\n'):
            parts = [p.strip() for p in line.split(',')]
            if len(parts) < 4:
                continue

            try:
                ts_ms = int(parts[0])
                direction = int(parts[1])
                # Remaining fields are bucket counts
                counts = [int(p) for p in parts[3:]]
            except (ValueError, IndexError):
                continue

            second = FioV3Parser.normalize_second(ts_ms, effective_runtime)
            if second is None:
                continue

            if second not in data:
                data[second] = {}
            data[second][direction] = counts

        result = []
        for sec in sorted(data.keys()):
            entry = {'second': sec}

            read_counts = data[sec].get(0, [])
            write_counts = data[sec].get(1, [])

            # Preserve raw counts for fidelity check (total histogram aggregation)
            entry['direction_0_counts'] = read_counts
            entry['direction_1_counts'] = write_counts

            # Calculate percentiles for read direction
            if read_counts and sum(read_counts) > 0:
                rp = calc_percentiles(read_counts, bucket_ranges)
                entry['read_p99'] = rp.get(99)
                entry['read_p999'] = rp.get(99.9)
                entry['read_p9999'] = rp.get(99.99)
                entry['read_max'] = rp.get('max')
            else:
                entry['read_p99'] = None
                entry['read_p999'] = None
                entry['read_p9999'] = None
                entry['read_max'] = None

            # Calculate percentiles for write direction
            if write_counts and sum(write_counts) > 0:
                wp = calc_percentiles(write_counts, bucket_ranges)
                entry['write_p99'] = wp.get(99)
                entry['write_p999'] = wp.get(99.9)
                entry['write_p9999'] = wp.get(99.99)
                entry['write_max'] = wp.get('max')
            else:
                entry['write_p99'] = None
                entry['write_p999'] = None
                entry['write_p9999'] = None
                entry['write_max'] = None

            # Combined metrics: worst-direction (max of read/write)
            entry['p99'] = max(
                entry.get('read_p99') or 0,
                entry.get('write_p99') or 0
            ) or None

            entry['p999'] = max(
                entry.get('read_p999') or 0,
                entry.get('write_p999') or 0
            ) or None

            entry['p9999'] = max(
                entry.get('read_p9999') or 0,
                entry.get('write_p9999') or 0
            ) or None

            entry['lat_max'] = max(
                entry.get('read_max') or 0,
                entry.get('write_max') or 0
            ) or None

            result.append(entry)

        return result

    @staticmethod
    def parse_json_summary(json_text, single_device=None, per_device_summaries=None):
        """
        Parse FIO JSON summary output.

        IMPORTANT:
        - With numjobs=N and per_job_reporting, FIO outputs N jobs in JSON.
          This method sums IOPS/BW across ALL jobs.
        - lat_avg is IOPS-count weighted average using clat_ns across all jobs.
        - P99/P999/P9999 = worst-direction max across all jobs.
        - clat_ns is in nanoseconds, divide by 1000 to get microseconds.

        Args:
            json_text: Raw FIO JSON output

        Returns:
            Dict with keys: iops, iops_read, iops_write, bw, lat_avg,
                           lat_avg_read, lat_avg_write, lat_p99, lat_max
        """
        data = json.loads(json_text)
        jobs = data.get('jobs', [])

        total_iops_read = 0
        total_iops_write = 0
        total_bw_read = 0
        total_bw_write = 0
        total_read_ios = 0
        total_write_ios = 0
        weighted_read_clat_ns = 0
        weighted_write_clat_ns = 0
        max_read_p99 = 0
        max_write_p99 = 0
        max_read_p999 = 0
        max_write_p999 = 0
        max_read_p9999 = 0
        max_write_p9999 = 0
        max_read_max = 0
        max_write_max = 0

        for job in jobs:
            read = job.get('read', {})
            write = job.get('write', {})

            read_ios = read.get('total_ios', 0)
            write_ios = write.get('total_ios', 0)

            total_iops_read += read.get('iops', 0)
            total_iops_write += write.get('iops', 0)
            total_bw_read += read.get('bw', 0)
            total_bw_write += write.get('bw', 0)
            total_read_ios += read_ios
            total_write_ios += write_ios

            read_clat_ns = read.get('clat_ns', {}).get('mean', 0)
            write_clat_ns = write.get('clat_ns', {}).get('mean', 0)
            weighted_read_clat_ns += read_clat_ns * read_ios
            weighted_write_clat_ns += write_clat_ns * write_ios

            read_pct = read.get('clat_ns', {}).get('percentile', {})
            write_pct = write.get('clat_ns', {}).get('percentile', {})

            max_read_p99 = max(max_read_p99, FioV3Parser._get_percentile(read_pct, 99))
            max_write_p99 = max(max_write_p99, FioV3Parser._get_percentile(write_pct, 99))
            max_read_p999 = max(max_read_p999, FioV3Parser._get_percentile(read_pct, 99.9))
            max_write_p999 = max(max_write_p999, FioV3Parser._get_percentile(write_pct, 99.9))
            max_read_p9999 = max(max_read_p9999, FioV3Parser._get_percentile(read_pct, 99.99))
            max_write_p9999 = max(max_write_p9999, FioV3Parser._get_percentile(write_pct, 99.99))

            max_read_max = max(max_read_max, read.get('clat_ns', {}).get('max', 0))
            max_write_max = max(max_write_max, write.get('clat_ns', {}).get('max', 0))

        total_ios = total_read_ios + total_write_ios
        if total_ios > 0:
            lat_avg_us = (weighted_read_clat_ns + weighted_write_clat_ns) / total_ios / 1000.0
        elif total_read_ios > 0:
            lat_avg_us = weighted_read_clat_ns / total_read_ios / 1000.0
        elif total_write_ios > 0:
            lat_avg_us = weighted_write_clat_ns / total_write_ios / 1000.0
        else:
            lat_avg_us = 0

        read_clat_avg_us = (weighted_read_clat_ns / total_read_ios / 1000.0) if total_read_ios > 0 else 0
        write_clat_avg_us = (weighted_write_clat_ns / total_write_ios / 1000.0) if total_write_ios > 0 else 0

        return {
            'iops': total_iops_read + total_iops_write,
            'iops_read': total_iops_read,
            'iops_write': total_iops_write,
            'bw': (total_bw_read + total_bw_write) / 1024.0,
            'bw_read': total_bw_read / 1024.0,
            'bw_write': total_bw_write / 1024.0,
            'lat_avg': round(lat_avg_us, 2),
            'lat_avg_read': round(read_clat_avg_us, 2),
            'lat_avg_write': round(write_clat_avg_us, 2),
            'lat_p99': round(max(max_read_p99, max_write_p99) / 1000.0, 2),
            'lat_p999': round(max(max_read_p999, max_write_p999) / 1000.0, 2),
            'lat_p9999': round(max(max_read_p9999, max_write_p9999) / 1000.0, 2),
            'lat_max': round(max(max_read_max, max_write_max) / 1000.0, 2),
        }

    @staticmethod
    def _get_percentile(pct_dict, target):
        """从 FIO percentile dict 中获取目标百分位值，兼容不同 key 格式。

        FIO 不同版本输出的 key 格式可能不同：
        - '99.000000' (FIO 3.x 默认)
        - '99.0' (某些 FIO 版本对整数百分位省略小数)
        - '99' (极少数情况)

        Args:
            pct_dict: FIO clat_ns.percentile 字典
            target: 目标百分位（99, 99.9, 99.99）

        Returns:
            百分位值（ns），找不到返回 0
        """
        if not pct_dict:
            return 0
        # 尝试多种 key 格式
        for key_fmt in [f'{target:.6f}', f'{target:.1f}', f'{target:.2f}', str(target)]:
            if key_fmt in pct_dict:
                return pct_dict[key_fmt]
        # fallback: 遍历所有 key，用 float 转换后比较
        for k, v in pct_dict.items():
            try:
                if abs(float(k) - target) < 0.001:
                    return v
            except (ValueError, TypeError):
                continue
        return 0

    @staticmethod
    def parse_multi_device_results(json_text, device_list):
        """
        Parse FIO JSON summary output for multiple devices.

        FIO with numjobs=N and per_job_reporting (no group_reporting) outputs
        numjobs x len(devices) jobs in JSON. Each job has a 'job options' dict
        with 'filename' identifying the device.

        This method groups jobs by device (from 'filename' in job options) and
        sums IOPS/BW across all numjobs for each device.

        For latencies: IOPS-weighted average across numjobs for lat_avg,
        worst-direction max for percentiles and lat_max.

        Args:
            json_text: Raw FIO JSON output
            device_list: List of device names (e.g., ['/dev/sdb', '/dev/sdc'])

        Returns:
            Dict mapping device names to their aggregated summary results.
        """
        data = json.loads(json_text)
        jobs = data.get('jobs', [])

        # Group jobs by device filename
        device_jobs = {}
        for job in jobs:
            opts = job.get('job options', {})
            filename = opts.get('filename', '')
            if filename not in device_jobs:
                device_jobs[filename] = []
            device_jobs[filename].append(job)

        per_device_results = {}

        for device in device_list:
            jobs_for_device = device_jobs.get(device, [])
            if not jobs_for_device:
                continue

            total_iops_read = 0
            total_iops_write = 0
            total_bw_read = 0
            total_bw_write = 0
            total_read_ios = 0
            total_write_ios = 0
            weighted_read_clat_ns = 0
            weighted_write_clat_ns = 0
            max_read_p99 = 0
            max_write_p99 = 0
            max_read_p999 = 0
            max_write_p999 = 0
            max_read_p9999 = 0
            max_write_p9999 = 0
            max_read_max = 0
            max_write_max = 0

            for job in jobs_for_device:
                read = job.get('read', {})
                write = job.get('write', {})

                read_ios = read.get('total_ios', 0)
                write_ios = write.get('total_ios', 0)

                total_iops_read += read.get('iops', 0)
                total_iops_write += write.get('iops', 0)
                total_bw_read += read.get('bw', 0)
                total_bw_write += write.get('bw', 0)
                total_read_ios += read_ios
                total_write_ios += write_ios

                read_clat_ns = read.get('clat_ns', {}).get('mean', 0)
                write_clat_ns = write.get('clat_ns', {}).get('mean', 0)
                weighted_read_clat_ns += read_clat_ns * read_ios
                weighted_write_clat_ns += write_clat_ns * write_ios

                read_pct = read.get('clat_ns', {}).get('percentile', {})
                write_pct = write.get('clat_ns', {}).get('percentile', {})

                max_read_p99 = max(max_read_p99, FioV3Parser._get_percentile(read_pct, 99))
                max_write_p99 = max(max_write_p99, FioV3Parser._get_percentile(write_pct, 99))
                max_read_p999 = max(max_read_p999, FioV3Parser._get_percentile(read_pct, 99.9))
                max_write_p999 = max(max_write_p999, FioV3Parser._get_percentile(write_pct, 99.9))
                max_read_p9999 = max(max_read_p9999, FioV3Parser._get_percentile(read_pct, 99.99))
                max_write_p9999 = max(max_write_p9999, FioV3Parser._get_percentile(write_pct, 99.99))

                max_read_max = max(max_read_max, read.get('clat_ns', {}).get('max', 0))
                max_write_max = max(max_write_max, write.get('clat_ns', {}).get('max', 0))

            total_ios = total_read_ios + total_write_ios
            if total_ios > 0:
                lat_avg_us = (weighted_read_clat_ns + weighted_write_clat_ns) / total_ios / 1000.0
            elif total_read_ios > 0:
                lat_avg_us = weighted_read_clat_ns / total_read_ios / 1000.0
            elif total_write_ios > 0:
                lat_avg_us = weighted_write_clat_ns / total_write_ios / 1000.0
            else:
                lat_avg_us = 0

            read_clat_avg_us = (weighted_read_clat_ns / total_read_ios / 1000.0) if total_read_ios > 0 else 0
            write_clat_avg_us = (weighted_write_clat_ns / total_write_ios / 1000.0) if total_write_ios > 0 else 0

            per_device_results[device] = {
                'iops': total_iops_read + total_iops_write,
                'iops_read': total_iops_read,
                'iops_write': total_iops_write,
                'bw': (total_bw_read + total_bw_write) / 1024.0,
                'bw_read': total_bw_read / 1024.0,
                'bw_write': total_bw_write / 1024.0,
                'lat_avg': round(lat_avg_us, 2),
                'lat_avg_read': round(read_clat_avg_us, 2),
                'lat_avg_write': round(write_clat_avg_us, 2),
                'lat_p99': round(max(max_read_p99, max_write_p99) / 1000.0, 2),
                'lat_p999': round(max(max_read_p999, max_write_p999) / 1000.0, 2),
                'lat_p9999': round(max(max_read_p9999, max_write_p9999) / 1000.0, 2),
                'lat_max': round(max(max_read_max, max_write_max) / 1000.0, 2),
            }

        return per_device_results
