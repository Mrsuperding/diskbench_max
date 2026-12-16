import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# iostat 数据
rows = conn.execute("SELECT task_node_id, device, COUNT(*) as cnt FROM iostat_samples WHERE task_id=1131 GROUP BY task_node_id, device").fetchall()
print("iostat:")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))
if not rows:
    print("  (no data)")

rows = conn.execute("SELECT dev_cnt, COUNT(*) as sec_cnt FROM (SELECT second, COUNT(DISTINCT device) as dev_cnt FROM iostat_samples WHERE task_id=1131 GROUP BY second) t GROUP BY dev_cnt").fetchall()
print("device count:")
for r in rows:
    d = dict(r)
    print("  {} devices: {} seconds".format(d["dev_cnt"], d["sec_cnt"]))
if not rows:
    print("  (no data)")

# progress_log 中的 iostat 日志
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1131").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "iostat" in line.lower() or "已启动" in line or "未启动" in line:
                print("LOG: " + line[:200])
