import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()
row = conn.execute("SELECT progress_log, status FROM tasks WHERE id=1148").fetchone()
if row:
    d = dict(row)
    print(f"status: {d['status']}")
    log = d.get('progress_log', '')
    if log:
        for line in log.strip().split("\n")[-10:]:
            print(line[:200])
