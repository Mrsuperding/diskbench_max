import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

rows = conn.execute("SELECT task_node_id, device, COUNT(*) as cnt FROM iostat_samples WHERE task_id=1127 GROUP BY task_node_id, device").fetchall()
print("iostat:")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))
if not rows:
    print("  (no data)")

row = conn.execute("SELECT progress_log FROM tasks WHERE id=1127").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "iostat" in line.lower() or "已启动" in line or "未启动" in line or "stat" in line.lower():
                print("LOG: " + line[:200])
