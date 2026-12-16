# -*- coding: utf-8 -*-
"""
独立验证 FIO 3.x log 采集链路
使用远端目录（如果存在）或手动生成测试数据
"""
import sys
import os
sys.path.insert(0, '.')

from services.ssh.service import SSHService
from services.fio.v3_parser import FioV3Parser


def test_remote_directory_exists():
    """检查已知的远端任务目录是否存在"""
    # Try multiple possible directories
    candidates = [
        '/tmp/fio_platform/task_100123/subtask_100694',
        '/tmp/fio_platform/task_100124/subtask_*',
        '/tmp/fio_v3_test',
    ]

    # Test node credentials from CLAUDE.md
    TEST_NODE_HOST = '26.165.81.150'
    TEST_NODE_USER = 'wch'
    TEST_NODE_PASSWORD = 'Block@123'

    print('[SSH Connection]')
    print(f'Connecting to {TEST_NODE_HOST} as {TEST_NODE_USER}...')
    ssh = SSHService(
        host=TEST_NODE_HOST,
        username=TEST_NODE_USER,
        password=TEST_NODE_PASSWORD,
    )

    try:
        for dir_path in candidates:
            rc, out = ssh.exec_command(f'test -d {dir_path} && echo EXISTS || echo MISSING')
            if 'EXISTS' in out:
                print(f'[OK] Found directory: {dir_path}')
                return ssh, dir_path
            else:
                print(f'[MISSING] Directory: {dir_path}')

        print('\n[WARN] No existing test directory found')
        return ssh, None

    except Exception as e:
        print(f'[ERROR] Error checking directories: {e}')
        ssh.close()
        return None, None


def generate_test_data(ssh, test_dir='/tmp/fio_v3_test'):
    """生成 FIO v3 log files for testing"""
    print(f'\n[Generate Test Data] Creating FIO v3 test data in {test_dir}...')

    # Create test directory
    ssh.exec_command(f'mkdir -p {test_dir}')

    # Generate synthetic log data matching real FIO v3 format
    # iops.log: timestamp_ms, value, direction, block_size
    iops_content = """1000, 7000, 0, 64
1000, 3000, 1, 64
2000, 7100, 0, 64
2000, 2900, 1, 64
3000, 6900, 0, 64
3000, 3100, 1, 64
4000, 7200, 0, 64
4000, 2800, 1, 64
5000, 7050, 0, 64
5000, 2950, 1, 64"""

    # clat.log: timestamp_ms, value_usec, direction, block_size
    clat_content = """1000, 2896, 0, 64
1000, 3749, 1, 64
2000, 2753, 0, 64
2000, 3557, 1, 64
3000, 2731, 0, 64
3000, 4152, 1, 64
4000, 2800, 0, 64
4000, 3600, 1, 64
5000, 2750, 0, 64
5000, 3500, 1, 64"""

    # bw.log: timestamp_ms, value_KiB_per_sec, direction, block_size
    bw_content = """1000, 448000, 0, 64
1000, 192000, 1, 64
2000, 454400, 0, 64
2000, 185600, 1, 64
3000, 441600, 0, 64
3000, 198400, 1, 64
4000, 460800, 0, 64
4000, 179200, 1, 64
5000, 451200, 0, 64
5000, 188800, 1, 64"""

    # JSON summary
    json_content = '''{
  "jobs": [{
    "read": {
      "iops": 7000.5,
      "bw": 448032,
      "total_ios": 420030,
      "clat_ns": {"mean": 2896000, "max": 15000000, "percentile": {"99.000000": 8500000}}
    },
    "write": {
      "iops": 3000.2,
      "bw": 192013,
      "total_ios": 180012,
      "clat_ns": {"mean": 3749000, "max": 18000000, "percentile": {"99.000000": 12000000}}
    }
  }]
}'''

    # Write files using SFTP
    from io import StringIO
    sftp = ssh.client.open_sftp()

    files = {
        f'{test_dir}/fio_log_iops.1.log': iops_content,
        f'{test_dir}/fio_log_clat.1.log': clat_content,
        f'{test_dir}/fio_log_bw.1.log': bw_content,
        f'{test_dir}/fio_json.txt': json_content,
    }

    for remote_path, content in files.items():
        with sftp.open(remote_path, 'w') as f:
            f.write(content)
        print(f'  Created: {remote_path}')

    sftp.close()
    print('[OK] Test data generated successfully')
    return test_dir


