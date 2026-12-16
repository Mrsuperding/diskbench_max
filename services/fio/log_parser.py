# -*- coding: utf-8 -*-
"""
FIO clat.log parser service.

Parses FIO --write_lat_log generated clat.log files to extract per-second
read/write completion latency samples.
"""


class FioLogParser:
    """Parse FIO --write_lat_log generated clat.log"""

    @staticmethod
    def parse_clat_log(text, effective_runtime=None):
        """
        Parse clat.log, return per-second read/write latencies.

        Rules:
        - Format: timestamp_ms, value_usec, direction, block_size
        - direction: 0=read, 1=write
        - Tail boundary points where ts_ms % 1000 != 0 must be discarded
          (e.g., 10001ms is NOT assigned to second 10)
        - Points with second > effective_runtime are discarded
        - Points with second <= 0 are discarded

        Args:
            text: Raw clat.log content
            effective_runtime: Optional max runtime in seconds for filtering

        Returns:
            List of dicts: [{'second': 1, 'read_lat': 2896.0, 'write_lat': 3749.0}, ...]
        """
        samples = {}
        for line in text.strip().split('\n'):
            parts = [p.strip() for p in line.split(',')]
            if len(parts) < 3:
                continue
            try:
                ts_ms = int(parts[0])
                value = float(parts[1])
                direction = int(parts[2])
            except (ValueError, IndexError):
                continue

            # Discard non-exact-second tail boundary points
            if ts_ms % 1000 != 0:
                continue

            second = ts_ms // 1000

            if second <= 0:
                continue
            if effective_runtime and second > effective_runtime:
                continue

            if second not in samples:
                samples[second] = {'second': second, 'read_lat': None, 'write_lat': None}

            if direction == 0:
                samples[second]['read_lat'] = value
            elif direction == 1:
                samples[second]['write_lat'] = value

        return sorted(samples.values(), key=lambda x: x['second'])

    @staticmethod
    def merge_with_iops(clat_samples, interval_samples, rwmixread=70):
        """
        Merge clat read/write latencies using interval delta IOPS as weights.

        Priority:
        1. Use precise read_iops/write_iops from interval_samples for weighted average
        2. If directional IOPS unavailable, fallback to rwmixread estimation with quality=warn

        Args:
            clat_samples: Output from parse_clat_log()
            interval_samples: Output from LatencyParser.parse_interval_file()['samples']
            rwmixread: Read/write mix ratio (0-100), default 70

        Returns:
            {
                'samples': [{'second': 1, 'lat_avg': 3200.0, 'read_lat': 2896.0, 'write_lat': 3749.0}, ...],
                'used_precise_weight': True/False
            }
        """
        # Index interval data by second
        iops_by_second = {}
        for s in interval_samples:
            sec = s.get('second', 0)
            iops_by_second[sec] = s

        result = []
        used_precise = True

        for cs in clat_samples:
            sec = cs['second']
            read_lat = cs.get('read_lat')
            write_lat = cs.get('write_lat')

            entry = {
                'second': sec,
                'read_lat': read_lat,
                'write_lat': write_lat,
                'lat_avg': None
            }

            if read_lat is not None and write_lat is not None:
                # randrw: need weighted average
                iops_info = iops_by_second.get(sec, {})
                read_iops = iops_info.get('iops_read', 0)
                write_iops = iops_info.get('iops_write', 0)

                if read_iops > 0 and write_iops > 0:
                    # Precise weighted average using actual IOPS
                    total = read_iops + write_iops
                    entry['lat_avg'] = round(
                        (read_lat * read_iops + write_lat * write_iops) / total, 2)
                else:
                    # Fallback to rwmixread, mark as imprecise
                    used_precise = False
                    read_ratio = rwmixread / 100.0
                    entry['lat_avg'] = round(
                        read_lat * read_ratio + write_lat * (1 - read_ratio), 2)
            elif read_lat is not None:
                entry['lat_avg'] = round(read_lat, 2)
            elif write_lat is not None:
                entry['lat_avg'] = round(write_lat, 2)

            result.append(entry)

        return {'samples': result, 'used_precise_weight': used_precise}
