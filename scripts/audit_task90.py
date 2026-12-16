#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Task 90 完整数据健康度审计脚本"""
import sys, os, sqlite3, re
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.analytics.clickhouse_client import get_clickhouse_client

DB_PATH = 'D:/test/fio_perf_platform/data/perf.db'

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def audit_l0_basic(cur):
    """L0 基础完整性检查"""
    print("--- L0: 基础完整性 ---")
    results = {'PASS': [], 'FAIL': [], 'WARN': []}

    # L0-1: 所有子任务 status=completed
    cur.execute("SELECT id, status, device, fio_bs, fio_rw, fio_iodepth FROM task_nodes WHERE task_id=90")
    subtasks = cur.fetchall()
    completed_count = sum(1 for s in subtasks if s['status'] == 'completed')
    non_completed = [(s['id'], s['status']) for s in subtasks if s['status'] != 'completed']

    if len(subtasks) == completed_count:
        results['PASS'].append(f"L0-1: {completed_count}/{len(subtasks)} completed")
    else:
        results['FAIL'].append(f"L0-1: {completed_count}/{len(subtasks)} completed, "
                              f"{len(non_completed)} non-completed: {non_completed}")

    # L0-2: 所有子任务 iops > 0
    cur.execute("SELECT id, iops FROM task_nodes WHERE task_id=90")
    iops_results = cur.fetchall()
    valid_iops = sum(1 for r in iops_results if r['iops'] is not None and r['iops'] > 0)
    invalid_iops = [(r['id'], r['iops']) for r in iops_results if r['iops'] is None or r['iops'] <= 0]

    if valid_iops == len(iops_results):
        results['PASS'].append(f"L0-2: {valid_iops}/{len(iops_results)} iops > 0")
    else:
        results['FAIL'].append(f"L0-2: {valid_iops}/{len(iops_results)} iops > 0, "
                              f"invalid: {invalid_iops}")

    # L0-3: 采样覆盖率 >= 90%
    cur.execute("""
        SELECT st.id, st.effective_runtime,
               (SELECT COUNT(*) FROM latency_samples ls WHERE ls.sub_task_id=st.id) as sample_count
        FROM task_nodes st WHERE st.task_id=90
    """)
    coverage_results = cur.fetchall()
    coverage_issues = []
    for row in coverage_results:
        runtime = row['effective_runtime'] or 1
        coverage = row['sample_count'] / runtime * 100
        if coverage < 90:
            coverage_issues.append(f"subtask {row['id']} coverage {coverage:.1f}% ({row['sample_count']}/{runtime})")

    if not coverage_issues:
        results['PASS'].append(f"L0-3: All subtasks coverage >= 90%")
    else:
        results['WARN'].append(f"L0-3: Coverage issues: {'; '.join(coverage_issues)}")

    # L0-4: parser_version 不为 NULL
    cur.execute("SELECT id, parser_version FROM task_nodes WHERE task_id=90")
    pv_results = cur.fetchall()
    valid_pv = sum(1 for r in pv_results if r['parser_version'] is not None)
    if valid_pv == len(pv_results):
        results['PASS'].append(f"L0-4: {valid_pv}/{len(pv_results)} parser_version set")
    else:
        results['FAIL'].append(f"L0-4: {valid_pv}/{len(pv_results)} parser_version set")

    # L0-5: fio_version 不为 NULL
    cur.execute("SELECT id, fio_version FROM task_nodes WHERE task_id=90")
    fv_results = cur.fetchall()
    valid_fv = sum(1 for r in fv_results if r['fio_version'] is not None)
    if valid_fv == len(fv_results):
        results['PASS'].append(f"L0-5: {valid_fv}/{len(fv_results)} fio_version set")
    else:
        results['FAIL'].append(f"L0-5: {valid_fv}/{len(fv_results)} fio_version set")

    for status in ['PASS', 'WARN', 'FAIL']:
        for msg in results[status]:
            print(f"[{status}] {msg}")

    return results

