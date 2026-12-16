import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1219").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "FIO" in line or "线程超时" in line or "崩溃" in line or "执行失败" in line or "增量采集" in line:
                print(line[:300])
