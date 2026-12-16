import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 iostat_samples 中 sec=30~35 的原始数据
rows = conn.execute("""
    SELECT second, task_node_id, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs
    FROM iostat_samples WHERE task_id=1085 AND second BETWEEN 29 AND 36
    ORDER BY second, device
""").fetchall()
print("=== iostat_samples sec 29~36 ===")
for r in rows:
    d = dict(r)
    print("  sec={}, node={}, dev={}, tps={:.0f}, r_iops={:.0f}, w_iops={:.0f}, r_bw={:.0f}, w_bw={:.0f}".format(
        d["second"], d["task_node_id"], d["device"],
        d["tps"] or 0, d["r_iops"] or 0, d["w_iops"] or 0,
        d["r_bw_kbs"] or 0, d["w_bw_kbs"] or 0))

# 看 iostat task_node_id 分布
rows = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt
    FROM iostat_samples WHERE task_id=1085
    GROUP BY task_node_id, device
""").fetchall()
print("\n=== iostat task_node_id distribution ===")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))

# 看 iostat sec=31 的数据（BW~500 的秒）
rows = conn.execute("""
    SELECT second, task_node_id, device, tps, r_bw_kbs, w_bw_kbs
    FROM iostat_samples WHERE task_id=1085 AND second IN (30, 31, 32, 33, 34)
    ORDER BY second, device
""").fetchall()
print("\n=== iostat sec 30~34 (BW alternation) ===")
for r in rows:
    d = dict(r)
    total_bw = ((d["r_bw_kbs"] or 0) + (d["w_bw_kbs"] or 0)) / 1024
    print("  sec={}, node={}, dev={}, tps={:.0f}, r_bw={:.0f}, w_bw={:.0f}, total_bw_mib={:.1f}".format(
        d["second"], d["task_node_id"], d["device"],
        d["tps"] or 0, d["r_bw_kbs"] or 0, d["w_bw_kbs"] or 0, total_bw))

# 看 latency_samples 中 sec=30~34
rows = conn.execute("""
    SELECT second, task_node_id, iops, bw
    FROM latency_samples WHERE task_id=1085 AND second IN (30, 31, 32, 33, 34)
    ORDER BY second, task_node_id
""").fetchall()
print("\n=== latency_samples sec 30~34 ===")
for r in rows:
    d = dict(r)
    print("  sec={}, node={}, iops={}, bw={}".format(
        d["second"], d["task_node_id"], d["iops"], d["bw"]))
