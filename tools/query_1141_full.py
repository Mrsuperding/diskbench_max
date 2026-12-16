import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看 progress_log
row = conn.execute("SELECT progress_log, status FROM tasks WHERE id=1141").fetchone()
if row:
    d = dict(row)
    print(f"status: {d['status']}")
    log = d.get('progress_log', '')
    if log:
        lines = log.strip().split("\n")
        print(f"Total lines: {len(lines)}")
        for line in lines[-10:]:
            print(line[:200])
    else:
        print("empty progress_log")
else:
    print("task not found")

# iostat
rows = conn.execute("SELECT task_node_id, device, COUNT(*) as cnt FROM iostat_samples WHERE task_id=1141 GROUP BY task_node_id, device").fetchall()
print("\niostat:")
for r in rows:
    d = dict(r)
    print(f"  node={d['task_node_id']}, dev={d['device']}: {d['cnt']} rows")
if not rows:
    print("  (no data)")
