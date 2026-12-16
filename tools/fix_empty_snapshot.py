# -*- coding: utf-8 -*-
"""
修复 sub_tasks 表中 fio_bs/fio_rw/fio_iodepth 为空的记录
用场景当前值填充空快照字段（最佳折中：精确创建时的参数不可恢复）

用法：
    python tools/fix_empty_snapshot.py --dry-run    # 预览将要修复的记录
    python tools/fix_empty_snapshot.py              # 执行修复
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.database import get_db_connection


def fix_empty_snapshots(dry_run=False):
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('''
        SELECT st.id, st.task_id, st.scenario_id,
               st.fio_bs, st.fio_rw, st.fio_iodepth,
               s.bs, s.rw, s.iodepth
        FROM task_nodes st
        LEFT JOIN scenarios s ON st.scenario_id = s.id
        WHERE st.fio_bs IS NULL OR st.fio_bs = ''
           OR st.fio_rw IS NULL OR st.fio_rw = ''
           OR st.fio_iodepth IS NULL OR st.fio_iodepth = 0
    ''')
    rows = cursor.fetchall()

    if not rows:
        print('无需修复：所有子任务快照字段已填充')
        conn.close()
        return

    affected_tasks = set()
    for row in rows:
        r = dict(row)
        affected_tasks.add(r['task_id'])
        if dry_run:
            print(f"  [dry-run] sub_task {r['id']} (task={r['task_id']}): "
                  f"fio_bs='{r['fio_bs']}' -> '{r['bs']}', "
                  f"fio_rw='{r['fio_rw']}' -> '{r['rw']}', "
                  f"fio_iodepth={r['fio_iodepth']} -> {r['iodepth']}")

    if dry_run:
        print(f'\n[dry-run] 将修复 {len(rows)} 条记录，涉及 {len(affected_tasks)} 个任务')
        conn.close()
        return

    fix_count = 0
    for row in rows:
        r = dict(row)
        new_bs = r['fio_bs'] if r['fio_bs'] else (r['bs'] or '')
        new_rw = r['fio_rw'] if r['fio_rw'] else (r['rw'] or '')
        new_iodepth = r['fio_iodepth'] if r['fio_iodepth'] else (r['iodepth'] or 0)
        conn.execute('''
            UPDATE task_nodes SET fio_bs=?, fio_rw=?, fio_iodepth=?
            WHERE id=? AND (fio_bs IS NULL OR fio_bs = '' OR fio_rw IS NULL OR fio_rw = '' OR fio_iodepth IS NULL OR fio_iodepth = 0)
        ''', (new_bs, new_rw, new_iodepth, r['id']))
        fix_count += 1

    conn.commit()
    conn.close()
    print(f'已修复 {fix_count} 条记录，涉及 {len(affected_tasks)} 个任务: {sorted(affected_tasks)}')


if __name__ == '__main__':
    dry_run = '--dry-run' in sys.argv
    fix_empty_snapshots(dry_run=dry_run)
