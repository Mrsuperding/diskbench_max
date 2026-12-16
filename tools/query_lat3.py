import sys, json
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 task_nodes 表中 lat_99 的分布
rows = conn.execute("""
    SELECT 
        CASE WHEN lat_99 = 0 THEN 'zero' ELSE 'nonzero' END as lat_99_status,
        CASE WHEN lat_999 = 0 THEN 'zero' ELSE 'nonzero' END as lat_999_status,
        CASE WHEN lat_9999 = 0 THEN 'zero' ELSE 'nonzero' END as lat_9999_status,
        COUNT(*) as cnt
    FROM task_nodes 
    WHERE task_id=1178 AND status='completed' AND scenario_id != 0
    GROUP BY lat_99_status, lat_999_status, lat_9999_status
""").fetchall()
print("=== lat_99/999/9999 distribution ===")
for r in rows:
    d = dict(r)
    print("  lat_99={}, lat_999={}, lat_9999={}: {} rows".format(
        d["lat_99_status"], d["lat_999_status"], d["lat_9999_status"], d["cnt"]))

# 看 lat_99=0 但 lat_999!=0 的样本
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, fio_iodepth, lat_avg, lat_99, lat_999, lat_9999, lat_max
    FROM task_nodes 
    WHERE task_id=1178 AND status='completed' AND scenario_id != 0
    AND lat_99 = 0 AND lat_999 > 0
    LIMIT 5
""").fetchall()
print("\n=== lat_99=0 but lat_999>0 ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, depth={}: lat_avg={}, lat_99={}, lat_999={}, lat_9999={}, lat_max={}".format(
        d["id"], d["fio_bs"], d["fio_rw"], d["fio_iodepth"],
        d["lat_avg"], d["lat_99"], d["lat_999"], d["lat_9999"], d["lat_max"]))

# 看 lat_99!=0 的样本
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, fio_iodepth, lat_avg, lat_99, lat_999, lat_9999, lat_max
    FROM task_nodes 
    WHERE task_id=1178 AND status='completed' AND scenario_id != 0
    AND lat_99 > 0
    LIMIT 5
""").fetchall()
print("\n=== lat_99>0 ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, depth={}: lat_avg={}, lat_99={}, lat_999={}, lat_9999={}, lat_max={}".format(
        d["id"], d["fio_bs"], d["fio_rw"], d["fio_iodepth"],
        d["lat_avg"], d["lat_99"], d["lat_999"], d["lat_9999"], d["lat_max"]))
