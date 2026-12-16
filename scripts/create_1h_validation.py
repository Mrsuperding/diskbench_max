# -*- coding: utf-8 -*-
"""1h 长稳验证测试 — 双节点并行"""
import sys, os, time, requests
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from models.database import get_db_connection
from models.task import TaskModel

BASE_URL = 'http://localhost:5000'

# 节点配置（需先通过数据库查询确认）
NODES = [
    {
        'node_id': 1,
        'host': '26.165.81.150',
        'devices': ['/dev/sdb', '/dev/sdc', '/dev/sdd', '/dev/sde'],
        'jump_host': '100.93.54.238',
    },
    {
        'node_id': 18,
        'host': '8.5.135.4',
        'devices': ['/dev/sdb', '/dev/sdc', '/dev/sdd', '/dev/sde'],
        'jump_host': '100.85.246.158',
    },
]

BS_LIST = ['4k', '128k', '1024k']
PATTERN_LIST = ['randread', 'randwrite', 'randrw', 'write']
IODEPTH_LIST = [1, 128]
RWMIXREAD = 70  # randrw 时的读比例
RUNTIME = 420   # 7 分钟 / subtask


def get_or_create_scenario(name, bs, rw, iodepth, runtime, rwmixread=None):
    conn = get_db_connection()
    c = conn.cursor()
    c.execute('SELECT id FROM scenarios WHERE name=?', (name,))
    row = c.fetchone()
    if row:
        conn.close()
        return row['id']
    c.execute('''INSERT INTO scenarios (name,bs,rw,iodepth,numjobs,runtime,rwmixread,test_model,description)
                 VALUES (?,?,?,?,1,?,?,\'single_vol\',?)''',
              (name, bs, rw, iodepth, runtime, rwmixread or 70,
               f'1h Validation: {bs} {rw} QD{iodepth}'))
    conn.commit()
    sid = c.lastrowid
    conn.close()
    return sid


def create_task_with_subtasks(task_name, node_id, subtask_specs):
    conn = get_db_connection()
    c = conn.cursor()
    c.execute('SELECT * FROM nodes WHERE id=?', (node_id,))
    node = dict(c.fetchone())

    task_id = TaskModel.create(task_name, subtask_specs[0]['scenario_id'])
    devices_str = ','.join(sorted(set(s['device'] for s in subtask_specs)))
    c.execute('INSERT OR IGNORE INTO task_nodes (task_id,node_id,devices) VALUES (?,?,?)',
              (task_id, node_id, devices_str))

    for spec in subtask_specs:
        c.execute('''INSERT INTO task_nodes
            (task_id, scenario_id, node_id, device, exec_order, runtime,
             fio_bs, fio_rw, fio_iodepth, status)
            VALUES (?,?,?,?,?,?,?,?,?, 'pending')''',
            (task_id, spec['scenario_id'], node_id,
             spec['device'], spec['exec_order'], spec['runtime'],
             spec['bs'], spec['rw'], spec['iodepth']))
    conn.commit()
    conn.close()
    return task_id


def build_node_subtasks(node_devices):
    """为单个节点构建子任务列表

    批次策略：每批最多 4 个子任务（对应 4 个设备并发）
    """
    subtasks = []

    # 生成所有模型组合
    models = []
    for bs in BS_LIST:
        for rw in PATTERN_LIST:
            for iodepth in IODEPTH_LIST:
                # 跳过不合理的组合
                if rw == 'write' and iodepth > 1:
                    continue  # 顺序写只用 QD1
                if rw == 'randrw' and iodepth != 128:
                    continue  # 随机混合只用 QD128

                label = f'{bs}_{rw}_QD{iodepth}'
                rwmix = RWMIXREAD if rw == 'randrw' else None
                models.append((label, bs, rw, iodepth, rwmix))

    # 按批次分配 exec_order（每批 4 个设备）
    exec_order = 0
    for i in range(0, len(models), len(node_devices)):
        batch = models[i:i+len(node_devices)]
        for j, (label, bs, rw, iodepth, rwmix) in enumerate(batch):
            sid = get_or_create_scenario(label, bs, rw, iodepth, RUNTIME, rwmix)
            subtasks.append({
                'scenario_id': sid,
                'scenario_name': label,
                'device': node_devices[j],
                'exec_order': exec_order,
                'runtime': RUNTIME,
                'bs': bs,
                'rw': rw,
                'iodepth': iodepth,
                'rwmixread': rwmix
            })
        exec_order += 1

    return subtasks