def collect_and_validate(ssh, subtask_dir):
    """Execute the full v3 collection pipeline"""
    print(f'\n[FIO v3 Collection Pipeline]')
    print(f'Target directory: {subtask_dir}')

    # Step 1: List directory contents (using ls command since no listdir method)
    print('\n[Step 1: Discover Files]')
    rc, ls_output = ssh.exec_command(f'ls -1 {subtask_dir}/*.log {subtask_dir}/*.txt 2>/dev/null')

    if rc != 0 or not ls_output.strip():
        print(f'[FAIL] Failed to list directory or no files found')
        print(f'  Output: {ls_output}')
        return

    file_list = [line.strip() for line in ls_output.strip().split('\n') if line.strip()]
    print(f'Found {len(file_list)} files:')
    for f in file_list:
        print(f'  - {os.path.basename(f)}')

    # Step 2: Use discover_log_files to match patterns
    basenames = [os.path.basename(f) for f in file_list]
    logs = FioV3Parser.discover_log_files(basenames)

    print('\n[Step 2: Pattern Matching]')
    for log_type in ['iops', 'clat', 'bw']:
        if logs.get(log_type):
            print(f'  [OK] {log_type}: {logs[log_type]}')
        elif logs.get(f'{log_type}_error'):
            print(f'  [FAIL] {log_type}: ERROR - {logs[f"{log_type}_error"]}')
        else:
            print(f'  [WARN] {log_type}: NOT FOUND')

    # Check for JSON file
    json_file = f'{subtask_dir}/fio_json.txt'
    rc, _ = ssh.exec_command(f'test -f {json_file} && echo YES')
    has_json = 'YES' in _
    print(f'  {"[OK]" if has_json else "[WARN]"} json: {"fio_json.txt" if has_json else "NOT FOUND"}')

    # Step 3: Read files
    print('\n[Step 3: Read Files]')
    iops_text = clat_text = bw_text = json_text = None

    if logs.get('iops'):
        try:
            iops_text = ssh.read_file(f'{subtask_dir}/{logs["iops"]}')
            print(f'  [OK] iops: {len(iops_text)} bytes')
        except FileNotFoundError as e:
            print(f'  [FAIL] iops: {e}')

    if logs.get('clat'):
        try:
            clat_text = ssh.read_file(f'{subtask_dir}/{logs["clat"]}')
            print(f'  [OK] clat: {len(clat_text)} bytes')
        except FileNotFoundError as e:
            print(f'  [FAIL] clat: {e}')

    if logs.get('bw'):
        try:
            bw_text = ssh.read_file(f'{subtask_dir}/{logs["bw"]}')
            print(f'  [OK] bw: {len(bw_text)} bytes')
        except FileNotFoundError as e:
            print(f'  [FAIL] bw: {e}')

    if has_json:
        try:
            json_text = ssh.read_file(json_file)
            print(f'  [OK] json: {len(json_text)} bytes')
        except FileNotFoundError as e:
            print(f'  [FAIL] json: {e}')

    # Step 4: Parse logs
    print('\n[Step 4: Parse Logs]')
    effective_runtime = 5  # Match our test data (5 seconds)

    samples = []
    summary = {}

    if iops_text and clat_text and bw_text:
        print('  Parsing iops.log...')
        iops_samples = FioV3Parser.parse_iops_log(iops_text, effective_runtime)
        print(f'    → {len(iops_samples)} samples')

        print('  Parsing clat.log...')
        clat_samples = FioV3Parser.parse_clat_log(clat_text, effective_runtime)
        print(f'    → {len(clat_samples)} samples')

        print('  Parsing bw.log...')
        bw_samples = FioV3Parser.parse_bw_log(bw_text, effective_runtime)
        print(f'    → {len(bw_samples)} samples')

        print('  Merging logs (intersection)...')
        samples = FioV3Parser.merge_logs(iops_samples, clat_samples, bw_samples)
        print(f'    → {len(samples)} merged samples')

        # Calculate summary
        if samples:
            total_read_iops = sum(s['iops_read'] for s in samples)
            total_write_iops = sum(s['iops_write'] for s in samples)
            avg_read_iops = total_read_iops / len(samples)
            avg_write_iops = total_write_iops / len(samples)

            read_lats = [s['read_lat'] for s in samples if s.get('read_lat') is not None]
            write_lats = [s['write_lat'] for s in samples if s.get('write_lat') is not None]
            lat_avgs = [s['lat_avg'] for s in samples if s.get('lat_avg') is not None]

            summary = {
                'iops': round(avg_read_iops + avg_write_iops, 2),
                'iops_read': round(avg_read_iops, 2),
                'iops_write': round(avg_write_iops, 2),
                'lat_avg_read': round(sum(read_lats) / len(read_lats), 2) if read_lats else 0,
                'lat_avg_write': round(sum(write_lats) / len(write_lats), 2) if write_lats else 0,
                'lat_avg': round(sum(lat_avgs) / len(lat_avgs), 2) if lat_avgs else 0,
            }
    else:
        print('  [FAIL] Not all log files available for parsing')
        return

    # Step 5: Parse JSON summary
    if json_text:
        print('  Parsing JSON summary...')
        json_summary = FioV3Parser.parse_json_summary(json_text)
        print(f'    → IOPS: {json_summary["iops"]}, lat_avg: {json_summary["lat_avg"]}μs')
        summary.update({
            'json_iops': json_summary['iops'],
            'json_lat_avg': json_summary['lat_avg'],
            'json_lat_p99': json_summary['lat_p99'],
            'json_lat_max': json_summary['lat_max'],
        })

    # Step 6: Display results
    print('\n[Parsed Samples - First 5 Points]')
    print(f'{"sec":<5} {"iops":<20} {"bw":<20} {"latency":<25}')
    print(f'{"":5} {"read/write/total":<20} {"read/write/total":<20} {"avg/read/write":<25}')
    print('-' * 70)

    for sample in samples[:5]:
        sec = sample['second']
        iops_r = sample['iops_read']
        iops_w = sample['iops_write']
        iops_total = iops_r + iops_w

        bw_r = sample['bw_read']
        bw_w = sample['bw_write']
        bw_total = bw_r + bw_w

        lat_avg = sample['lat_avg'] or 0
        lat_r = sample['read_lat'] or 0
        lat_w = sample['write_lat'] or 0

        print(f'{sec:<5} {iops_r:.0f}/{iops_w:.0f}/{iops_total:.0f}{"":<8} {bw_r:.1f}/{bw_w:.1f}/{bw_total:.1f}{"":<8} {lat_avg:.0f}/{lat_r:.0f}/{lat_w:.0f}')

    print('\n[Summary]')
    for key, value in summary.items():
        print(f'  {key}: {value}')

    print('\n[Quality Checks]')
    # Check intersection coverage
    if samples:
        expected_seconds = set(range(1, effective_runtime + 1))
        actual_seconds = set(s['second'] for s in samples)
        coverage = len(actual_seconds & expected_seconds) / len(expected_seconds) * 100
        print(f'  Second intersection coverage: {coverage:.1f}%')

        # Check read/write separation
        has_both = any(s['iops_read'] > 0 and s['iops_write'] > 0 for s in samples)
        print(f'  Read/write separation: {"[OK] PASS" if has_both else "[FAIL] FAIL"}')

        # Check latency calculation
        has_lat_avg = any(s['lat_avg'] is not None for s in samples)
        print(f'  Latency calculation: {"[OK] PASS" if has_lat_avg else "[FAIL] FAIL"}')

    print('\n[OK] Collection pipeline completed successfully!')


def main():
    print('=' * 70)
    print('FIO v3 Collector Validation')
    print('=' * 70)

    # Try to connect to remote node
    ssh, test_dir = test_remote_directory_exists()

    if not ssh:
        print('\n[FAIL] Failed to establish SSH connection')
        return

    # If no existing directory, generate test data
    if not test_dir:
        print('\n[WARN] No existing test directory found, generating synthetic data...')
        test_dir = generate_test_data(ssh)

    if not test_dir:
        print('\n[FAIL] No test directory available')
        ssh.close()
        return

    # Run collection and validation
    try:
        collect_and_validate(ssh, test_dir)
    except Exception as e:
        print(f'\n[FAIL] Error during collection: {e}')
        import traceback
        traceback.print_exc()
    finally:
        ssh.close()
        print('\n[Done] SSH connection closed')


if __name__ == '__main__':
    main()
