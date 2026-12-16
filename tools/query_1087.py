import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# iostat task_node_id distribution
rows = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt
    FROM iostat_samples WHERE task_id=1087
    GROUP BY task_node_id, device
""").fetchall()
print("=== iostat task_node_id distribution ===")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))

# device count per second
rows = conn.execute("""
    SELECT dev_cnt, COUNT(*) as sec_cnt FROM (
        SELECT second, COUNT(DISTINCT device) as dev_cnt
        FROM iostat_samples WHERE task_id=1087
        GROUP BY second
    ) t GROUP BY dev_cnt
""").fetchall()
print("\n=== device count distribution ===")
for r in rows:
    d = dict(r)
    print("  {} devices: {} seconds".format(d["dev_cnt"], d["sec_cnt"]))

# sec 16~25 detail
rows = conn.execute("""
    SELECT second, task_node_id, device, tps, r_bw_kbs, w_bw_kbs
    FROM iostat_samples WHERE task_id=1087 AND second BETWEEN 16 AND 25
    ORDER BY second, device
""").fetchall()
print("\n=== iostat sec 16~25 ===")
for r in rows:
    d = dict(r)
    total_bw = ((d["r_bw_kbs"] or 0) + (d["w_bw_kbs"] or 0)) / 1024
    print("  sec={}, node={}, dev={}, tps={:.0f}, total_bw={:.1f} MiB/s".format(
        d["second"], d["task_node_id"], d["device"], d["tps"] or 0, total_bw))
