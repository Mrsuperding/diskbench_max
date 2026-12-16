import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 确认代码已部署
from services.fio.v3_collector import FioV3Collector
import inspect
src = inspect.getsource(FioV3Collector.collect)
print("weighted deployed:", "weighted_read_lat" in src)

# 看最近完成的 70R30W 子任务
rows = conn.execute("""
    SELECT id, task_id, fio_bs, fio_rw, rwmixread, lat_avg, lat_avg_read, lat_avg_write
    FROM task_nodes
    WHERE status='completed' AND rwmixread=70
    ORDER BY id DESC LIMIT 5
""").fetchall()
print("\nRecent 70R30W subtasks:")
for r in rows:
    d = dict(r)
    print("  id={}, task={}, bs={}, rw={}, mix={}, lat_avg={}, lat_avg_read={}, lat_avg_write={}".format(
        d["id"], d["task_id"], d["fio_bs"], d["fio_rw"], d["rwmixread"],
        d["lat_avg"], d["lat_avg_read"], d["lat_avg_write"]))
