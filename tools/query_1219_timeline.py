import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看 progress_log 中 FIO 启动和超时的间隔
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1219").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        print("=== FIO start/timeout timeline ===")
        for line in lines:
            if "FIO 进程已启动" in line or "线程超时" in line or "FIO 已瞬间" in line or "FIO命令" in line or "崩溃" in line or "增量采集" in line:
                print("  " + line[:300])
