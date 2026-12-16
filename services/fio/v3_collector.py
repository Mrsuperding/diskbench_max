# -*- coding: utf-8 -*-
"""
FIO 3.x v3 collector service.

Encapsulates SSH file reading + v3 parser into a single collect() method.
Only entry point for task_engine to consume FIO v3 output.
"""
import json as _json
import os
from services.fio.v3_parser import FioV3Parser
from services.fio.config import FIO_HIST_COARSENESS, FIDELITY_P99_THRESHOLD


class FioV3Collector:
    """FIO 3.x数据采集器 — 封装 SSH 读取 + v3 parser"""

    def _fidelity_check(self, iops_samples, clat_samples, bw_samples, merged_samples, hist_text=None, json_summary=None, coarseness=None):
        """
        采集时自校验：raw log 解析值 vs 即将入库的 merged 值
        在 collector 内部完成，不依赖事后脚本。

        检查逻辑：
        - 从 raw iops/clat/bw 解析结果中取前5点和后5点
        - 和 merged_samples 的对应点逐字段对比
        - 偏差 >0.1% 或 >1us 则标记 fidelity_fail
        - Histogram P99: 合并全秒 histogram 为 total，再和 JSON summary P99 比（不是 per-second vs JSON）

        Args:
            hist_text: Raw histogram log text (not parsed samples)

        Returns:
            {
                'status': 'pass' | 'fail',
                'checked_points': int,
                'max_iops_deviation': float,
                'max_lat_deviation': float,
                'max_bw_deviation': float,
                'max_hist_p99_deviation': float,  # Added for total histogram vs JSON
                'details': [...]  # 偏差超标的具体点
            }
        """
        if not merged_samples or len(merged_samples) < 5:
            return {
                'status': 'pass',
                'checked_points': 0,
                'max_iops_deviation': 0,
                'max_lat_deviation': 0,
                'max_bw_deviation': 0,
                'max_hist_p99_deviation': 0,
                'details': ['样本不足，跳过'],
            }

        # 构建 raw 数据的 second → value 映射
        iops_map = {s['second']: s for s in iops_samples}
        clat_map = {s['second']: s for s in clat_samples}
        bw_map = {s['second']: s for s in bw_samples}

        # 取前5点 + 后5点
        check_indices = list(range(min(5, len(merged_samples)))) + \
                        list(range(max(0, len(merged_samples)-5), len(merged_samples)))
        check_indices = sorted(set(check_indices))

        details = []
        max_iops_dev = 0
        max_lat_dev = 0
        max_bw_dev = 0

        for idx in check_indices:
            m = merged_samples[idx]
            sec = m['second']

            # IOPS 对比
            raw_iops = iops_map.get(sec)
            if raw_iops:
                for direction, field in [('read_iops', 'iops_read'), ('write_iops', 'iops_write')]:
                    raw_val = raw_iops.get(direction, 0)
                    merged_val = m.get(field, 0)
                    if raw_val > 0:
                        dev = abs(raw_val - merged_val) / raw_val * 100
                        max_iops_dev = max(max_iops_dev, dev)
                        if dev > 0.1:
                            details.append(f'sec={sec} {field}: raw={raw_val} merged={merged_val} dev={dev:.2f}%')

            # lat 对比
            raw_clat = clat_map.get(sec)
            if raw_clat:
                for direction, field in [('read_lat', 'read_lat'), ('write_lat', 'write_lat')]:
                    raw_val = raw_clat.get(direction)
                    merged_val = m.get(field)
                    if raw_val is not None and merged_val is not None and raw_val > 0:
                        dev_abs = abs(raw_val - merged_val)
                        dev_pct = dev_abs / raw_val * 100
                        max_lat_dev = max(max_lat_dev, dev_pct)
                        if dev_pct > 0.1 and dev_abs > 1:  # >0.1% 且 >1us
                            details.append(f'sec={sec} {field}: raw={raw_val:.2f} merged={merged_val:.2f} dev={dev_pct:.2f}%')

            # BW 对比
            raw_bw = bw_map.get(sec)
            if raw_bw:
                for direction, field in [('read_bw', 'bw_read'), ('write_bw', 'bw_write')]:
                    raw_val = raw_bw.get(direction, 0)
                    merged_val = m.get(field, 0)
                    if raw_val > 0:
                        dev = abs(raw_val - merged_val) / raw_val * 100
                        max_bw_dev = max(max_bw_dev, dev)
                        if dev > 0.1:
                            details.append(f'sec={sec} {field}: raw={raw_val:.2f} merged={merged_val:.2f} dev={dev:.2f}%')

        # Histogram P99 fidelity check: accumulate ALL seconds into total histogram, then compare with JSON summary P99
        max_hist_p99_dev = 0
        if hist_text and json_summary:
            from services.fio.v3_parser import FioV3Parser, fio_bucket_ranges, calc_percentiles
            if coarseness is None:
                coarseness = FIO_HIST_COARSENESS
            bucket_ranges = fio_bucket_ranges(coarseness=coarseness)
            total_read_counts = [0] * len(bucket_ranges)
            total_write_counts = [0] * len(bucket_ranges)

            # Re-parse histogram log to get raw counts per second
            try:
                hist_samples_for_merge = FioV3Parser.parse_hist_log(hist_text, coarseness=coarseness, effective_runtime=None)
                # Access internal _data structure to get raw counts
                # parse_hist_log returns samples with p99/write_p99 etc., but we need the raw counts
                # Need to re-derive counts from the original text
                for line in hist_text.strip().split('\n'):
                    parts = [p.strip() for p in line.split(',')]
                    if len(parts) < 4:
                        continue
                    try:
                        ts_ms = int(parts[0])
                        direction = int(parts[1])
                        counts = [int(p) for p in parts[3:]]
                    except (ValueError, IndexError):
                        continue

                    second = FioV3Parser.normalize_second(ts_ms, None)
                    if second is None:
                        continue

                    if direction == 0:
                        for i, c in enumerate(counts):
                            if i < len(total_read_counts):
                                total_read_counts[i] += c
                    elif direction == 1:
                        for i, c in enumerate(counts):
                            if i < len(total_write_counts):
                                total_write_counts[i] += c
            except Exception as e:
                details.append(f'histogram re-parse failed: {e}')

            # Compare per-direction histogram P99 vs JSON summary P99
            # JSON lat_p99 = max(read_p99, write_p99) (worst-direction from FIO)
            # Compute same from histogram: worst of read or write direction
            read_result = calc_percentiles(total_read_counts, bucket_ranges, [99])
            write_result = calc_percentiles(total_write_counts, bucket_ranges, [99])
            read_hist_p99 = read_result.get(99) or 0
            write_hist_p99 = write_result.get(99) or 0
            hist_worst_p99 = max(read_hist_p99, write_hist_p99)

            json_worst_p99 = json_summary.get('lat_p99', 0)  # already worst-direction from FIO

            if json_worst_p99 > 0 and hist_worst_p99 > 0:
                dev = abs(hist_worst_p99 - json_worst_p99) / json_worst_p99 * 100
                max_hist_p99_dev = dev
                if dev > FIDELITY_P99_THRESHOLD:
                    details.append(f'hist worst-dir P99={hist_worst_p99:.0f} vs json P99={json_worst_p99:.0f} dev={dev:.1f}%')

        result = {
            'status': 'fail' if details else 'pass',
            'checked_points': len(check_indices),
            'max_iops_deviation': round(max_iops_dev, 3),
            'max_lat_deviation': round(max_lat_dev, 3),
            'max_bw_deviation': round(max_bw_dev, 3),
            'max_hist_p99_deviation': round(max_hist_p99_dev, 3),
            'details': details
        }
        return result

    def collect(self, ssh, subtask_dir, effective_runtime, iodepth=64, rwmixread=70, preloaded_files=None):
        """
        从远端读取 FIO 3.x log 文件并解析

        Args:
            ssh: SSHService 实例
            subtask_dir: 远端子任务目录
            effective_runtime: 有效运行时间（秒）
            iodepth: IO 队列深度（可选）
            rwmixread: 读写比例（可选）
            preloaded_files: 预读取的文件内容字典 {filename: content_or_None}（可选）

        Returns:
            {
                'samples': [...],           # 每秒采样数据（含 read/write 分离字段）
                'summary': {...},           # JSON summary（IOPS/BW/lat/P99等）
                'log_files': {...},         # 发现的 log 文件名
                'parser_version': 'fio_v3_log',
                'fio_version': str,         # FIO 版本号（如 "3.41"）
                'quality': {                # 初步质量信息
                    'intersection_coverage': float,  # 秒数交集覆盖率 %
                    'has_all_logs': bool,            # 三个 log 是否齐全
                },
            }
        """
        # 0. FIO 版本（从 preloaded_files 或调用方传入，不在采集阶段执行 SSH）
        import re
        if preloaded_files is not None and '_fio_version' in preloaded_files:
            fio_version_str = preloaded_files['_fio_version']
        else:
            fio_version_str = 'unknown'

        # 1. 列目录获取文件列表（优先使用 preloaded_files 缓存）
        if preloaded_files is not None and '_ls_output' in preloaded_files:
            ls_output = preloaded_files['_ls_output']
        else:
            rc, ls_output = ssh.run_command(f'ls -1 {subtask_dir}')
            if rc != 0 or not ls_output.strip():
                raise Exception(f'Failed to list directory: {subtask_dir}')

        file_list = [line.strip() for line in ls_output.strip().split('\n') if line.strip()]

        # 2. 匹配 log 文件（包含 hist）
        logs = FioV3Parser.discover_log_files(file_list)

        # Detect histogram files (may be multiple for multi-job FIO)
        hist_files = sorted([f for f in file_list if '_hist' in f and f.endswith('.log')])

        # 3. 读取三个 log + JSON + histogram

        # Helper: read single file or merge multiple log files (supports preloaded_files)
        def _read_log_files(ssh, subtask_dir, log_files):
            """Read a single log file or merge multiple log files (multi-job FIO)."""
            if log_files is None:
                return None
            if isinstance(log_files, str):
                # 优先使用 preloaded_files
                if preloaded_files is not None and log_files in preloaded_files:
                    content = preloaded_files[log_files]
                    return content
                # 单文件
                try:
                    return ssh.read_file(f'{subtask_dir}/{log_files}')
                except FileNotFoundError:
                    return None
            # 多文件：读取并拼接
            texts = []
            for f in log_files:
                # 优先使用 preloaded_files
                if preloaded_files is not None and f in preloaded_files:
                    content = preloaded_files[f]
                    if content and content.strip():
                        texts.append(content.strip())
                    continue
                try:
                    text = ssh.read_file(f'{subtask_dir}/{f}')
                    if text and text.strip():
                        texts.append(text.strip())
                except FileNotFoundError:
                    pass
            return '\n'.join(texts) if texts else None

        iops_text = _read_log_files(ssh, subtask_dir, logs.get('iops'))
        clat_text = _read_log_files(ssh, subtask_dir, logs.get('clat'))
        bw_text = _read_log_files(ssh, subtask_dir, logs.get('bw'))
        json_text = None

        json_file = f'{subtask_dir}/fio_json.txt'

        if preloaded_files is not None and 'fio_json.txt' in preloaded_files:
            json_text = preloaded_files['fio_json.txt']
        else:
            try:
                json_text = ssh.read_file(json_file)
            except FileNotFoundError:
                pass

        # Read histogram log(s) if available
        hist_text = None
        if hist_files:
            hist_text = _read_log_files(ssh, subtask_dir, hist_files if len(hist_files) > 1 else hist_files[0])

        # Read manifest for coarseness (single source of truth)
        coarseness = FIO_HIST_COARSENESS  # default from config
        if preloaded_files is not None and 'manifest.json' in preloaded_files:
            manifest_text = preloaded_files['manifest.json']
            if manifest_text:
                try:
                    manifest = _json.loads(manifest_text)
                    coarseness = manifest.get('log_hist_coarseness', FIO_HIST_COARSENESS)
                except Exception:
                    pass
        else:
            try:
                manifest_text = ssh.read_file(f'{subtask_dir}/manifest.json')
                manifest = _json.loads(manifest_text)
                coarseness = manifest.get('log_hist_coarseness', FIO_HIST_COARSENESS)
            except (FileNotFoundError, Exception):
                pass  # Fall back to config default

        # 4. 使用 FioV3Parser 解析
        samples = []
        summary = {}
        parser_version = 'fio_v3_log'

        hist_samples = None
        hist_parse_error = None

        if iops_text and clat_text and bw_text:
            # Parse all three log files
            iops_samples = FioV3Parser.parse_iops_log(iops_text, effective_runtime)
            clat_samples = FioV3Parser.parse_clat_log(clat_text, effective_runtime)
            bw_samples = FioV3Parser.parse_bw_log(bw_text, effective_runtime)

            # Parse histogram log if available
            hist_samples = []
            if hist_text:
                try:
                    hist_samples = FioV3Parser.parse_hist_log(hist_text, coarseness=coarseness, effective_runtime=effective_runtime)
                except Exception as e:
                    hist_parse_error = str(e)
                    # Histogram parsing failure should not crash collection,
                    # but must be recorded for quality reporting

            # Merge using intersection (with histogram if available)
            samples = FioV3Parser.merge_logs(iops_samples, clat_samples, bw_samples, hist_samples if hist_samples else None)

            # Calculate summary from samples (for JSON-like output)
            if samples:
                total_read_iops = sum(s.get('iops_read') or 0 for s in samples)
                total_write_iops = sum(s.get('iops_write') or 0 for s in samples)
                num_samples = len(samples)

                avg_read_iops = total_read_iops / num_samples
                avg_write_iops = total_write_iops / num_samples

                # BW calculation (already in MiB/s from parser)
                # bw_read/bw_write can be None from LEFT JOIN (merge_logs), use or 0
                total_bw_read = sum(s.get('bw_read') or 0 for s in samples)
                total_bw_write = sum(s.get('bw_write') or 0 for s in samples)

                # Latency calculations — IOPS weighted average (not arithmetic mean)
                read_lats = [s['read_lat'] for s in samples if s.get('read_lat') is not None]
                write_lats = [s['write_lat'] for s in samples if s.get('write_lat') is not None]

                # lat_avg: IOPS weighted average across all seconds
                total_read_iops_all = sum(s.get('iops_read', 0) or 0 for s in samples)
                total_write_iops_all = sum(s.get('iops_write', 0) or 0 for s in samples)
                weighted_read_lat = sum((s.get('read_lat') or 0) * (s.get('iops_read', 0) or 0) for s in samples)
                weighted_write_lat = sum((s.get('write_lat') or 0) * (s.get('iops_write', 0) or 0) for s in samples)
                total_iops_all = total_read_iops_all + total_write_iops_all
                if total_iops_all > 0:
                    lat_avg_val = round((weighted_read_lat + weighted_write_lat) / total_iops_all, 2)
                else:
                    lat_avg_val = round(sum(s.get('lat_avg') or 0 for s in samples) / len(samples), 2) if samples else 0

                # lat_avg_read: IOPS weighted average of read latency
                if total_read_iops_all > 0:
                    lat_avg_read_val = round(weighted_read_lat / total_read_iops_all, 2)
                else:
                    lat_avg_read_val = round(sum(read_lats) / len(read_lats), 2) if read_lats else 0

                # lat_avg_write: IOPS weighted average of write latency
                if total_write_iops_all > 0:
                    lat_avg_write_val = round(weighted_write_lat / total_write_iops_all, 2)
                else:
                    lat_avg_write_val = round(sum(write_lats) / len(write_lats), 2) if write_lats else 0

                summary = {
                    'iops': round(avg_read_iops + avg_write_iops, 2),
                    'iops_read': round(avg_read_iops, 2),
                    'iops_write': round(avg_write_iops, 2),
                    'bw': round((total_bw_read + total_bw_write) / num_samples, 2),
                    'bw_read': round(total_bw_read / num_samples, 2),
                    'bw_write': round(total_bw_write / num_samples, 2),
                    'lat_avg_read': lat_avg_read_val,
                    'lat_avg_write': lat_avg_write_val,
                    'lat_avg': lat_avg_val,
                }

                # P99/P999/P9999 and max from last sample (histogram-derived)
                last_sample = samples[-1] if samples else {}
                summary['lat_p99'] = last_sample.get('lat_p99', 0) or 0
                summary['lat_p999'] = last_sample.get('lat_p999', 0) or 0
                summary['lat_p9999'] = last_sample.get('lat_p9999', 0) or 0
                summary['lat_max'] = max(
                    max((s['lat_max'] for s in samples if s.get('lat_max') is not None), default=0),
                    max((s['read_lat'] for s in samples if s.get('read_lat') is not None), default=0),
                    max((s['write_lat'] for s in samples if s.get('write_lat') is not None), default=0)
                )

            # Parse FIO JSON for fidelity oracle and percentile fallback
            # FIO 官方依据: --output-format=json 输出 clat_ns.percentile，包含全局 P99/P999/P9999
            # 当 histogram log 不存在或 per-second P99 为 0 时，用 JSON 全局百分位作为 fallback
            fidelity_json_summary = {}
            if json_text:
                try:
                    fidelity_json_summary = FioV3Parser.parse_json_summary(json_text)
                    # Fallback: if histogram-derived percentiles are 0, use JSON global percentiles
                    if fidelity_json_summary:
                        if not summary.get('lat_p99'):
                            summary['lat_p99'] = fidelity_json_summary.get('lat_p99', 0)
                        if not summary.get('lat_p999'):
                            summary['lat_p999'] = fidelity_json_summary.get('lat_p999', 0)
                        if not summary.get('lat_p9999'):
                            summary['lat_p9999'] = fidelity_json_summary.get('lat_p9999', 0)
                        if not summary.get('lat_max'):
                            summary['lat_max'] = fidelity_json_summary.get('lat_max', 0)
                except Exception:
                    pass

            # fidelity 自校验（包含 total histogram P99 vs JSON P99）
            fidelity = self._fidelity_check(iops_samples, clat_samples, bw_samples, samples,
                hist_text if hist_text else None,
                fidelity_json_summary if fidelity_json_summary else summary,
                coarseness=coarseness)

        elif json_text:
            # Fallback to JSON only
            summary = FioV3Parser.parse_json_summary(json_text)
            parser_version = 'fio_v3_json_only'
            fidelity = {'status': 'pass', 'checked_points': 0, 'details': ['JSON-only mode, skipped']}
        else:
            raise Exception('No valid log files or JSON found')

        # 5. Quality checks (preliminary)
        has_all_logs = all(logs.get(t) is not None for t in ['iops', 'clat', 'bw'])

        # Calculate intersection coverage
        intersection_coverage = 0.0
        if samples and effective_runtime:
            expected_seconds = set(range(1, effective_runtime + 1))
            actual_seconds = set(s['second'] for s in samples)
            intersection_coverage = len(actual_seconds & expected_seconds) / len(expected_seconds) * 100

        result = {
            'samples': samples,
            'summary': summary,
            'log_files': logs,
            'parser_version': parser_version,
            'fio_version': fio_version_str,
            'fidelity': fidelity,
            'quality': {
                'intersection_coverage': intersection_coverage,
                'has_all_logs': has_all_logs,
                'histogram_available': len(hist_samples) > 0 if hist_samples is not None else False,
                'histogram_parse_error': hist_parse_error,
            },
        }

        return result
