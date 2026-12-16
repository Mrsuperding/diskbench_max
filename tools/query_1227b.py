import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看子任务 108314 的采集结果
rows = conn.execute("""
    SELECT id, iops, bw, lat_avg, lat_99, lat_999, lat_max, fio_version, parser_version
    FROM task_nodes WHERE id=108314
""").fetchall()
for r in rows:
    d = dict(r)
    print("=== ST108314 ===")
    for k, v in d.items():
        print("  {}: {}".format(k, v))

# 看 progress_log 中的采集日志
row = conn.execute("SELECT progress_log FROM tasks WHERE id=1227").fetchone()
if row:
    log = row[0] if not isinstance(row, dict) else row["progress_log"]
    if log:
        for line in log.strip().split("\n"):
            if "108314" in line or "ST108314" in line:
                print(line[:300])
