import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# iostat_samples distribution
rows = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt, MIN(second) as min_s, MAX(second) as max_s
    FROM iostat_samples WHERE task_id=1083
    GROUP BY task_node_id, device
""").fetchall()
print("=== iostat_samples distribution ===")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows, sec {}~{}".format(
        d["task_node_id"], d["device"], d["cnt"], d["min_s"], d["max_s"]))

# sec 14~22
rows = conn.execute("""
    SELECT second, task_node_id, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs
    FROM iostat_samples WHERE task_id=1083 AND second BETWEEN 14 AND 22
    ORDER BY second, device
""").fetchall()
print("\n=== iostat sec 14~22 ===")
for r in rows:
    d = dict(r)
    print("  sec={}, node={}, dev={}, tps={:.0f}, r_iops={:.0f}, w_iops={:.0f}, r_bw={:.0f}, w_bw={:.0f}".format(
        d["second"], d["task_node_id"], d["device"],
        d["tps"] or 0, d["r_iops"] or 0, d["w_iops"] or 0,
        d["r_bw_kbs"] or 0, d["w_bw_kbs"] or 0))

# sec 1~16
rows = conn.execute("""
    SELECT second, task_node_id, device, tps, r_bw_kbs, w_bw_kbs
    FROM iostat_samples WHERE task_id=1083 AND second BETWEEN 1 AND 16
    ORDER BY second, device
""").fetchall()
print("\n=== iostat sec 1~16 ===")
for r in rows:
    d = dict(r)
    print("  sec={}, node={}, dev={}, tps={:.0f}, r_bw={:.0f}, w_bw={:.0f}".format(
        d["second"], d["task_node_id"], d["device"],
        d["tps"] or 0, d["r_bw_kbs"] or 0, d["w_bw_kbs"] or 0))
if not rows:
    print("  (no data)")

# task_node_id distribution
rows = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt
    FROM iostat_samples WHERE task_id=1083
    GROUP BY task_node_id, device
""").fetchall()
print("\n=== iostat task_node_id distribution ===")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))

# latency_samples distribution
rows = conn.execute("""
    SELECT task_node_id, COUNT(*) as cnt, MIN(second) as min_s, MAX(second) as max_s
    FROM latency_samples WHERE task_id=1083
    GROUP BY task_node_id
""").fetchall()
print("\n=== latency_samples distribution ===")
for r in rows:
    d = dict(r)
    print("  node={}: {} rows, sec {}~{}".format(
        d["task_node_id"], d["cnt"], d["min_s"], d["max_s"]))