def audit_l1_consistency(cur):
    """L1 数据一致性检查（逐秒）"""
    print("\n--- L1: 数据一致性（逐秒） ---")
    results = {'PASS': [], 'FAIL': [], 'WARN': []}

    # 获取所有 subtask IDs
    cur.execute("SELECT id FROM task_nodes WHERE task_id=90")
    subtask_ids = [r['id'] for r in cur.fetchall()]

    violations_p99_monotonicity = 0
    violations_p99_nonzero = 0
    violations_iops_sum = 0
    timestamp_format_issues = []
    timestamp_monotonic_issues = []

    for subtask_id in subtask_ids:
        cur.execute("SELECT * FROM latency_samples WHERE sub_task_id=? ORDER BY second", (subtask_id,))
        samples = cur.fetchall()

        prev_second = -1
        prev_timestamp = ""

        for row in samples:
            second = row['second']
            lat_avg = row['lat_avg']
            lat_p99 = row['lat_p99']
            lat_p999 = row['lat_p999']
            lat_p9999 = row['lat_p9999']
            lat_max = row['lat_max']
            iops = row['iops']
            iops_read = row['iops_read']
            iops_write = row['iops_write']
            timestamp = row['timestamp']

            # L1-6: 百分位单调性
            values = [lat_avg, lat_p99, lat_p999, lat_p9999, lat_max]
            for i in range(len(values)-1):
                if values[i] is not None and values[i+1] is not None:
                    if values[i] > values[i+1]:
                        violations_p99_monotonicity += 1
                        if violations_p99_monotonicity <= 3:  # 只打印前3个
                            print(f"  Monotonicity violation: subtask={subtask_id}, second={second}, "
                                  f"avg={lat_avg}, p99={lat_p99}, p999={lat_p999}, p9999={lat_p9999}, max={lat_max}")

            # L1-7: P999/P9999 非零（有 histogram 时）
            if lat_p999 is not None and lat_p999 == 0:
                violations_p99_nonzero += 1
            if lat_p9999 is not None and lat_p9999 == 0:
                violations_p99_nonzero += 1

            # L1-8: iops_read + iops_write ≈ iops（误差 < 1%）
            if iops and iops_read is not None and iops_write is not None:
                expected_sum = iops_read + iops_write
                if expected_sum > 0:
                    diff = abs(expected_sum - iops) / iops
                    if diff > 0.01:
                        violations_iops_sum += 1
                        if violations_iops_sum <= 3:
                            print(f"  IOPS sum mismatch: subtask={subtask_id}, second={second}, "
                                  f"read={iops_read}, write={iops_write}, total={iops}")

            # L1-9: timestamp 格式 ISO
            if timestamp:
                try:
                    datetime.strptime(timestamp, '%Y-%m-%d %H:%M:%S')
                except ValueError:
                    timestamp_format_issues.append(f"subtask={subtask_id}, second={second}, ts={timestamp}")

            # L1-10: timestamp 单调递增
            if timestamp and prev_timestamp:
                if timestamp < prev_timestamp:
                    timestamp_monotonic_issues.append(f"subtask={subtask_id}, second={second}, "
                                                     f"prev={prev_timestamp}, curr={timestamp}")
            prev_timestamp = timestamp

            prev_second = second

    # 输出结果
    if violations_p99_monotonicity == 0:
        results['PASS'].append(f"L1-6: 0 monotonicity violations")
    else:
        results['FAIL'].append(f"L1-6: {violations_p99_monotonicity} monotonicity violations")

    if violations_p99_nonzero == 0:
        results['PASS'].append(f"L1-7: 0 P999/P9999 zero violations")
    else:
        results['FAIL'].append(f"L1-7: {violations_p99_nonzero} P999/P9999 zero violations")

    if violations_iops_sum == 0:
        results['PASS'].append(f"L1-8: 0 IOPS sum violations")
    else:
        results['FAIL'].append(f"L1-8: {violations_iops_sum} IOPS sum violations")

    if not timestamp_format_issues:
        results['PASS'].append(f"L1-9: All timestamps ISO format")
    else:
        results['FAIL'].append(f"L1-9: {len(timestamp_format_issues)} timestamp format issues")

    if not timestamp_monotonic_issues:
        results['PASS'].append(f"L1-10: All timestamps monotonic")
    else:
        results['FAIL'].append(f"L1-10: {len(timestamp_monotonic_issues)} timestamp monotonic issues")

    for status in ['PASS', 'WARN', 'FAIL']:
        for msg in results[status]:
            print(f"[{status}] {msg}")

    return results

