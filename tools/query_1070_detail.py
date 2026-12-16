import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# iostat_samples sec 0~20
rows = conn.execute("""
    SELECT second, task_node_id, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, is_valid
    FROM iostat_samples WHERE task_id=1070 AND second <= 20
    ORDER BY second, device
""").fetchall()
print("=== iostat_samples sec 0~20 ===")
for r in rows:
    d = dict(r)
    print("  sec={}, node={}, dev={}, tps={:.0f}, r_iops={:.0f}, w_iops={:.0f}, r_bw={:.0f}, v={}".format(
        d.get("second"), d.get("task_node_id"), d.get("device"),
        d.get("tps") or 0, d.get("r_iops") or 0, d.get("w_iops") or 0,
        d.get("r_bw_kbs") or 0, d.get("is_valid")))

# latency_samples sec 0~20
rows2 = conn.execute("""
    SELECT second, task_node_id, iops, bw FROM latency_samples
    WHERE task_id=1070 AND second <= 20
    ORDER BY second, task_node_id
""").fetchall()
print("\n=== latency_samples sec 0~20 ===")
for r in rows2:
    d = dict(r)
    print("  sec={}, node={}, iops={}, bw={}".format(
        d.get("second"), d.get("task_node_id"), d.get("iops"), d.get("bw")))

# iostat 时间轴对齐：看 iostat 的 second 和 latency 的 second 是否对齐
print("\n=== iostat second range ===")
rows3 = conn.execute("""
    SELECT MIN(second) as min_s, MAX(second) as max_s, COUNT(DISTINCT second) as cnt
    FROM iostat_samples WHERE task_id=1070
""").fetchall()
for r in rows3:
    d = dict(r)
    print("  sec {}~{}, {} distinct seconds".format(d.get("min_s"), d.get("max_s"), d.get("cnt")))

# 看 iostat 的 task_node_id 分布
print("\n=== iostat task_node_id distribution ===")
rows4 = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt
    FROM iostat_samples WHERE task_id=1070
    GROUP BY task_node_id, device
""").fetchall()
for r in rows4:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d.get("task_node_id"), d.get("device"), d.get("cnt")))
