import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# Task 1224: 线程超时 1350s
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1224").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "FIO命令" in line or "FIO 进程已启动" in line or "线程超时" in line or "崩溃" in line or "执行失败" in line or "执行完成" in line:
                print("1224: " + line[:250])

print("\n---")

# Task 1230: 56 failed, 52 pending, 40 running — 看失败的子任务
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, fio_iodepth, status, error_msg, started_at, finished_at
    FROM task_nodes WHERE task_id=1230 AND status='failed'
    ORDER BY id LIMIT 5
""").fetchall()
print("=== Task 1230 failed subtasks ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, depth={}, error={}, started={}, finished={}".format(
        d["id"], d["fio_bs"], d["fio_rw"], d["fio_iodepth"],
        str(d.get("error_msg",""))[:100], d["started_at"], d["finished_at"]))

# Task 1230 progress_log 关键行
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1230").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "崩溃" in line or "执行失败" in line or "线程超时" in line or "SSH" in line and "失败" in line:
                print("1230: " + line[:250])

print("\n---")

# Task 1234: 48 running, 101 pending — 看是否卡住
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1234").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        print("=== Task 1234 last 5 lines ===")
        for line in lines[-5:]:
            print("  " + line[:250])
        # 看第一行的时间
        print("  First line:", lines[0][:200] if lines else "(empty)")
        print("  Last line:", lines[-1][:200] if lines else "(empty)")
