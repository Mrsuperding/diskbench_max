import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1069").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        lines = log.strip().split("\n")
        for line in lines[-30:]:
            print(line[:250])
    else:
        print("empty progress_log")
else:
    print("task not found")