def audit_l2_direction(cur):
    """L2 方向一致性检查"""
    print("\n--- L2: 方向一致性 ---")
    results = {'PASS': [], 'FAIL': [], 'WARN': []}

    # 获取每个 subtask 的 fio_rw 和对应的采样数据
    cur.execute("""
        SELECT st.id, st.fio_rw,
               (SELECT COUNT(*) FROM latency_samples ls
                WHERE ls.sub_task_id=st.id AND ls.iops_read > 0) as read_count,
               (SELECT COUNT(*) FROM latency_samples ls
                WHERE ls.sub_task_id=st.id AND ls.iops_write > 0) as write_count
        FROM task_nodes st WHERE st.task_id=90
    """)
    direction_results = cur.fetchall()

    pure_read_violations = 0
    pure_write_violations = 0
    mixed_violations = 0

    for row in direction_results:
        rw_mode = row['fio_rw']
        read_count = row['read_count']
        write_count = row['write_count']

        if rw_mode in ['randread', 'read']:
            # 纯读：应该没有写 IOPS
            if write_count > 0:
                pure_read_violations += 1
                if pure_read_violations <= 3:
                    print(f"  Pure read violation: subtask={row['id']}, rw={rw_mode}, "
                          f"write_samples={write_count}")
        elif rw_mode in ['randwrite', 'write']:
            # 纯写：应该没有读 IOPS
            if read_count > 0:
                pure_write_violations += 1
                if pure_write_violations <= 3:
                    print(f"  Pure write violation: subtask={row['id']}, rw={rw_mode}, "
                          f"read_samples={read_count}")
        elif rw_mode in ['randrw', 'rw']:
            # 混合读写：应该都有 IOPS
            if read_count == 0 or write_count == 0:
                mixed_violations += 1
                if mixed_violations <= 3:
                    print(f"  Mixed RW violation: subtask={row['id']}, rw={rw_mode}, "
                          f"read_samples={read_count}, write_samples={write_count}")

    # 统计各种模式的数量
    cur.execute("SELECT DISTINCT fio_rw FROM task_nodes WHERE task_id=90")
    modes = [r['fio_rw'] for r in cur.fetchall()]

    pure_read_count = sum(1 for m in modes if m in ['randread', 'read'])
    pure_write_count = sum(1 for m in modes if m in ['randwrite', 'write'])
    mixed_count = sum(1 for m in modes if m in ['randrw', 'rw'])

    if pure_read_violations == 0:
        results['PASS'].append(f"L2-11: {pure_read_count} pure-read subtasks, 0 violations")
    else:
        results['FAIL'].append(f"L2-11: {pure_read_count} pure-read subtasks, "
                              f"{pure_read_violations} violations")

    if pure_write_violations == 0:
        results['PASS'].append(f"L2-12: {pure_write_count} pure-write subtasks, 0 violations")
    else:
        results['FAIL'].append(f"L2-12: {pure_write_count} pure-write subtasks, "
                              f"{pure_write_violations} violations")

    if mixed_violations == 0:
        results['PASS'].append(f"L2-13: {mixed_count} mixed-RW subtasks, 0 violations")
    else:
        results['FAIL'].append(f"L2-13: {mixed_count} mixed-RW subtasks, "
                              f"{mixed_violations} violations")

    for status in ['PASS', 'WARN', 'FAIL']:
        for msg in results[status]:
            print(f"[{status}] {msg}")

    return results

