import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# iostat_samples
row = conn.execute("SELECT COUNT(*) as cnt FROM iostat_samples").fetchone()
cnt = row[0] if not isinstance(row, dict) else row["cnt"]
print(f"iostat_samples: {cnt} rows")

# tasks
row = conn.execute("SELECT COUNT(*) as cnt FROM tasks").fetchone()
task_cnt = row[0] if not isinstance(row, dict) else row["cnt"]
print(f"tasks: {task_cnt} rows")

# progress_log size
row = conn.execute("SELECT SUM(LENGTH(progress_log)) as total FROM tasks").fetchone()
total = row[0] if not isinstance(row, dict) else row["total"]
print(f"progress_log total: {total} bytes ({total/1024/1024:.1f} MB)" if total else "progress_log: empty")

# iostat by task
rows = conn.execute("SELECT task_id, COUNT(*) as cnt FROM iostat_samples GROUP BY task_id ORDER BY cnt DESC LIMIT 10").fetchall()
print("\niostat_samples by task (top 10):")
for r in rows:
    d = dict(r) if isinstance(r, dict) else {"task_id": r[0], "cnt": r[1]}
    print(f"  task {d['task_id']}: {d['cnt']} rows")

# old tasks
rows = conn.execute("SELECT id, name, status, created_at, LENGTH(progress_log) as log_size FROM tasks ORDER BY id DESC LIMIT 10").fetchall()
print("\nRecent tasks:")
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    log_mb = d.get("log_size", 0) or 0
    log_mb = log_mb / 1024 / 1024 if log_mb else 0
    print(f"  task {d.get('id')}: status={d.get('status')}, log={log_mb:.1f}MB, created={d.get('created_at')}")
