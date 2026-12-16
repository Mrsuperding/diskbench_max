import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1141").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n")[:20]:
            print(line[:200])
