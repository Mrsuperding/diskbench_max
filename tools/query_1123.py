import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看 progress_log 中的 iostat 相关日志
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1123").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "iostat" in line.lower() or "FIO" in line or "error" in line.lower() or "未启动" in line or "已启动" in line:
                print(line[:200])
    else:
        print("empty")
else:
    print("task not found")

# iostat 数据
rows = conn.execute("SELECT task_node_id, device, COUNT(*) as cnt FROM iostat_samples WHERE task_id=1123 GROUP BY task_node_id, device").fetchall()
print("\niostat:")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))
if not rows:
    print("  (no data)")