def monitor_tasks(task_ids):
    """监控任务进度"""
    while True:
        all_done = True
        timestamp = time.strftime('%H:%M:%S')

        for task_id in task_ids:
            try:
                resp = requests.get(f'{BASE_URL}/api/tasks/{task_id}/status', timeout=10)
                status_data = resp.json()
                status = status_data.get('status', 'unknown')

                # 获取完成进度
                conn = get_db_connection()
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM task_nodes WHERE task_id=? AND status IN ('completed','failed')", (task_id,))
                done = c.fetchone()[0]
                c.execute('SELECT COUNT(*) FROM task_nodes WHERE task_id=?', (task_id,))
                total = c.fetchone()[0]
                conn.close()

                print(f'[{timestamp}] Task {task_id}: {status} ({done}/{total})')

                if status in ('running', 'pending', 'partial_running', 'checking'):
                    all_done = False

            except Exception as e:
                print(f'[{timestamp}] Task {task_id}: monitor error - {e}')

        if all_done:
            print(f'\n[{timestamp}] All tasks completed!')
            break

        time.sleep(30)


def verify_clickhouse_sync(task_ids):
    """验证 ClickHouse 同步状态"""
    print('\n--- ClickHouse Sync Verification ---')
    conn = get_db_connection()
    c = conn.cursor()

    for task_id in task_ids:
        c.execute('SELECT id, ch_sync_status FROM task_nodes WHERE task_id=?', (task_id,))
        results = c.fetchall()
        synced = sum(1 for r in results if r['ch_sync_status'] == 'synced')
        pending = sum(1 for r in results if r['ch_sync_status'] == 'pending')
        failed = sum(1 for r in results if r['ch_sync_status'] == 'failed')
        print(f'Task {task_id}: {synced}/{len(results)} synced, {pending} pending, {failed} failed')

        # 检查数据完整性
        c.execute('SELECT COUNT(DISTINCT sub_task_id) FROM latency_samples WHERE task_id=?', (task_id,))
        sample_count = c.fetchone()[0]
        print(f'  latency_samples: {sample_count} sub_tasks with data')

    conn.close()


def main():
    print('=' * 60)
    print('1h 长稳验证测试 - 双节点并行')
    print('=' * 60)

    task_ids = []

    for node_config in NODES:
        node_id = node_config['node_id']
        devices = node_config['devices']
        jump_host = node_config['jump_host']

        print(f'\n--- Node {node_id} ({node_config["host"]}) via {jump_host} ---')

        # 构建子任务
        subtasks = build_node_subtasks(devices)

        # 计算预计时间
        max_order = max(s['exec_order'] for s in subtasks) if subtasks else 0
        total_batches = max_order + 1
        estimated_minutes = (total_batches * RUNTIME) / 60

        print(f'  Subtasks: {len(subtasks)}')
        print(f'  Batches: {total_batches} (4 devices per batch)')
        print(f'  Runtime per batch: {RUNTIME}s ({RUNTIME//60}min)')
        print(f'  Estimated total: ~{estimated_minutes:.1f}min')

        # 创建任务
        task_name = f'1h_Validation_Node{node_id}'
        task_id = create_task_with_subtasks(task_name, node_id, subtasks)
        task_ids.append(task_id)
        print(f'  [OK] Created task_id={task_id}')

    # 启动任务引擎
    from services.task_engine.orchestrator import TaskEngine
    engine = TaskEngine()

    print(f'\n--- Starting Tasks ---')
    for task_id in task_ids:
        print(f'Starting task {task_id}...')
        engine.submit(task_id)

    print(f'\nTasks submitted to background threads.')
    print(f'Monitoring progress (30s interval)...')

    # 监控进度
    monitor_tasks(task_ids)

    # 验证 ClickHouse 同步
    verify_clickhouse_sync(task_ids)

    print(f'\n--- Summary ---')
    for task_id in task_ids:
        print(f'Task {task_id}: http://127.0.0.1:5000/tasks/{task_id}')


if __name__ == '__main__':
    main()
