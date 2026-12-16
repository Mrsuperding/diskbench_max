import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1046").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        print(f"Total lines: {len(lines)}")
        for line in lines:
            low = line.lower()
            if any(kw in low for kw in ["ssh", "connect", "fail", "kill", "error", "retry", "crash", "重试", "崩溃", "超时", "timeout", "92.12", "92.14", "node_79", "node_89"]):
                print(line[:300])
    else:
        print("empty progress_log")
else:
    print("task not found")
