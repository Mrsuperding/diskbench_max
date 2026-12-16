import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

for tid in [1224, 1230, 1234]:
    row = conn.execute("SELECT id, name, status, error_msg, started_at, finished_at FROM tasks WHERE id={}".format(tid)).fetchone()
    if row:
        d = dict(row)
        print("=== Task {} ===".format(tid))
        print("  name:", d["name"])
        print("  status:", d["status"])
        print("  error_msg:", str(d.get("error_msg",""))[:500])
        print("  started_at:", d["started_at"])
        print("  finished_at:", d["finished_at"])

    rows = conn.execute("SELECT status, COUNT(*) as cnt FROM task_nodes WHERE task_id={} GROUP BY status".format(tid)).fetchall()
    print("  subtasks:")
    for r in rows:
        d = dict(r)
        print("    {}: {}".format(d["status"], d["cnt"]))

    row = conn.execute("SELECT progress_log FROM tasks WHERE id={}".format(tid)).fetchone()
    if row:
        log = row[0] if not isinstance(row, dict) else row["progress_log"]
        if log:
            lines = log.strip().split("\n")
            print("  progress_log (last 10):")
            for line in lines[-10:]:
                print("    " + line[:300])
    print()
