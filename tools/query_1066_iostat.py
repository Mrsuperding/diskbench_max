import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# iostat_samples for task 1066
rows = conn.execute("""
    SELECT task_node_id, sub_task_id, device, COUNT(*) as cnt,
           MIN(second) as min_sec, MAX(second) as max_sec
    FROM iostat_samples WHERE task_id=1066
    GROUP BY task_node_id, sub_task_id, device
""").fetchall()

print("=== iostat_samples for task 1066 ===")
if not rows:
    print("  NO DATA!")
else:
    for r in rows:
        d = dict(r) if isinstance(r, dict) else {}
        print("  task_node_id={}, sub_task_id={}, device={}, count={}, sec={}~{}".format(
            d.get("task_node_id"), d.get("sub_task_id"), d.get("device"),
            d.get("cnt"), d.get("min_sec"), d.get("max_sec")))

# 查看几行实际数据
rows2 = conn.execute("""
    SELECT second, task_node_id, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, timestamp
    FROM iostat_samples WHERE task_id=1066
    ORDER BY second LIMIT 20
""").fetchall()

print("\n=== iostat_samples detail ===")
for r in rows2:
    d = dict(r) if isinstance(r, dict) else {}
    print("  sec={}, node={}, dev={}, tps={}, r_iops={}, w_iops={}, r_bw={}, w_bw={}, ts={}".format(
        d.get("second"), d.get("task_node_id"), d.get("device"),
        d.get("tps"), d.get("r_iops"), d.get("w_iops"),
        d.get("r_bw_kbs"), d.get("w_bw_kbs"), d.get("timestamp")))

# 对比 latency_samples 和 iostat_samples 在同一秒的数据
print("\n=== Compare latency vs iostat at gap points ===")
for sec in [36, 37, 43, 44, 67, 68, 82, 83]:
    lat = conn.execute("""
        SELECT second, task_node_id, iops, bw FROM latency_samples
        WHERE task_id=1066 AND second={} ORDER BY task_node_id
    """.format(sec)).fetchall()
    iostat = conn.execute("""
        SELECT second, task_node_id, device, tps, r_bw_kbs, w_bw_kbs FROM iostat_samples
        WHERE task_id=1066 AND second={} ORDER BY task_node_id, device
    """.format(sec)).fetchall()
    print("  sec={}: latency={} iostat={}".format(
        sec,
        [(dict(r).get("task_node_id"), dict(r).get("iops"), dict(r).get("bw")) for r in lat],
        [(dict(r).get("task_node_id"), dict(r).get("device"), dict(r).get("tps"),
          (dict(r).get("r_bw_kbs") or 0 + (dict(r).get("w_bw_kbs") or 0))) for r in iostat]
    ))
