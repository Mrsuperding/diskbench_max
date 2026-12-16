import sys, json
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 FIO JSON 中的 clat_ns 百分位
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, fio_iodepth, lat_99, lat_999, lat_9999, lat_max
    FROM task_nodes
    WHERE task_id=1178 AND status='completed' AND scenario_id != 0
    AND fio_bs='128k' AND fio_rw='write' AND fio_iodepth=32
    LIMIT 3
""").fetchall()
print("=== task_nodes lat fields ===")
for r in rows:
    d = dict(r)
    print("  id={}: lat_99={}, lat_999={}, lat_9999={}, lat_max={}".format(
        d["id"], d["lat_99"], d["lat_999"], d["lat_9999"], d["lat_max"]))

# 看远端 FIO JSON 中的 clat_ns percentile
# 先看 collector 代码中 lat_99 是怎么提取的
