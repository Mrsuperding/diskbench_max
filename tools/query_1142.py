import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# progress_log 中的 orchestrator 和 iostat 日志
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1142").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "orchestrator" in line.lower() or "iostat" in line.lower() or "已启动" in line or "未启动" in line:
                print(line[:200])

# iostat 数据
rows = conn.execute("SELECT task_node_id, device, COUNT(*) as cnt FROM iostat_samples WHERE task_id=1142 GROUP BY task_node_id, device").fetchall()
print("\niostat:")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))
if not rows:
    print("  (no data)")
