import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1117").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "iostat" in line.lower() or "FIO" in line or "error" in line.lower() or "崩溃" in line or "runner" in line.lower() or "未启动" in line or "已启动" in line:
                print(line[:200])
    else:
        print("empty")
else:
    print("task not found")
