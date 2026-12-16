import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# task 1219 状态
row = conn.execute("SELECT id, name, status, error_msg, started_at, finished_at FROM tasks WHERE id=1219").fetchone()
if row:
    d = dict(row)
    print("=== Task 1219 ===")
    print("  name:", d["name"])
    print("  status:", d["status"])
    print("  error_msg:", str(d.get("error_msg",""))[:500])
    print("  started_at:", d["started_at"])
    print("  finished_at:", d["finished_at"])

# 子任务状态统计
rows = conn.execute("SELECT status, COUNT(*) as cnt FROM task_nodes WHERE task_id=1219 GROUP BY status").fetchall()
print("\n=== Subtask status ===")
for r in rows:
    d = dict(r)
    print("  {}: {}".format(d["status"], d["cnt"]))

# 看有数据的子任务
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, status, iops, bw, lat_avg, started_at, finished_at
    FROM task_nodes WHERE task_id=1219 AND iops IS NOT NULL
    ORDER BY id LIMIT 10
""").fetchall()
print("\n=== Subtasks with data ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, status={}, iops={}, bw={}, lat_avg={}".format(
        d["id"], d["fio_bs"], d["fio_rw"], d["status"], d["iops"], d["bw"], d["lat_avg"]))
if not rows:
    print("  (none)")

# progress_log 关键行
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1219").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        print("\n=== progress_log (last 20 lines) ===")
        for line in lines[-20:]:
            print("  " + line[:300])
