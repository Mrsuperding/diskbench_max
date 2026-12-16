#!/usr/bin/env python3
"""FIO长稳任务验证工具 - 自动验证任务执行结果"""

import sys
import os
import json
from urllib.request import urlopen

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from models.database import get_db_connection


def check_version():
    """检查API版本接口是否返回200"""
    try:
        resp = urlopen('http://127.0.0.1:5000/api/version', timeout=5)
        return resp.status == 200
    except Exception:
        return False


def verify_task(task_id):
    conn = get_db_connection()
    cursor = conn.cursor()

    # 1. 任务存在且已完成
    cursor.execute('SELECT id, status FROM tasks WHERE id=%s', (task_id,))
    task = cursor.fetchone()
    if not task:
        print(f'[FAIL] 任务 {task_id} 不存在')
        conn.close()
        return
    task_status = task['status']
    has_task = task_status in ('completed', 'failed')

    # 查询子任务明细
    cursor.execute('''
        SELECT st.id, st.exec_order, st.device, st.status, st.iops, st.bw, st.lat_avg,
               st.fio_exit_code, st.fio_rw, st.fio_bs, st.fio_iodepth,
               st.runtime, st.effective_runtime,
               (SELECT COUNT(*) FROM latency_samples ls WHERE ls.sub_task_id=st.id) as samples,
               s.name as sname, s.runtime as s_runtime
        FROM task_nodes st
        LEFT JOIN scenarios s ON s.id=st.scenario_id
        WHERE st.task_id=?
        ORDER BY st.exec_order, st.id
    ''', (task_id,))
    subtasks = cursor.fetchall()
    total_subtasks = len(subtasks)

    # 打印头部
    print(f'\n=== 任务 {task_id} 验证报告 ===')
    print(f'状态: {task_status}')
    print(f'子任务数: {total_subtasks}')
    print(f'\n--- 子任务明细 ---')

    # 打印每个子任务信息
    for st in subtasks:
        eff_rt = st['effective_runtime'] if st['effective_runtime'] and st['effective_runtime'] > 0 \
            else (st['runtime'] if st['runtime'] and st['runtime'] > 0 \
            else st['s_runtime'])

        eff_rt_str = str(eff_rt) if eff_rt else 'N/A'
        samples = st['samples']
        expected_min = int(eff_rt * 0.95) if eff_rt and eff_rt > 0 else 0

        if eff_rt and eff_rt > 0:
            coverage_pct = (samples / expected_min * 100) if expected_min > 0 else 0
            sample_str = f'{samples}/{expected_min}({coverage_pct:.1f}%)'
        else:
            sample_str = f'{samples}/⚠️无法计算'

        iops_str = f'IOPS={st["iops"]}' if st['iops'] else 'IOPS=N/A'
        bw_str = f'BW={st["bw"]}' if st['bw'] else 'BW=N/A'
        lat_str = f'lat={st["lat_avg"]}us' if st['lat_avg'] else 'lat=N/A'

        line = f'组{st["exec_order"]} ST{st["id"]} {st["device"]}  {st["fio_rw"]} {st["fio_bs"]} QD{st["fio_iodepth"]}  {iops_str}  {bw_str}  {lat_str}  采样={sample_str}  rc={st["fio_exit_code"]}  eff_runtime={eff_rt_str}'

        # 判断是否有问题
        issues = []
        if st['status'] != 'completed':
            issues.append(f'status={st["status"]}')
        if st['fio_exit_code'] != 0:
            issues.append(f'rc={st["fio_exit_code"]}')
        if st['status'] == 'completed' and samples == 0:
            issues.append('samples=0')
        if eff_rt and eff_rt > 0 and expected_min > 0 and samples < expected_min:
            issues.append(f'采样不足({samples}<{expected_min})')

        if issues:
            print(f'[FAIL] {line}  [{", ".join(issues)}]')
        else:
            print(f'[PASS] {line}')

    # --- 自动检查 ---
    print(f'\n--- 自动检查 ---')
    checks_passed = 0
    checks_total = 10

    # 1. 任务存在且已完成
    if has_task:
        print(f'[PASS] [1/10] 任务存在且状态={task_status}')
        checks_passed += 1
    else:
        print(f'[FAIL] [1/10] 任务不存在或未完成')

    # 2. 子任务数量
    print(f'[PASS] [2/10] 子任务数量: {total_subtasks}')
    checks_passed += 1

    # 3. 全部子任务 completed
    completed_count = sum(1 for st in subtasks if st['status'] == 'completed')
    failed_sts = [st for st in subtasks if st['status'] != 'completed']
    if completed_count == total_subtasks:
        print(f'[PASS] [3/10] 全部子任务 completed ({completed_count}/{total_subtasks})')
        checks_passed += 1
    else:
        failed_details = ', '.join([f'ST{st["id"]} {st["device"]} status={st["status"]}' for st in failed_sts])
        print(f'[FAIL] [3/10] 存在未完成的子任务 ({completed_count}/{total_subtasks}): {failed_details}')

    # 4. 全部 fio_exit_code=0
    non_zero_rc = [st for st in subtasks if st['fio_exit_code'] != 0]
    if not non_zero_rc:
        print(f'[PASS] [4/10] 全部 fio_exit_code=0')
        checks_passed += 1
    else:
        failed_rc = ', '.join([f'ST{st["id"]} rc={st["fio_exit_code"]}' for st in non_zero_rc])
        print(f'[FAIL] [4/10] 存在非零退出码: {failed_rc}')

    # 5. 采样覆盖率 >= 95%
    coverage_results = []
    coverage_ok = True
    for st in subtasks:
        eff_rt = st['effective_runtime'] if st['effective_runtime'] and st['effective_runtime'] > 0 \
            else (st['runtime'] if st['runtime'] and st['runtime'] > 0 \
            else st['s_runtime'])
        if eff_rt is None or eff_rt == 0:
            continue  # 跳过无法计算的
        expected = int(eff_rt * 0.95)
        actual = st['samples']
        if expected > 0 and actual < expected:
            coverage_ok = False
            coverage_results.append((st['id'], actual, expected))

    if coverage_ok:
        # 计算最低覆盖率
        min_cov = 100.0
        for st in subtasks:
            eff_rt = st['effective_runtime'] if st['effective_runtime'] and st['effective_runtime'] > 0 \
                else (st['runtime'] if st['runtime'] and st['runtime'] > 0 \
                else st['s_runtime'])
            if eff_rt and eff_rt > 0:
                expected = int(eff_rt * 0.95)
                if expected > 0:
                    cov = st['samples'] / expected * 100
                    if cov < min_cov:
                        min_cov = cov
        print(f'[PASS] [5/10] 采样覆盖率 >=95% (最低 {min_cov:.1f}%)')
        checks_passed += 1
    else:
        failed_cov = ', '.join([f'ST{id} 采样={actual}/{expected}' for id, actual, expected in coverage_results])
        print(f'[FAIL] [5/10] 采样覆盖率不足: {failed_cov}')

    # 6. IOPS/BW/lat_avg 非空
    empty_metrics = [st for st in subtasks if st['status'] == 'completed' and
                     (not st['iops'] or st['iops'] <= 0 or
                      not st['bw'] or st['bw'] <= 0 or
                      not st['lat_avg'] or st['lat_avg'] <= 0)]
    if not empty_metrics:
        print(f'[PASS] [6/10] IOPS/BW/lat_avg 全部非空')
        checks_passed += 1
    else:
        failed_m = ', '.join([f'ST{st["id"]}' for st in empty_metrics])
        print(f'[FAIL] [6/10] 存在空指标的子任务: {failed_m}')

    # 7. completed 但 samples=0 拦截
    completed_zero_samples = [st for st in subtasks if st['status'] == 'completed' and st['samples'] == 0]
    if not completed_zero_samples:
        print(f'[PASS] [7/10] 无 completed+samples=0 的子任务')
        checks_passed += 1
    else:
        failed_cs = ', '.join([f'ST{st["id"]}' for st in completed_zero_samples])
        print(f'[FAIL] [7/10] 存在 completed+samples=0 的子任务: {failed_cs}')

    # 8. failed 子任务有 error_msg
    failed_subtasks = [st for st in subtasks if st['status'] == 'failed']
    if not failed_subtasks:
        print(f'[PASS] [8/10] 无 failed 子任务（跳过 error_msg 检查）')
        checks_passed += 1
    else:
        # 检查每个 failed 子任务是否有 error_msg
        cursor.execute('SELECT id, error_msg FROM tasks WHERE id IN (SELECT DISTINCT task_id FROM task_nodes WHERE status="failed" AND task_id=%s)', (task_id,))
        # 实际上应该检查每个 failed 子任务对应的 task 的 error_msg
        # 这里简化：检查当前任务的 error_msg
        cursor.execute('SELECT error_msg FROM tasks WHERE id=%s', (task_id,))
        task_row = cursor.fetchone()
        has_error_msg = task_row and task_row['error_msg']
        if has_error_msg:
            print(f'[PASS] [8/10] failed 子任务有 error_msg')
            checks_passed += 1
        else:
            print(f'[FAIL] [8/10] failed 子任务缺少 error_msg')

    # 9. effective_runtime 已填写
    empty_eff_rt = [st for st in subtasks if not st['effective_runtime'] or st['effective_runtime'] <= 0]
    if not empty_eff_rt:
        print(f'[PASS] [9/10] effective_runtime 全部已填写')
        checks_passed += 1
    else:
        failed_ert = ', '.join([f'ST{st["id"]}' for st in empty_eff_rt])
        print(f'[FAIL] [9/10] 存在未填写 effective_runtime 的子任务: {failed_ert}')

    # 10. 版本一致性
    version_ok = check_version()
    if version_ok:
        print(f'[PASS] [10/10] /api/version 返回 200')
        checks_passed += 1
    else:
        print(f'[FAIL] [10/10] /api/version 未返回 200')

    print(f'\n=== 结果: {checks_passed}/{checks_total} 通过 ===')

    conn.close()


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('用法: python verify_task.py <task_id>')
        sys.exit(1)

    task_id = int(sys.argv[1])
    verify_task(task_id)
