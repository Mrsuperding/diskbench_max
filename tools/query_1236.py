import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

row = conn.execute("SELECT id, name, status, error_msg, started_at, finished_at FROM tasks WHERE id=1236").fetchone()
if row:
    d = dict(row)
    print("=== Task 1236 ===")
    print("  name:", d["name"])
    print("  status:", d["status"])
    print("  error_msg:", str(d.get("error_msg",""))[:500])
    print("  started_at:", d["started_at"])
    print("  finished_at:", d["finished_at"])

# 子任务状态
rows = conn.execute("SELECT status, COUNT(*) as cnt FROM task_nodes WHERE task_id=1236 GROUP BY status").fetchall()
print("\n=== subtask status ===")
for r in rows:
    d = dict(r)
    print("  {}: {}".format(d["status"], d["cnt"]))

# 看失败的子任务
rows = conn.execute("SELECT id, fio_bs, fio_rw, fio_iodepth, node_id, error_msg, started_at, finished_at FROM task_nodes WHERE task_id=1236 AND status='failed' LIMIT 5").fetchall()
print("\n=== failed subtasks ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, depth={}, node={}, started={}, finished={}".format(
        d["id"], d["fio_bs"], d["fio_rw"], d["fio_iodepth"], d["node_id"], d["started_at"], d["finished_at"]))
    print("    error:", str(d.get("error_msg",""))[:200])

# progress_log
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1236").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        print("\n=== progress_log (last 20) ===")
        for line in lines[-20:]:
            print("  ", line[:250])
