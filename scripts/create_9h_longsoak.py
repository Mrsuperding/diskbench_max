# -*- coding: utf-8 -*-
"""9h 长稳测试一键创建"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from models.database import get_db_connection
from models.task import TaskModel

VBS1_NODE_ID = 1   # 26.165.81.150
VBS2_NODE_ID = 58  # 8.5.135.4

VBS1_DEVICES = ['/dev/sdb', '/dev/sdc', '/dev/sdd', '/dev/sde']
VBS2_DEVICES = ['/dev/sdb', '/dev/sdc', '/dev/sdd', '/dev/sde']

BS_LIST = ['4k','7k','8k','11k','16k','32k','117k','128k','256k','511k','512k','1024k','1025k']
PATTERNS = [
    ('randread',  None),
    ('randwrite', None),
    ('read',      None),
    ('write',     None),
    ('randrw',    70),
    ('rw',        70),
]
VBS1_DEPTHS = [1, 128]
VBS1_RUNTIME = 840   # 14 min
VBS2_RUNTIME = 16200  # 270 min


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
               f'LongSoak: {bs} {rw} QD{iodepth}'))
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


def build_vbs1():
    subtasks = []
    exec_order = 0
    for bs in BS_LIST:
        models = []
        for depth in VBS1_DEPTHS:
            for rw, rwmix in PATTERNS:
                label = f'{bs}_{rw}_QD{depth}'
                models.append({'name': label, 'bs': bs, 'rw': rw,
                               'iodepth': depth, 'rwmixread': rwmix})
        for i in range(0, len(models), 4):
            batch = models[i:i+4]
            for j, m in enumerate(batch):
                sid = get_or_create_scenario(m['name'], m['bs'], m['rw'],
                                             m['iodepth'], VBS1_RUNTIME, m['rwmixread'])
                subtasks.append({
                    'scenario_id': sid, 'scenario_name': m['name'],
                    'device': VBS1_DEVICES[j], 'exec_order': exec_order,
                    'runtime': VBS1_RUNTIME, 'bs': m['bs'], 'rw': m['rw'],
                    'iodepth': m['iodepth'], 'rwmixread': m['rwmixread']})
            exec_order += 1
    return subtasks


def build_vbs2():
    subtasks = []
    exec_order = 0
    idx = 0
    for rw, rwmix in PATTERNS:
        name = f'7k_{rw}_QD3'
        sid = get_or_create_scenario(name, '7k', rw, 3, VBS2_RUNTIME, rwmix)
        subtasks.append({
            'scenario_id': sid, 'scenario_name': name,
            'device': VBS2_DEVICES[idx % 4], 'exec_order': exec_order,
            'runtime': VBS2_RUNTIME, 'bs': '7k', 'rw': rw,
            'iodepth': 3, 'rwmixread': rwmix})
        idx += 1
        if idx % 4 == 0:
            exec_order += 1
    return subtasks


def main():
    print('=' * 60)
    print('9h 长稳测试 — 一键创建')
    print('=' * 60)

    print('\n--- VBS1: 全量扫描 (26.165.81.150) ---')
    vbs1 = build_vbs1()
    max1 = max(s['exec_order'] for s in vbs1)
    print(f'  模型数: {len(vbs1)}, 批次: {max1+1}, 每批: {VBS1_RUNTIME}s ({VBS1_RUNTIME//60}min)')
    print(f'  预计: {(max1+1)*VBS1_RUNTIME/3600:.1f}h')
    tid1 = create_task_with_subtasks('LongSoak_VBS1_FullSweep', VBS1_NODE_ID, vbs1)
    print(f'  [OK] task_id={tid1}')

    print('\n--- VBS2: 7k QD3 长稳 (8.5.135.4) ---')
    vbs2 = build_vbs2()
    max2 = max(s['exec_order'] for s in vbs2)
    print(f'  模型数: {len(vbs2)}, 批次: {max2+1}, 每批: {VBS2_RUNTIME}s ({VBS2_RUNTIME//60}min)')
    print(f'  预计: {(max2+1)*VBS2_RUNTIME/3600:.1f}h')
    tid2 = create_task_with_subtasks('LongSoak_VBS2_7k_QD3', VBS2_NODE_ID, vbs2)
    print(f'  [OK] task_id={tid2}')

    # 立即启动（平台没有单独的 start API，创建即运行）
    from services.task_engine.orchestrator import TaskEngine
    engine = TaskEngine()

    print(f'\n启动 VBS1 (task_id={tid1})...')
    engine.submit(tid1)

    print(f'启动 VBS2 (task_id={tid2})...')
    engine.submit(tid2)

    print('\n两个任务已提交到后台线程执行！')

    print(f'\n确认页面:')
    print(f'  VBS1: http://127.0.0.1:5000/tasks/{tid1}')
    print(f'  VBS2: http://127.0.0.1:5000/tasks/{tid2}')

    # 保持进程存活，daemon 线程需要主进程不退出
    import time
    print('\n进程保持运行中，每 2 分钟输出进度...', flush=True)
    print('Ctrl+C 退出监控（不影响已在远端运行的 FIO）', flush=True)
    while True:
        time.sleep(120)
        try:
            conn = get_db_connection()
            c = conn.cursor()
            all_done = True
            for tid in [tid1, tid2]:
                c.execute('SELECT status FROM tasks WHERE id=?', (tid,))
                s = c.fetchone()['status']
                c.execute("SELECT COUNT(*) FROM task_nodes WHERE task_id=? AND status IN ('completed','failed')", (tid,))
                d = c.fetchone()[0]
                c.execute('SELECT COUNT(*) FROM task_nodes WHERE task_id=?', (tid,))
                t = c.fetchone()[0]
                print(f'  {tid}: {s} ({d}/{t})', flush=True)
                if s not in ('completed','failed','partial_failed','cancelled'):
                    all_done = False
            conn.close()
            if all_done:
                print('All tasks completed!', flush=True)
                break
        except Exception as e:
            print(f'  monitor err: {e}', flush=True)


if __name__ == '__main__':
    main()
