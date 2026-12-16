#!/usr/bin/env python
"""Verify histogram parser bucket boundaries and percentile calculations against FIO JSON summary."""

import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.fio.v3_parser import FioV3Parser, fio_bucket_ranges, calc_percentiles

HIST_FILE = 'tests/fixtures/hist_verify_clat_hist.1.log'
JSON_FILE = 'tests/fixtures/hist_verify_summary.json'


def main():
    # 1. Read real data
    with open(HIST_FILE) as f:
        hist_text = f.read()
    with open(JSON_FILE) as f:
        json_data = json.load(f)

    # 2. JSON ground truth (nanoseconds -> microseconds)
    jobs = json_data.get('jobs', [{}])
    read_clat = jobs[0].get('read', {}).get('clat_ns', {}).get('percentile', {})
    write_clat = jobs[0].get('write', {}).get('clat_ns', {}).get('percentile', {})

    json_read_p99 = read_clat.get('99.000000', 0) / 1000.0
    json_write_p99 = write_clat.get('99.000000', 0) / 1000.0
    json_read_p999 = read_clat.get('99.900000', 0) / 1000.0
    json_write_p999 = write_clat.get('99.900000', 0) / 1000.0
    json_read_p9999 = read_clat.get('99.990000', 0) / 1000.0
    json_write_p9999 = write_clat.get('99.990000', 0) / 1000.0

    print('JSON ground truth:')
    print(f'  Read  P99={json_read_p99:.0f}us  P999={json_read_p999:.0f}us  P9999={json_read_p9999:.0f}us')
    print(f'  Write P99={json_write_p99:.0f}us  P999={json_write_p999:.0f}us  P9999={json_write_p9999:.0f}us')

    # 3. Parse histogram, merge all seconds into total histogram
    bucket_ranges = fio_bucket_ranges(coarseness=3)
    total_read_counts = [0] * len(bucket_ranges)
    total_write_counts = [0] * len(bucket_ranges)
    per_second = {}

    for line in hist_text.strip().split('\n'):
        parts = [p.strip() for p in line.split(',')]
        if len(parts) < 4:
            continue
        ts_ms = int(parts[0])
        direction = int(parts[1])
        counts = [int(p) for p in parts[3:]]

        second = (ts_ms - 1) // 1000 + 1

        # Accumulate to total
        for i, c in enumerate(counts):
            if i < len(bucket_ranges):
                if direction == 0:
                    total_read_counts[i] += c
                else:
                    total_write_counts[i] += c

    # 4. Calculate P99/P999/P9999 using total histogram
    read_result = calc_percentiles(total_read_counts, bucket_ranges, [99, 99.9, 99.99])
    write_result = calc_percentiles(total_write_counts, bucket_ranges, [99, 99.9, 99.99])

    print(f'\nHistogram total calculated:')
    print(f'  Read  P99={read_result.get(99, 0):.0f}us  P999={read_result.get(99.9, 0):.0f}us  P9999={read_result.get(99.99, 0):.0f}us')
    print(f'  Write P99={write_result.get(99, 0):.0f}us  P999={write_result.get(99.9, 0):.0f}us  P9999={write_result.get(99.99, 0):.0f}us')

    # 5. Compare
    print(f'\nDeviation:')
    pairs = [
        ('Read P99', read_result.get(99, 0), json_read_p99),
        ('Read P999', read_result.get(99.9, 0), json_read_p999),
        ('Read P9999', read_result.get(99.99, 0), json_read_p9999),
        ('Write P99', write_result.get(99, 0), json_write_p99),
        ('Write P999', write_result.get(99.9, 0), json_write_p999),
        ('Write P9999', write_result.get(99.99, 0), json_write_p9999),
    ]

    all_pass = True
    for label, hist_val, json_val in pairs:
        if json_val > 0:
            dev = abs(hist_val - json_val) / json_val * 100
            status = 'OK' if dev < 5 else 'FAIL'
            if dev >= 5:
                all_pass = False
            print(f'  {status} {label}: hist={hist_val:.0f}us json={json_val:.0f}us deviation={dev:.1f}%')
        else:
            print(f'  SKIP {label}: json=0')

    print(f'\n{"ALL PASSED" if all_pass else "FAILED: deviation >5% exists"}')

    # 6. Per-second P99 sanity check
    per_second_samples = FioV3Parser.parse_hist_log(hist_text, coarseness=3)
    if per_second_samples:
        p99_vals = [s.get('p99', 0) or 0 for s in per_second_samples]
        avg_p99 = sum(p99_vals) / len(p99_vals) if p99_vals else 0
        print(f'\nPer-second P99 stats: {len(per_second_samples)} seconds, avg P99={avg_p99:.0f}us')
        print(f'  First 5 seconds: {[f"{v:.0f}" for v in p99_vals[:5]]}')

    return all_pass


if __name__ == '__main__':
    ok = main()
    sys.exit(0 if ok else 1)
