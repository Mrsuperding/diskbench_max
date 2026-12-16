import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

for tid in [1294, 1288]:
    row = conn.execute("SELECT id, name, status, error_msg, started_at, finished_at FROM tasks WHERE id=%s" % tid).fetchone()
    if row:
        d = dict(row)
        print("=== Task {} ===".format(tid))
        print("  name:", d.get("name"))
        print("  status:", d.get("status"))
        print("  error_msg:", str(d.get("error_msg", ""))[:500])
        print("  started_at:", d.get("started_at"))
        print("  finished_at:", d.get("finished_at"))
        
        # 子任务状态
        rows = conn.execute("SELECT status, COUNT(*) as cnt FROM task_nodes WHERE task_id=%s GROUP BY status" % tid).fetchall()
        print("  subtasks:", {dict(r)["status"]: dict(r)["cnt"] for r in rows})
        
        # progress_log 最后 10 行
        row2 = conn.execute("SELECT progress_log FROM tasks WHERE id=%s" % tid).fetchone()
        if row2:
            log = row2[0] if not isinstance(row2, dict) else row2["progress_log"]
            if log:
                lines = log.strip().split("\n")
                print("  progress_log (last 10):")
                for line in lines[-10:]:
                    print("    ", line[:200])
        print()