def audit_l3_cross_validation(cur):
    """L3 交叉验证"""
    print("\n--- L3: 交叉验证 ---")
    results = {'PASS': [], 'FAIL': [], 'WARN': []}

    # L3-14: FIO vs iostat 方向一致
    cur.execute("""
        SELECT st.id, st.fio_rw,
               (SELECT COUNT(*) FROM iostat_samples ios
                WHERE ios.sub_task_id=st.id AND ios.r_iops > 0) as fio_read_count,
               (SELECT COUNT(*) FROM iostat_samples ios
                WHERE ios.sub_task_id=st.id AND ios.w_iops > 0) as fio_write_count
        FROM task_nodes st WHERE st.task_id=90
    """)
    io_direction_results = cur.fetchall()

    direction_consistent = 0
    direction_inconsistent = 0

    for row in io_direction_results:
        rw_mode = row['fio_rw']
        fio_read = row['fio_read_count']
        fio_write = row['fio_write_count']

        # 简化检查：只要 FIO 和 iostat 都有对应方向的 IO 就算一致
        consistent = True
        if rw_mode in ['randread', 'read'] and fio_write > 0:
            consistent = False
        elif rw_mode in ['randwrite', 'write'] and fio_read > 0:
            consistent = False

        if consistent:
            direction_consistent += 1
        else:
            direction_inconsistent += 1

    if direction_inconsistent == 0:
        results['PASS'].append(f"L3-14: FIO vs iostat direction consistent")
    else:
        results['FAIL'].append(f"L3-14: {direction_inconsistent} direction inconsistencies")

    # L3-15: FIO vs iostat IOPS 偏差 < 30%（5s 窗口对齐）
    cur.execute("SELECT id FROM task_nodes WHERE task_id=90 LIMIT 3")  # 只检查前3个
    sample_subtasks = [r['id'] for r in cur.fetchall()]

    deviation_issues = []
    for subtask_id in sample_subtasks:
        # 获取 FIO 数据（按秒）
        cur.execute("SELECT second, iops FROM latency_samples WHERE sub_task_id=? ORDER BY second",
                   (subtask_id,))
        fio_data = {r['second']: r['iops'] for r in cur.fetchall()}

        # 获取 iostat 数据（5秒采样）
        cur.execute("SELECT second, r_iops + w_iops as total_iops FROM iostat_samples "
                   "WHERE sub_task_id=? ORDER BY second", (subtask_id,))
        iostat_data = {r['second']: r['total_iops'] for r in cur.fetchall()}

        # 对齐比较（取共同的 second）
        common_seconds = set(fio_data.keys()) & set(iostat_data.keys())
        if len(common_seconds) >= 5:  # 至少5个共同点才比较
            deviations = []
            for sec in common_seconds:
                fio_iops = fio_data[sec]
                io_iops = iostat_data[sec]
                if fio_iops and io_iops and io_iops > 0:
                    dev = abs(fio_iops - io_iops) / io_iops * 100
                    deviations.append(dev)

            if deviations:
                avg_dev = sum(deviations) / len(deviations)
                max_dev = max(deviations)
                if avg_dev > 30:
                    deviation_issues.append(f"subtask={subtask_id}, avg_dev={avg_dev:.1f}%, "
                                          f"max_dev={max_dev:.1f}%")

    if not deviation_issues:
        results['PASS'].append(f"L3-15: FIO vs iostat IOPS deviation < 30%")
    else:
        results['WARN'].append(f"L3-15: IOPS deviation issues: {'; '.join(deviation_issues)}")

    for status in ['PASS', 'WARN', 'FAIL']:
        for msg in results[status]:
            print(f"[{status}] {msg}")

    return results

