import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看 task 1215 的 progress_log
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1215").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        print("Total lines:", len(lines))
        for line in lines:
            print(line[:300])
    else:
        print("empty progress_log")
