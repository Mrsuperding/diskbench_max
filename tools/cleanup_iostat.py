import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
import time

conn = get_db_connection()

# 找出活跃任务的 ID（需要保留的）
rows = conn.execute(
    "SELECT id FROM tasks WHERE status IN "
    "('running','checking','pausing','scheduled','stopping','cancelling','force_stopping')"
).fetchall()
active_ids = set(dict(r)['id'] if isinstance(r, dict) else r[0] for r in rows)
print(f"Active tasks to preserve: {len(active_ids)} -> {sorted(active_ids)}")

# 方案：创建新表 → 复制活跃任务数据 → 删旧表 → 重命名
# 这样比 DELETE 7300万行快得多
print("\nStep 1: Create new table...")
conn.execute("""
    CREATE TABLE IF NOT EXISTS iostat_samples_new LIKE iostat_samples
""")
conn.commit()
print("  Done")

print("\nStep 2: Copy active task data...")
if active_ids:
    id_list = ','.join(str(x) for x in sorted(active_ids))
    # 分批 INSERT...SELECT 避免超时
    for batch_start in range(0, len(sorted(active_ids)), 50):
        batch = sorted(active_ids)[batch_start:batch_start+50]
        id_str = ','.join(str(x) for x in batch)
        sql = f"INSERT INTO iostat_samples_new SELECT * FROM iostat_samples WHERE task_id IN ({id_str})"
        print(f"  Copying tasks: {batch}")
        try:
            conn.execute(sql)
            conn.commit()
        except Exception as e:
            print(f"  Error: {e}")
            conn.close()
            conn = get_db_connection()

print("\nStep 3: Count new table...")
row = conn.execute("SELECT COUNT(*) as cnt FROM iostat_samples_new").fetchone()
cnt = row[0] if not isinstance(row, dict) else row['cnt']
print(f"  New table rows: {cnt}")

print("\nStep 4: Drop old table...")
conn.execute("DROP TABLE iostat_samples")
conn.commit()
print("  Done")

print("\nStep 5: Rename new table...")
conn.execute("RENAME TABLE iostat_samples_new TO iostat_samples")
conn.commit()
print("  Done")

print("\nStep 6: Verify...")
row = conn.execute("SELECT COUNT(*) as cnt FROM iostat_samples").fetchone()
cnt = row[0] if not isinstance(row, dict) else row['cnt']
print(f"  Final iostat_samples rows: {cnt}")

print("\nDone!")
conn.close()