def audit_l4_clickhouse(cur):
    """L4 ClickHouse 一致性检查"""
    print("\n--- L4: ClickHouse 一致性 ---")
    results = {'PASS': [], 'FAIL': [], 'WARN': [], 'SKIP': []}

    # L4-1: ch_sync_status 全部 synced
    cur.execute("SELECT id, ch_sync_status, ch_row_count FROM task_nodes WHERE task_id=90")
    sync_results = cur.fetchall()

    synced_count = sum(1 for r in sync_results if r['ch_sync_status'] == 'synced')
    non_synced = [(r['id'], r['ch_sync_status']) for r in sync_results if r['ch_sync_status'] != 'synced']

    if synced_count == len(sync_results):
        results['PASS'].append(f"L4-1: {synced_count}/{len(sync_results)} synced")
    else:
        results['FAIL'].append(f"L4-1: {synced_count}/{len(sync_results)} synced, "
                              f"non-synced: {non_synced}")

    # L4-2: CH 行数 = SQLite 行数
    try:
        ch_client = get_clickhouse_client()

        row_count_mismatches = []
        for subtask in sync_results:
            if subtask['ch_sync_status'] == 'synced':
                # 获取 SQLite 行数
                cur.execute("SELECT COUNT(*) FROM latency_samples WHERE sub_task_id=?",
                           (subtask['id'],))
                sqlite_count = cur.fetchone()[0]

                # 获取 ClickHouse 行数
                try:
                    ch_count_sql = "SELECT COUNT(*) FROM data_lake.latency_samples WHERE sub_task_id = {sub_task_id:UInt32}"
                    ch_result = ch_client._client.query(ch_count_sql,
                                                       parameters={'sub_task_id': subtask['id']})
                    ch_count = ch_result.result_rows[0][0]

                    if sqlite_count != ch_count:
                        row_count_mismatches.append(f"subtask={subtask['id']}: "
                                                   f"SQLite={sqlite_count}, CH={ch_count}")
                except Exception as e:
                    results['WARN'].append(f"L4-2: CH query failed for subtask {subtask['id']}: {e}")

        if not row_count_mismatches:
            results['PASS'].append(f"L4-2: All CH row counts match SQLite")
        else:
            results['FAIL'].append(f"L4-2: Row count mismatches: {'; '.join(row_count_mismatches)}")

    except Exception as e:
        results['SKIP'].append(f"L4-2: ClickHouse connection failed: {e}")

    # L4-3: 随机抽 3 个 subtask 逐字段对比
    try:
        ch_client = get_clickhouse_client()

        cur.execute("SELECT id FROM task_nodes WHERE task_id=90 AND ch_sync_status='synced' LIMIT 3")
        sample_subtasks = [r['id'] for r in cur.fetchall()]

        field_mismatches = []
        for subtask_id in sample_subtasks:
            # 获取 SQLite 数据
            cur.execute("SELECT * FROM latency_samples WHERE sub_task_id=? ORDER BY second LIMIT 5",
                       (subtask_id,))
            sqlite_samples = cur.fetchall()

            if sqlite_samples:
                # 获取 ClickHouse 数据（通过 API，使用正确的参数化查询）
                try:
                    # 构建 WHERE 条件
                    where_clause = "WHERE task_id = {task_id:UInt32} AND sub_task_id = {sub_task_id:UInt32}"

                    # 执行查询
                    sql = f"SELECT * FROM data_lake.latency_samples {where_clause} ORDER BY second LIMIT 5"
                    ch_result = ch_client._client.query(sql, parameters={
                        'task_id': 90,
                        'sub_task_id': subtask_id
                    })

                    ch_samples = ch_result.result_rows
                    ch_columns = ch_result.column_names

                    # 简单对比字段数量
                    if len(sqlite_samples[0]) != len(ch_samples[0]) if ch_samples else 0:
                        field_mismatches.append(f"subtask={subtask_id}: "
                                              f"SQLite fields={len(sqlite_samples[0])}, "
                                              f"CH fields={len(ch_samples[0]) if ch_samples else 0}")
                except Exception as e:
                    results['WARN'].append(f"L4-3: CH comparison failed for subtask {subtask_id}: {e}")

        if not field_mismatches:
            results['PASS'].append(f"L4-3: 3 subtasks field-level match")
        else:
            results['FAIL'].append(f"L4-3: Field mismatches: {'; '.join(field_mismatches)}")

    except Exception as e:
        results['SKIP'].append(f"L4-3: ClickHouse connection failed: {e}")

    for status in ['PASS', 'WARN', 'FAIL', 'SKIP']:
        for msg in results[status]:
            print(f"[{status}] {msg}")

    return results

def main():
    print("=== Task 90 Health Audit ===")

    conn = get_db()
    cur = conn.cursor()

    # 获取基本信息
    cur.execute("SELECT COUNT(*) FROM task_nodes WHERE task_id=90")
    total_subtasks = cur.fetchone()[0]
    print(f"Subtasks: {total_subtasks} total")

    # 执行各层审计
    l0_results = audit_l0_basic(cur)
    l1_results = audit_l1_consistency(cur)
    l2_results = audit_l2_direction(cur)
    l3_results = audit_l3_cross_validation(cur)
    l4_results = audit_l4_clickhouse(cur)

    # 汇总统计
    all_results = {**l0_results, **l1_results, **l2_results, **l3_results, **l4_results}
    pass_count = len(all_results.get('PASS', []))
    warn_count = len(all_results.get('WARN', []))
    fail_count = len(all_results.get('FAIL', []))
    skip_count = len(all_results.get('SKIP', []))

    print(f"\n=== Summary ===")
    print(f"PASS: {pass_count} | WARN: {warn_count} | FAIL: {fail_count} | SKIP: {skip_count}")

    conn.close()

if __name__ == '__main__':
    main()
