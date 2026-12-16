import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 查 latency_samples 中 BW 突变的数据点
rows = conn.execute("""
    SELECT second, task_node_id, iops, bw, lat_avg, lat_p99, lat_max, timestamp
    FROM latency_samples WHERE task_id=1066
    ORDER BY second, task_node_id
""").fetchall()

print("Total samples: {}".format(len(rows)))
print()

# 找 BW 突变点
prev_bw = None
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    bw = d.get("bw")
    sec = d.get("second")
    tnid = d.get("task_node_id")
    iops = d.get("iops")
    lat = d.get("lat_avg")
    ts = d.get("timestamp")
    if bw is not None and prev_bw is not None and abs(bw - prev_bw) > 200:
        print("*** BW JUMP: sec={}, node={}, bw={:.1f}, prev_bw={:.1f}, iops={:.0f}, lat_avg={:.1f}".format(
            sec, tnid, bw, prev_bw, iops or 0, lat or 0))
    prev_bw = bw

# 按设备分组统计
print("\n=== Per device stats ===")
rows2 = conn.execute("""
    SELECT task_node_id, COUNT(*) as cnt,
           MIN(bw) as min_bw, MAX(bw) as max_bw, AVG(bw) as avg_bw,
           MIN(iops) as min_iops, MAX(iops) as max_iops, AVG(iops) as avg_iops,
           MIN(lat_avg) as min_lat, MAX(lat_avg) as max_lat, AVG(lat_avg) as avg_lat
    FROM latency_samples WHERE task_id=1066
    GROUP BY task_node_id
""").fetchall()
for r in rows2:
    d = dict(r) if isinstance(r, dict) else {}
    print("  node={}: count={}, bw=[{:.1f}~{:.1f}] avg={:.1f}, iops=[{:.0f}~{:.0f}] avg={:.0f}, lat=[{:.1f}~{:.1f}]".format(
        d.get("task_node_id"), d.get("cnt"),
        d.get("min_bw") or 0, d.get("max_bw") or 0, d.get("avg_bw") or 0,
        d.get("min_iops") or 0, d.get("max_iops") or 0, d.get("avg_iops") or 0,
        d.get("min_lat") or 0, d.get("max_lat") or 0))

# 打印全部数据点（按设备分开展示）
for tnid in [98810, 98811]:
    print("\n=== Device {} timeline ===".format(tnid))
    rows3 = conn.execute("""
        SELECT second, iops, bw, lat_avg, lat_p99, timestamp
        FROM latency_samples WHERE task_id=1066 AND task_node_id={}
        ORDER BY second
    """.format(tnid)).fetchall()
    for r in rows3:
        d = dict(r) if isinstance(r, dict) else {}
        print("  sec={}, iops={:.0f}, bw={:.1f}, lat_avg={:.1f}, p99={}, ts={}".format(
            d.get("second"), d.get("iops") or 0, d.get("bw") or 0,
            d.get("lat_avg") or 0, d.get("lat_p99"), d.get("timestamp")))
