import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 sec=16~22 的 iostat 原始数据
rows = conn.execute("""
    SELECT second, task_node_id, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs
    FROM iostat_samples WHERE task_id=1086 AND second BETWEEN 16 AND 22
    ORDER BY second, device
""").fetchall()
print("=== iostat_samples sec 16~22 ===")
for r in rows:
    d = dict(r)
    print("  sec={}, node={}, dev={}, tps={:.0f}, r_iops={:.0f}, w_iops={:.0f}, r_bw={:.0f}, w_bw={:.0f}".format(
        d["second"], d["task_node_id"], d["device"],
        d["tps"] or 0, d["r_iops"] or 0, d["w_iops"] or 0,
        d["r_bw_kbs"] or 0, d["w_bw_kbs"] or 0))

# 看 iostat task_node_id 分布
rows = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt
    FROM iostat_samples WHERE task_id=1086
    GROUP BY task_node_id, device
""").fetchall()
print("\n=== iostat task_node_id distribution ===")
for r in rows:
    d = dict(r)
    print("  node={}, dev={}: {} rows".format(d["task_node_id"], d["device"], d["cnt"]))

# 看哪些秒只有一个设备的数据
rows = conn.execute("""
    SELECT second, COUNT(DISTINCT device) as dev_cnt
    FROM iostat_samples WHERE task_id=1086 AND second BETWEEN 16 AND 30
    GROUP BY second ORDER BY second
""").fetchall()
print("\n=== device count per second (sec 16~30) ===")
for r in rows:
    d = dict(r)
    print("  sec={}: {} devices".format(d["second"], d["dev_cnt"]))

# 看所有秒的设备数分布
rows = conn.execute("""
    SELECT dev_cnt, COUNT(*) as sec_cnt FROM (
        SELECT second, COUNT(DISTINCT device) as dev_cnt
        FROM iostat_samples WHERE task_id=1086
        GROUP BY second
    ) t GROUP BY dev_cnt
""").fetchall()
print("\n=== device count distribution ===")
for r in rows:
    d = dict(r)
    print("  {} devices: {} seconds".format(d["dev_cnt"], d["sec_cnt"]))
