#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
任务健康度全检脚本
用法: python tools/check_task_health.py <task_id>

检查项:
   1. 子任务完成状态
   2. 采样层字段完整性（含 timestamp/read_write/P99）
   3. 汇总层字段完整性
   4. 采样覆盖率
   5. 纯读/纯写方向字段正确性
   6. QD 一致性
   7. 加权 lat_avg 一致性
   8. 3h+ 场景稳定性
   9. 前端 API 可用性
  10. 导出数据完整性
  11. sub_task_id=0 脏数据检查
  12. fio_output 文件可读性
  13. rwmixread 比例检查
  14. FIO 版本一致性
  15. P9999 > max*1.01 分布检查
  16. chain violations 详细信息
  17. 逗号残留值检测（子任务未展开检测）
  18. 数据一致性校验（场景勾选时执行）
"""
import sys
import os
import json
import time

# 允许从项目根目录运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.database import get_db_connection

PASS = '[PASS]'
FAIL = '[FAIL]'
WARN = '[WARN]'
SKIP = '[SKIP]'

BASE_URL = 'http://127.0.0.1:5000'


def get_conn():
    return get_db_connection()


def check_task(task_id):
    conn = get_conn()
    issues = []
    warnings = []
    checks_passed = 0
    checks_total = 0

    # ============================================================
    # 0. 任务基本信息
    # ============================================================
    task = conn.execute('SELECT * FROM tasks WHERE id=%s', (task_id,)).fetchone()
    if not task:
        print(f'{FAIL} 任务 {task_id} 不存在')
        return

    print('=' * 70)
    print(f'任务健康度检查 — task {task_id}')
    print(f'名称: {task["name"]}  状态: {task["status"]}')
    print('=' * 70)

    sts = conn.execute('''
        SELECT s.*,
               COALESCE(nd.device_path, s.devices) AS device,
               sc.name as scenario_name,
               CASE WHEN s.fio_rw IS NOT NULL AND s.fio_rw != '' THEN s.fio_rw ELSE sc.rw END as rw,
               CASE WHEN s.fio_bs IS NOT NULL AND s.fio_bs != '' THEN s.fio_bs ELSE sc.bs END as bs,
               CASE WHEN s.fio_iodepth IS NOT NULL AND s.fio_iodepth > 0 THEN s.fio_iodepth ELSE sc.iodepth END as iodepth
        FROM task_nodes s
        LEFT JOIN scenarios sc ON s.scenario_id=sc.id
        LEFT JOIN node_devices nd ON s.device_id = nd.id
        WHERE s.task_id=? ORDER BY s.id
    ''', (task_id,)).fetchall()

    if not sts:
        print(f'{FAIL} 无子任务')
        return

    # ============================================================
    # 1. 子任务完成率
    # ============================================================
    print(f'\n【1】子任务完成率')
    checks_total += 1
    completed = sum(1 for s in sts if s['status'] == 'completed')
    if completed == len(sts):
        print(f'  {PASS} {completed}/{len(sts)} completed')
        checks_passed += 1
    else:
        failed_list = [f'ST{s["id"]}({s["status"]})' for s in sts if s['status'] != 'completed']
        print(f'  {FAIL} {completed}/{len(sts)} completed, 失败: {", ".join(failed_list)}')
        issues.append(f'完成率 {completed}/{len(sts)}')

    # ============================================================
    # 2. 汇总层字段完整性
    # ============================================================
    print(f'\n【2】汇总层字段完整性')
    summary_fields = ['iops', 'lat_avg', 'parser_version']
    v3_fields = ['iops_read', 'iops_write', 'read_lat', 'write_lat', 'fio_version']

    for s in sts:
        if s['status'] != 'completed':
            continue
        checks_total += 1
        missing = []
        for f in summary_fields:
            if s[f] is None or s[f] == '':
                missing.append(f)
        is_v3 = s['parser_version'] == 'fio_v3_log'
        if is_v3:
            for f in v3_fields:
                if f in ('read_lat', 'write_lat'):
                    continue  # 按方向判断，下面单独检查
                if s[f] is None or s[f] == '':
                    missing.append(f)
        if missing:
            print(f'  {FAIL} ST{s["id"]} 缺少: {", ".join(missing)}')
            issues.append(f'ST{s["id"]} 汇总层缺字段: {missing}')
        else:
            print(f'  {PASS} ST{s["id"]} parser={s["parser_version"]} fio={s["fio_version"]}')
            checks_passed += 1

    # ============================================================
    # 3. 采样层字段完整性（抽查第6个点）
    # ============================================================
    print(f'\n【3】采样层字段完整性')
    for s in sts:
        if s['status'] != 'completed':
            continue
        checks_total += 1
        sample = conn.execute('''
            SELECT timestamp, second, iops, bw, lat_avg, lat_p99, lat_max,
                   iops_read, iops_write, bw_read, bw_write, read_lat, write_lat
            FROM latency_samples WHERE task_node_id=? ORDER BY second LIMIT 1 OFFSET 5
        ''', (s['id'],)).fetchone()
        if not sample:
            print(f'  {FAIL} ST{s["id"]} 无采样数据')
            issues.append(f'ST{s["id"]} 无采样数据')
            continue

        sample_issues = []
        # timestamp
        if not sample['timestamp'] or sample['timestamp'] == '':
            sample_issues.append('timestamp空')
        # 核心字段
        for f in ['iops', 'bw', 'lat_avg']:
            if sample[f] is None:
                sample_issues.append(f'{f}=None')
        # P99 应为 NULL 不为 0（v3）
        is_v3 = s['parser_version'] == 'fio_v3_log'
        if is_v3:
            if sample['lat_p99'] is not None and sample['lat_p99'] == 0:
                sample_issues.append('P99=0(应为NULL)')
            # read/write
            if sample['iops_read'] is None:
                sample_issues.append('iops_read=None')
            if sample['iops_write'] is None:
                sample_issues.append('iops_write=None')

        if sample_issues:
            print(f'  {FAIL} ST{s["id"]}: {", ".join(sample_issues)}')
            issues.append(f'ST{s["id"]} 采样层: {sample_issues}')
        else:
            ts_short = sample['timestamp'][:19] if sample['timestamp'] else '?'
            print(f'  {PASS} ST{s["id"]} ts="{ts_short}" P99={"NULL" if sample["lat_p99"] is None else sample["lat_p99"]}')
            checks_passed += 1

    # ============================================================
    # 4. 采样覆盖率
    # ============================================================
    print(f'\n【4】采样覆盖率')
    for s in sts:
        if s['status'] != 'completed':
            continue
        checks_total += 1
        cnt = conn.execute('SELECT COUNT(*) as c FROM latency_samples WHERE task_node_id=%s', (s['id'],)).fetchone()['c']
        rt = s['effective_runtime'] or 0
        coverage = cnt / rt * 100 if rt > 0 else 0
        if coverage >= 95:
            print(f'  {PASS} ST{s["id"]} {cnt}/{rt} ({coverage:.0f}%)')
            checks_passed += 1
        elif coverage >= 80:
            print(f'  {WARN} ST{s["id"]} {cnt}/{rt} ({coverage:.0f}%)')
            warnings.append(f'ST{s["id"]} 覆盖率 {coverage:.0f}%')
            checks_passed += 1  # warn 算通过
        else:
            print(f'  {FAIL} ST{s["id"]} {cnt}/{rt} ({coverage:.0f}%)')
            issues.append(f'ST{s["id"]} 覆盖率仅 {coverage:.0f}%')

    # ============================================================
    # 5. 纯读/纯写方向字段正确性
    # ============================================================
    print(f'\n【5】方向字段正确性')
    for s in sts:
        if s['status'] != 'completed':
            continue
        rw = s['rw']
        if not rw:
            continue
        checks_total += 1
        sample = conn.execute('''
            SELECT iops_read, iops_write, read_lat, write_lat
            FROM latency_samples WHERE task_node_id=? AND iops_read+iops_write > 10
            ORDER BY second LIMIT 1 OFFSET 5
        ''', (s['id'],)).fetchone()
        if not sample:
            print(f'  {SKIP} ST{s["id"]} {rw}: 无有效采样')
            continue

        ok = True
        detail = ''
        if rw in ('randread', 'read'):
            if sample['iops_write'] and sample['iops_write'] > 0:
                ok = False
                detail = f'write_iops={sample["iops_write"]} 应为0'
            elif sample['write_lat'] is not None and sample['write_lat'] > 0:
                ok = False
                detail = f'write_lat={sample["write_lat"]} 应为None'
            else:
                detail = 'write_iops=0 write_lat=None'
        elif rw in ('randwrite', 'write'):
            if sample['iops_read'] and sample['iops_read'] > 0:
                ok = False
                detail = f'read_iops={sample["iops_read"]} 应为0'
            elif sample['read_lat'] is not None and sample['read_lat'] > 0:
                ok = False
                detail = f'read_lat={sample["read_lat"]} 应为None'
            else:
                detail = 'read_iops=0 read_lat=None'
        elif rw == 'randrw':
            if not sample['iops_read'] or sample['iops_read'] <= 0:
                ok = False
                detail = f'read_iops={sample["iops_read"]} 应>0'
            elif not sample['iops_write'] or sample['iops_write'] <= 0:
                ok = False
                detail = f'write_iops={sample["iops_write"]} 应>0'
            else:
                detail = f'r_iops={sample["iops_read"]:.0f} w_iops={sample["iops_write"]:.0f}'

        if ok:
            print(f'  {PASS} ST{s["id"]} {rw}: {detail}')
            checks_passed += 1
        else:
            print(f'  {FAIL} ST{s["id"]} {rw}: {detail}')
            issues.append(f'ST{s["id"]} {rw} 方向错误: {detail}')

    # ============================================================
    # 6. QD 一致性（观察项）
    # ============================================================
    print(f'\n【6】QD 一致性（观察项）')
    for s in sts:
        if s['status'] != 'completed' or not s['iodepth']:
            continue
        samples = conn.execute('''
            SELECT iops_read, iops_write, lat_avg FROM latency_samples
            WHERE task_node_id=? AND (iops_read+iops_write) > 100
        ''', (s['id'],)).fetchall()
        if not samples:
            continue
        qds = [(r['iops_read'] + r['iops_write']) * r['lat_avg'] / 1e6
               for r in samples if r['lat_avg'] and r['lat_avg'] > 0]
        if qds:
            avg_qd = sum(qds) / len(qds)
            dev = abs(avg_qd - s['iodepth']) / s['iodepth'] * 100 if s['iodepth'] > 0 else 0
            status = PASS if dev < 30 else WARN
            print(f'  {status} ST{s["id"]} QD_cfg={s["iodepth"]} QD_obs={avg_qd:.1f} ({dev:.0f}%)')
            if dev > 30:
                warnings.append(f'ST{s["id"]} QD 偏差 {dev:.0f}%')

    # ============================================================
    # 7. 加权 lat_avg 一致性
    # ============================================================
    print(f'\n【7】加权 lat_avg 一致性')
    for s in sts:
        if s['status'] != 'completed' or s['rw'] != 'randrw':
            continue
        checks_total += 1
        samples = conn.execute('''
            SELECT iops_read, iops_write, lat_avg, read_lat, write_lat
            FROM latency_samples WHERE task_node_id=? AND read_lat IS NOT NULL AND write_lat IS NOT NULL
        ''', (s['id'],)).fetchall()
        if not samples or len(samples) < 10:
            print(f'  {SKIP} ST{s["id"]}: 样本不足')
            continue
        total_io = sum(r['iops_read'] + r['iops_write'] for r in samples)
        if total_io <= 0:
            continue
        weighted = sum(r['read_lat'] * r['iops_read'] + r['write_lat'] * r['iops_write'] for r in samples) / total_io
        avg_lat = sum(r['lat_avg'] for r in samples) / len(samples)
        dev = abs(weighted - avg_lat) / avg_lat * 100 if avg_lat > 0 else 0
        if dev < 1:
            print(f'  {PASS} ST{s["id"]} 加权={weighted:.0f} 均值={avg_lat:.0f} 偏差{dev:.1f}%')
            checks_passed += 1
        else:
            print(f'  {WARN} ST{s["id"]} 加权={weighted:.0f} 均值={avg_lat:.0f} 偏差{dev:.1f}%')
            warnings.append(f'ST{s["id"]} lat 加权偏差 {dev:.1f}%')
            checks_passed += 1

    # ============================================================
    # 8. 长场景稳定性（runtime >= 3600）
    # ============================================================
    print(f'\n【8】长场景稳定性')
    for s in sts:
        rt = s['effective_runtime'] or 0
        if s['status'] != 'completed' or rt < 3600:
            continue
        first = conn.execute('''
            SELECT AVG(iops_read+iops_write) as avg_iops, AVG(lat_avg) as avg_lat
            FROM (SELECT * FROM latency_samples WHERE task_node_id=? ORDER BY second LIMIT 500)
        ''', (s['id'],)).fetchone()
        last = conn.execute('''
            SELECT AVG(iops_read+iops_write) as avg_iops, AVG(lat_avg) as avg_lat
            FROM (SELECT * FROM latency_samples WHERE task_node_id=? ORDER BY second DESC LIMIT 500)
        ''', (s['id'],)).fetchone()
        if first['avg_iops'] and last['avg_iops'] and first['avg_iops'] > 0:
            iops_drift = abs(first['avg_iops'] - last['avg_iops']) / first['avg_iops'] * 100
            lat_drift = abs(first['avg_lat'] - last['avg_lat']) / first['avg_lat'] * 100 if first['avg_lat'] > 0 else 0
            status = PASS if iops_drift < 20 and lat_drift < 20 else WARN
            print(f'  {status} ST{s["id"]} ({rt}s): IOPS漂移{iops_drift:.1f}% lat漂移{lat_drift:.1f}%')
            if iops_drift >= 20 or lat_drift >= 20:
                warnings.append(f'ST{s["id"]} 性能漂移 IOPS:{iops_drift:.0f}% lat:{lat_drift:.0f}%')

    # ============================================================
    # 9. 前端 API
    # ============================================================
    print(f'\n【9】前端 API')
    try:
        import requests
        checks_total += 1
        # 任务详情页
        r = requests.get(f'{BASE_URL}/tasks/{task_id}', timeout=5)
        page_ok = r.status_code == 200
        # latency API
        t0 = time.time()
        r2 = requests.get(f'{BASE_URL}/api/tasks/{task_id}/latency_data', timeout=30)
        api_time = time.time() - t0
        lat_data = r2.json() if r2.status_code == 200 else {}
        data_count = len(lat_data.get('data', []))

        print(f'  {"✅" if page_ok else "❌"} 任务详情页: {r.status_code}')
        print(f'  {"✅" if data_count > 0 else "⚠️"} latency API: {data_count} 条 ({api_time:.1f}s)')
        if page_ok and data_count > 0:
            checks_passed += 1
        elif page_ok:
            warnings.append(f'latency API 返回 {data_count} 条')
            checks_passed += 1
        else:
            issues.append('任务详情页不可访问')
    except ImportError:
        print(f'  {SKIP} requests 不可用')
    except Exception as e:
        print(f'  {FAIL} {e}')
        issues.append(f'前端异常: {e}')

    # ============================================================
    # 10. 导出
    # ============================================================
    print(f'\n【10】导出检查')
    try:
        import requests
        checks_total += 1
        r = requests.get(f'{BASE_URL}/api/tasks/{task_id}/export', timeout=30)
        if r.status_code == 200:
            content_type = r.headers.get('Content-Type', '')
            size = len(r.content)
            print(f'  {PASS} 导出成功: {size:,} bytes, type={content_type[:40]}')
            checks_passed += 1
        else:
            print(f'  {FAIL} 导出失败: {r.status_code}')
            issues.append(f'导出失败 {r.status_code}')
    except Exception as e:
        print(f'  {FAIL} {e}')



    # ============================================================
    # 11. sub_task_id=0 脏数据检查
    # ============================================================
    print(f'\n【11】task_node_id=0 脏数据')
    checks_total += 1
    dirty_count = conn.execute('''
        SELECT COUNT(*) as c FROM latency_samples
        WHERE task_node_id = 0 AND task_id = ?
    ''', (task_id,)).fetchone()['c']

    if dirty_count == 0:
        print(f'  {PASS} 无 task_node_id=0 脏数据')
        checks_passed += 1
    else:
        print(f'  {FAIL} 发现 {dirty_count} 条 task_node_id=0 脏数据')
        issues.append(f'task_node_id=0: {dirty_count} 条')

    # ============================================================
    # 12. fio_output 文件可读性
    # ============================================================
    print(f'\n【12】fio_output 文件可读性')
    for s in sts:
        if s['status'] != 'completed':
            continue
        checks_total += 1

        fio_output_path = s['fio_output'] if 'fio_output' in s.keys() else None
        if not fio_output_path:
            print(f'  {SKIP} ST{s["id"]}: 无 fio_output 路径')
            continue

        # 去掉 file:// 前缀，拼接项目根目录
        if fio_output_path.startswith('file://'):
            relative_path = fio_output_path[7:]  # 去掉 'file://'
            full_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), relative_path)
        else:
            full_path = fio_output_path

        try:
            if not os.path.exists(full_path):
                print(f'  {FAIL} ST{s["id"]}: 文件不存在 {full_path}')
                issues.append(f'ST{s["id"]} fio_output 文件不存在')
                continue

            with open(full_path, 'r', encoding='utf-8') as f:
                content = f.read().strip()
                if not content:
                    print(f'  {FAIL} ST{s["id"]}: 文件为空')
                    issues.append(f'ST{s["id"]} fio_output 文件为空')
                    continue

                # 尝试解析 JSON
                try:
                    json.loads(content)
                    print(f'  {PASS} ST{s["id"]}: JSON 格式合法')
                    checks_passed += 1
                except json.JSONDecodeError as e:
                    print(f'  {FAIL} ST{s["id"]}: 非 JSON 格式 - {str(e)[:50]}')
                    issues.append(f'ST{s["id"]} fio_output 非JSON: {str(e)[:50]}')
        except Exception as e:
            print(f'  {FAIL} ST{s["id"]}: 读取失败 - {str(e)[:50]}')
            issues.append(f'ST{s["id"]} fio_output 读取失败')

    # ============================================================
    # 13. rwmixread 比例检查（randrw 场景）
    # ============================================================
    print(f'\n【13】rwmixread 比例检查')
    for s in sts:
        if s['status'] != 'completed' or s['rw'] != 'randrw':
            continue
        checks_total += 1

        samples = conn.execute('''
            SELECT AVG(iops_read * 1.0 / (iops_read + iops_write)) as avg_ratio
            FROM latency_samples
            WHERE task_node_id = ? AND (iops_read + iops_write) > 0
        ''', (s['id'],)).fetchone()

        if not samples or samples['avg_ratio'] is None:
            print(f'  {SKIP} ST{s["id"]}: 无有效采样')
            continue

        ratio = samples['avg_ratio'] * 100  # 转百分比
        expected_ratio = s['rwmixread'] if 'rwmixread' in s.keys() else 70

        if 60 <= ratio <= 80:
            print(f'  {PASS} ST{s["id"]}: 实际读占比={ratio:.1f}% (预期{expected_ratio}%)')
            checks_passed += 1
        else:
            print(f'  {WARN} ST{s["id"]}: 实际读占比={ratio:.1f}% (预期{expected_ratio}%), 偏离正常范围')
            warnings.append(f'ST{s["id"]} rwmixread偏离: {ratio:.1f}%')
            checks_passed += 1  # WARN 算通过

    # ============================================================
    # 14. FIO 版本一致性
    # ============================================================
    print(f'\n【14】FIO 版本一致性')
    checks_total += 1
    fio_versions = conn.execute('''
        SELECT DISTINCT fio_version FROM task_nodes
        WHERE task_id = ? AND status = 'completed' AND fio_version IS NOT NULL
    ''', (task_id,)).fetchall()

    if not fio_versions:
        print(f'  {SKIP} 无 completed 子任务的 fio_version')
    else:
        has_v2 = any('2.0' in str(v['fio_version']) for v in fio_versions)
        versions_str = ', '.join(str(v['fio_version']) for v in fio_versions)

        if has_v2:
            print(f'  {FAIL} 发现 FIO 2.0 版本: {versions_str}')
            issues.append(f'FIO 2.0 版本混入: {versions_str}')
        else:
            print(f'  {PASS} 所有版本: {versions_str}')
            checks_passed += 1

    # ============================================================
    # 15. P9999 > max * 1.01 分布检查
    # ============================================================
    print(f'\n【15】P9999 > max 分布异常')
    checks_total += 1

    # 按 BS/Pattern 分组统计
    p9999_issues = conn.execute('''
        SELECT st.fio_bs, st.fio_rw, st.fio_iodepth,
               COUNT(CASE WHEN ls.lat_p9999 > ls.lat_max * 1.01 THEN 1 END) as p9999_gt_max,
               COUNT(*) as total_samples
        FROM latency_samples ls
        JOIN task_nodes st ON ls.task_node_id = st.id
        WHERE st.task_id = ? AND st.status = 'completed'
              AND ls.lat_p9999 IS NOT NULL AND ls.lat_max IS NOT NULL AND ls.lat_max > 0
        GROUP BY st.fio_bs, st.fio_rw, st.fio_iodepth
        HAVING p9999_gt_max > 0
    ''', (task_id,)).fetchall()

    if not p9999_issues:
        print(f'  {PASS} 无 P9999 > max*1.01 异常')
        checks_passed += 1
    else:
        warn_groups = []
        info_groups = []
        for row in p9999_issues:
            pct = row['p9999_gt_max'] / row['total_samples'] * 100
            label = f'{row["fio_bs"]}_{row["fio_rw"]}_QD{row["fio_iodepth"]}'

            if pct > 50:
                warn_groups.append(f'{label}: {pct:.1f}% ({row["p9999_gt_max"]}/{row["total_samples"]})')
            else:
                info_groups.append(f'{label}: {pct:.1f}% ({row["p9999_gt_max"]}/{row["total_samples"]})')

        if warn_groups:
            print(f'  {WARN} P9999>max 占比>50% 的组:')
            for wg in warn_groups:
                print(f'    {wg}')
            warnings.append(f'P9999>max高占比: {len(warn_groups)}个BS/Pattern组合')
            checks_passed += 1  # WARN 算通过

        if info_groups:
            print(f'  [INFO] P9999>max 占比较低的组:')
            for ig in info_groups[:5]:  # 最多显示5个
                print(f'    {ig}')
            if len(info_groups) > 5:
                print(f'    ... 还有 {len(info_groups)-5} 个组合')

    # ============================================================
    # 16. chain violations 详细检查（仅当存在时输出）
    # ============================================================
    print(f'\n【16】chain violations 详细信息')
    checks_total += 1
    total_chain_violations = conn.execute('''
        SELECT COUNT(*) as c
        FROM latency_samples ls
        JOIN task_nodes st ON ls.task_node_id = st.id
        WHERE st.task_id = ? AND st.status = 'completed'
              AND ls.lat_p9999 IS NOT NULL AND ls.lat_max IS NOT NULL AND ls.lat_max > 0
              AND ls.lat_p9999 > ls.lat_max * 1.01
    ''', (task_id,)).fetchone()['c']

    chain_violations_sample = conn.execute('''
        SELECT st.id as task_node_id, st.fio_bs, st.fio_rw, st.fio_iodepth, COALESCE(nd.device_path, st.devices) AS device,
               ls.second, ls.lat_p9999, ls.lat_max,
               (ls.lat_p9999 - ls.lat_max) / ls.lat_max * 100 as deviation_pct
        FROM latency_samples ls
        JOIN task_nodes st ON ls.task_node_id = st.id
        LEFT JOIN node_devices nd ON st.device_id = nd.id
        WHERE st.task_id = ? AND st.status = 'completed'
              AND ls.lat_p9999 IS NOT NULL AND ls.lat_max IS NOT NULL AND ls.lat_max > 0
              AND ls.lat_p9999 > ls.lat_max * 1.01
        ORDER BY ls.lat_p9999 DESC
        LIMIT 20
    ''', (task_id,)).fetchall()

    if total_chain_violations > 0:
        print(f'  [WARN] 发现 {total_chain_violations} 条 P9999>max*1.01 的样本（前20条）:')
        for v in chain_violations_sample:
            print(f'    ST{v["sub_task_id"]} {v["fio_bs"]}_{v["fio_rw"]}_QD{v["fio_iodepth"]} @{v["device"]}: '
                  f'second={v["second"]}, P9999={v["lat_p9999"]:.0f}, max={v["lat_max"]:.0f}, '
                  f'deviation={v["deviation_pct"]:.1f}%')
        if total_chain_violations > 20:
            print(f'    ... 还有 {total_chain_violations - 20} 条未显示')
        warnings.append(f'chain violations: {total_chain_violations} 条样本')
        checks_passed += 1  # WARN 算通过
    else:
        print(f'  [PASS] 无 P9999>max*1.01 的样本')
        checks_passed += 1

    # ============================================================
    # 17. 逗号残留值检测（子任务未展开检测）
    # ============================================================
    print(f'\n【17】逗号残留值检测')
    checks_total += 1
    residual_found = []
    for s in sts:
        for field in ('fio_bs', 'fio_rw', 'fio_iodepth'):
            val = s[field] if field in s.keys() else None
            if val and ',' in str(val):
                residual_found.append(f'ST{s["id"]}: {field}="{val}" 包含逗号残留')
    if residual_found:
        print(f'  {FAIL} 发现 {len(residual_found)} 个逗号残留值')
        for r in residual_found:
            print(f'    {r}')
        issues.append(f'逗号残留值: {len(residual_found)} 个子任务未展开')
    else:
        print(f'  {PASS} 无逗号残留值')
        checks_passed += 1

    # ============================================================
    # 18. stopped 子任务数据质量验证
    # ============================================================
    print(f'\n【18】stopped 子任务数据质量验证')
    stopped_sts = [s for s in sts if s['status'] == 'stopped']
    if stopped_sts:
        for s in stopped_sts:
            checks_total += 1
            problems = []
            sample_count = 0
            try:
                sample_row = conn.execute(
                    'SELECT COUNT(*) as cnt FROM latency_samples WHERE sub_task_id = ?',
                    (s['id'],)
                ).fetchone()
                sample_count = sample_row['cnt'] if sample_row else 0
            except Exception:
                pass
            if sample_count == 0:
                problems.append('latency_samples 为空')
            if s.get('data_quality_status') != 'partial':
                problems.append(f'data_quality_status={s.get("data_quality_status")} (应为 partial)')
            dq_msg = s.get('data_quality_msg') or ''
            if 'collected' not in dq_msg or 'seconds' not in dq_msg:
                problems.append(f'data_quality_msg 格式异常: "{dq_msg}"')
            if not s.get('iops') and not s.get('lat_avg'):
                problems.append('汇总字段(iops/lat_avg)均为空')
            if problems:
                print(f'  {FAIL} ST{s["id"]}: {", ".join(problems)}')
                issues.append(f'ST{s["id"]} stopped 数据质量异常: {problems}')
            else:
                print(f'  {PASS} ST{s["id"]}: {sample_count} 条样本, quality=partial, msg="{dq_msg}"')
                checks_passed += 1
    else:
        print(f'  {PASS} 无 stopped 子任务（跳过）')

    # ============================================================
    # 18. 数据一致性校验（场景勾选时执行）
    # ============================================================
    checks_total += 1
    # 检查场景是否启用了数据一致性校验
    scenario_ids = [r.get('scenario_id') for r in sts if r.get('scenario_id')]
    data_consistency_enabled = False
    for sid in scenario_ids:
        if not sid:
            continue
        sc = conn.execute(
            'SELECT data_consistency_check FROM scenarios WHERE id=%s',
            (sid,)).fetchone()
        if sc and sc.get('data_consistency_check'):
            data_consistency_enabled = True
            break

    if data_consistency_enabled:
        print(f'\n--- 18. 数据一致性校验（场景已启用）---')
        consistency_issues = []
        for st in sts:
            sub_id = st['id']
            # 复用 orchestrator 的逻辑：采样层 vs 汇总层交叉验证
            samples = conn.execute(
                'SELECT second, iops, bw, lat_avg, lat_max '
                'FROM latency_samples WHERE task_node_id=%s ORDER BY second',
                (sub_id,)).fetchall()
            summary_row = conn.execute(
                'SELECT iops, bw, lat_avg, lat_max FROM task_nodes WHERE id=%s',
                (sub_id,)).fetchone()

            if not samples or not summary_row:
                continue

            # IOPS 中位数 vs 汇总
            iops_vals = [s['iops'] for s in samples if s['iops'] is not None]
            if iops_vals and summary_row['iops']:
                sorted_v = sorted(iops_vals)
                mid = len(sorted_v) // 2
                med = sorted_v[mid] if len(sorted_v) % 2 == 1 else (sorted_v[mid - 1] + sorted_v[mid]) / 2
                if med > 0 and summary_row['iops'] > 0:
                    dev = abs(med - summary_row['iops']) / summary_row['iops']
                    if dev > 0.20:
                        consistency_issues.append(f'ST{sub_id}: IOPS偏差{dev:.1%}')

            # 时间连续性
            secs = [s['second'] for s in samples]
            for i in range(1, len(secs)):
                if secs[i] - secs[i - 1] > 5:
                    consistency_issues.append(f'ST{sub_id}: 时间间隙{secs[i-1]}→{secs[i]}')
                    break

        if consistency_issues:
            issues.extend(consistency_issues)
            print(f'  {FAIL} 数据一致性问题: {"; ".join(consistency_issues)}')
        else:
            checks_passed += 1
            print(f'  {PASS} 数据一致性校验通过')
    else:
        checks_passed += 1
        print(f'\n--- 18. 数据一致性校验: 未启用（跳过）---')

    # ============================================================
    # 总结
    # ============================================================
    print(f'\n{"=" * 70}')
    print(f'检查完成: {checks_passed}/{checks_total} 通过')
    if issues:
        print(f'\nIssues ({len(issues)}):')
        for i in issues:
            print(f'  [FAIL] {i}')
    if warnings:
        print(f'\nWarnings ({len(warnings)}):')
        for w in warnings:
            print(f'  [WARN] {w}')
    if not issues and not warnings:
        print(f'\n[PASS] 全部通过，任务健康')
    print('=' * 70)

    conn.close()
    return len(issues) == 0


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('用法: python tools/check_task_health.py <task_id>')
        print('示例: python tools/check_task_health.py 100128')
        sys.exit(1)
    task_id = int(sys.argv[1])
    ok = check_task(task_id)
    sys.exit(0 if ok else 1)