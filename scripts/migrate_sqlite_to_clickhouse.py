#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
将历史数据从 SQLite 迁移到 ClickHouse

流程：
1. 连接 SQLite，按 sub_task_id 分批读取 latency_samples
2. 对每个 subtask：
   - 从 sub_tasks 表获取 device（反规范化）
   - DELETE CH 中该 subtask 旧数据（支持重跑）
   - 批量 INSERT 到 CH
   - COUNT 校验
   - 更新 sub_tasks.ch_sync_status
3. iostat_samples 同理
4. 输出汇总报告

注意：
- latency_samples 只有 30 行（task_id: 10, 14, 33），迁移很快
- sub_task_id=0 的行也要迁移（SQLite 中 sub_task_id DEFAULT 0）
- iostat_samples 的 sub_task_id 如果是 NULL，写 CH 时转为 0
"""
import sys
import os
import time
import sqlite3

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.analytics.clickhouse_client import get_clickhouse_client


def migrate_latency_samples(sqlite_cur, ch_client):
    """迁移 latency_samples"""
    print("\n=== Migrating latency_samples ===")

    # 获取所有 distinct sub_task_id
    sqlite_cur.execute("SELECT DISTINCT sub_task_id FROM latency_samples ORDER BY sub_task_id")
    sub_task_ids = [row[0] for row in sqlite_cur.fetchall()]

    if not sub_task_ids:
        print("  No latency_samples data found")
        return 0, 0

    print(f"  Found {len(sub_task_ids)} sub_task_ids: {sub_task_ids[:10]}{'...' if len(sub_task_ids) > 10 else ''}")

    total_success = 0
    total_failed = 0
    total_rows = 0

    for sub_task_id in sub_task_ids:
        try:
            # 1. 从 SQLite 读取该 subtask 全部 samples
            sqlite_cur.execute(
                "SELECT * FROM latency_samples WHERE sub_task_id = ? ORDER BY second",
                (sub_task_id,)
            )
            rows = [dict(row) for row in sqlite_cur.fetchall()]

            if not rows:
                continue

            # 2. 获取 task_id 和 device
            task_id = rows[0]['task_id']
            node_id = rows[0].get('node_id', 0)

            # 从 sub_tasks 表获取 device
            sqlite_cur.execute("SELECT device FROM task_nodes WHERE id = ?", (sub_task_id,))
            st_row = sqlite_cur.fetchone()
            device = st_row['device'] if st_row else ''

            # 3. 清理 ClickHouse 旧数据（支持重复执行）
            print(f"  Migrating sub_task_id={sub_task_id} (task={task_id}, device={device}, rows={len(rows)})...")
            ch_client.delete_samples('latency_samples', sub_task_id)

            # 4. 批量写入 ClickHouse
            ch_count = ch_client.insert_latency_samples(rows, task_id, sub_task_id, device)

            # 5. COUNT 校验
            actual_count = ch_client.count_samples('latency_samples', sub_task_id)

            if actual_count == len(rows):
                total_success += 1
                total_rows += len(rows)
                print(f"    [OK] Migrated {actual_count} rows")

                # 更新 sub_tasks.ch_sync_status
                sqlite_cur.execute(
                    "UPDATE task_nodes SET ch_sync_status = 'synced', ch_row_count = ? WHERE id = ?",
                    (actual_count, sub_task_id)
                )
            else:
                total_failed += 1
                print(f"    [FAIL] Count mismatch: expected {len(rows)}, got {actual_count}")
                sqlite_cur.execute(
                    "UPDATE task_nodes SET ch_sync_status = 'failed', ch_row_count = ? WHERE id = ?",
                    (actual_count, sub_task_id)
                )

        except Exception as e:
            total_failed += 1
            print(f"    [ERROR] sub_task_id={sub_task_id}: {e}")
            import traceback
            traceback.print_exc()

    return total_success, total_failed, total_rows


def migrate_iostat_samples(sqlite_cur, ch_client):
    """迁移 iostat_samples"""
    print("\n=== Migrating iostat_samples ===")

    # 获取所有 distinct sub_task_id（可能为 NULL）
    sqlite_cur.execute("SELECT DISTINCT sub_task_id FROM iostat_samples ORDER BY sub_task_id")
    sub_task_ids_raw = [row[0] for row in sqlite_cur.fetchall()]

    # 处理 NULL sub_task_id（转为 0）
    sub_task_ids = [st if st is not None else 0 for st in sub_task_ids_raw]

    if not sub_task_ids:
        print("  No iostat_samples data found")
        return 0, 0

    print(f"  Found {len(sub_task_ids)} sub_task_ids (including NULL->0): {sub_task_ids[:10]}{'...' if len(sub_task_ids) > 10 else ''}")

    total_success = 0
    total_failed = 0
    total_rows = 0

    for sub_task_id in sub_task_ids:
        try:
            # 1. 从 SQLite 读取该 subtask 全部 samples
            if sub_task_id == 0:
                sqlite_cur.execute(
                    "SELECT * FROM iostat_samples WHERE sub_task_id IS NULL OR sub_task_id = 0 ORDER BY second"
                )
            else:
                sqlite_cur.execute(
                    "SELECT * FROM iostat_samples WHERE sub_task_id = ? ORDER BY second",
                    (sub_task_id,)
                )

            rows = [dict(row) for row in sqlite_cur.fetchall()]

            if not rows:
                continue

            # 2. 获取 task_id
            task_id = rows[0]['task_id']

            # 3. 清理 ClickHouse 旧数据
            print(f"  Migrating iostat sub_task_id={sub_task_id} (task={task_id}, rows={len(rows)})...")
            ch_client.delete_samples('iostat_samples', sub_task_id)

            # 4. 批量写入 ClickHouse（sub_task_id NULL→0 转换在 insert_iostat_samples 内部处理）
            ch_count = ch_client.insert_iostat_samples(rows, task_id, sub_task_id)

            # 5. COUNT 校验
            actual_count = ch_client.count_samples('iostat_samples', sub_task_id)

            if actual_count == len(rows):
                total_success += 1
                total_rows += len(rows)
                print(f"    [OK] Migrated {actual_count} rows")
            else:
                total_failed += 1
                print(f"    [FAIL] Count mismatch: expected {len(rows)}, got {actual_count}")

        except Exception as e:
            total_failed += 1
            print(f"    [ERROR] sub_task_id={sub_task_id}: {e}")
            import traceback
            traceback.print_exc()

    return total_success, total_failed, total_rows


def main():
    start_time = time.time()

    print("=" * 60)
    print("SQLite to ClickHouse Migration Script")
    print("=" * 60)

    # 连接 SQLite
    db_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'perf.db')
    print(f"\nConnecting to SQLite: {db_path}")
    sqlite_conn = sqlite3.connect(db_path)
    sqlite_conn.row_factory = sqlite3.Row
    sqlite_cur = sqlite_conn.cursor()

    # 连接 ClickHouse
    print("Connecting to ClickHouse via SSH tunnel...")
    ch_client = get_clickhouse_client()
    ch_client._ensure_tunnel()
    print("ClickHouse connected")

    # 迁移 latency_samples
    lat_success, lat_failed, lat_rows = migrate_latency_samples(sqlite_cur, ch_client)

    # 迁移 iostat_samples
    io_success, io_failed, io_rows = migrate_iostat_samples(sqlite_cur, ch_client)

    # 提交 SQLite 事务
    sqlite_conn.commit()

    # 汇总报告
    elapsed = time.time() - start_time
    print("\n" + "=" * 60)
    print("Migration Summary")
    print("=" * 60)
    print(f"  latency_samples:")
    print(f"    Success: {lat_success} subtasks, {lat_rows} rows")
    print(f"    Failed:  {lat_failed} subtasks")
    print(f"  iostat_samples:")
    print(f"    Success: {io_success} subtasks, {io_rows} rows")
    print(f"    Failed:  {io_failed} subtasks")
    print(f"  Total time: {elapsed:.2f}s")
    print("=" * 60)

    if lat_failed > 0 or io_failed > 0:
        print("\nWARNING: Some subtasks failed to migrate. Check errors above.")
        sys.exit(1)
    else:
        print("\nAll migrations completed successfully!")

    sqlite_conn.close()
    ch_client.close()


if __name__ == '__main__':
    main()
