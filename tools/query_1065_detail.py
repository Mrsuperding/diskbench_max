import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 查看 task 1065 的 latency_samples 按 sub_task_id 分组
rows = conn.execute("""
    SELECT sub_task_id, task_node_id, COUNT(*) as cnt,
           MIN(second) as min_sec, MAX(second) as max_sec,
           MIN(iops) as min_iops, MAX(iops) as max_iops,
           AVG(iops) as avg_iops, STDDEV(iops) as std_iops,
           MIN(lat_avg) as min_lat, MAX(lat_avg) as max_lat,
           AVG(lat_avg) as avg_lat, STDDEV(lat_avg) as std_lat
    FROM latency_samples WHERE task_id=1065
    GROUP BY sub_task_id, task_node_id
""").fetchall()

print("=== Per sub_task stats ===")
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    print("  sub_task_id={}, task_node_id={}, count={}".format(
        d.get("sub_task_id"), d.get("task_node_id"), d.get("cnt")))
    print("    sec: {}-{}".format(d.get("min_sec"), d.get("max_sec")))
    print("    iops: min={}, max={}, avg={:.0f}, std={:.0f}".format(
        d.get("min_iops"), d.get("max_iops"), d.get("avg_iops") or 0, d.get("std_iops") or 0))
    print("    lat_avg: min={:.1f}, max={:.1f}, avg={:.1f}, std={:.1f}".format(
        d.get("min_lat") or 0, d.get("max_lat") or 0, d.get("avg_lat") or 0, d.get("std_lat") or 0))

# 查看同一秒有多条记录的情况
rows2 = conn.execute("""
    SELECT second, COUNT(*) as cnt, GROUP_CONCAT(sub_task_id) as sub_ids
    FROM latency_samples WHERE task_id=1065
    GROUP BY second HAVING cnt > 1
    ORDER BY second LIMIT 20
""").fetchall()

print("\n=== Same second, multiple sub_tasks ===")
for r in rows2:
    d = dict(r) if isinstance(r, dict) else {}
    print("  sec={}, count={}, sub_ids={}".format(d.get("second"), d.get("cnt"), d.get("sub_ids")))

# 查看时间断裂
rows3 = conn.execute("""
    SELECT second, sub_task_id, iops, lat_avg, timestamp
    FROM latency_samples WHERE task_id=1065 AND sub_task_id=98805
    ORDER BY second LIMIT 50
""").fetchall()

print("\n=== Subtask 98805 timeline ===")
for r in rows3:
    d = dict(r) if isinstance(r, dict) else {}
    print("  sec={}, iops={}, lat_avg={:.1f}, ts={}".format(
        d.get("second"), d.get("iops"), d.get("lat_avg") or 0, d.get("timestamp")))
