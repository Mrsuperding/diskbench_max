import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# task 1227 状态
row = conn.execute("SELECT id, name, status, error_msg, started_at, finished_at FROM tasks WHERE id=1227").fetchone()
if row:
    d = dict(row)
    print("=== Task 1227 ===")
    print("  name:", d["name"])
    print("  status:", d["status"])
    print("  error_msg:", str(d.get("error_msg",""))[:300])
    print("  started_at:", d["started_at"])
    print("  finished_at:", d["finished_at"])

# 子任务状态
rows = conn.execute("SELECT status, COUNT(*) as cnt FROM task_nodes WHERE task_id=1227 GROUP BY status").fetchall()
print("\n=== Subtask status ===")
for r in rows:
    d = dict(r)
    print("  {}: {}".format(d["status"], d["cnt"]))

# 看有数据的子任务
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, status, iops, bw, lat_avg, devices, device_id, node_id
    FROM task_nodes WHERE task_id=1227 AND iops IS NOT NULL
    ORDER BY id LIMIT 10
""").fetchall()
print("\n=== Subtasks with data ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, status={}, iops={}, bw={}, lat_avg={}, devices={}".format(
        d["id"], d["fio_bs"], d["fio_rw"], d["status"], d["iops"], d["bw"], d["lat_avg"], d.get("devices")))

# 看所有子任务的 devices 字段
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, status, devices, device_id, node_id
    FROM task_nodes WHERE task_id=1227 AND scenario_id != 0
    ORDER BY id LIMIT 15
""").fetchall()
print("\n=== All subtasks devices ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, status={}, devices={}, device_id={}, node_id={}".format(
        d["id"], d["fio_bs"], d["fio_rw"], d["status"], d.get("devices"), d.get("device_id"), d.get("node_id")))

# iostat 数据
rows = conn.execute("SELECT task_node_id, device, COUNT(*) as cnt FROM iostat_samples WHERE task_id=1227 GROUP BY task_node_id, device").fetchall()
print("\n=== iostat_samples ===")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))
if not rows:
    print("  (no data)")

# progress_log 关键行
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1227").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        print("\n=== progress_log (last 15 lines) ===")
        for line in lines[-15:]:
            print("  " + line[:300])
