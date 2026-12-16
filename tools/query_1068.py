import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 1. iostat_samples 设备映射检查
print("=== iostat_samples task_node_id distribution ===")
rows = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt,
           MIN(second) as min_sec, MAX(second) as max_sec,
           MIN(tps) as min_tps, MAX(tps) as max_tps, AVG(tps) as avg_tps,
           MIN(r_bw_kbs) as min_rbw, MAX(r_bw_kbs) as max_rbw
    FROM iostat_samples WHERE task_id=1068
    GROUP BY task_node_id, device ORDER BY device, task_node_id
""").fetchall()
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    print("  node={}, dev={}: count={}, sec={}~{}, tps=[{:.0f}~{:.0f}] avg={:.0f}, r_bw=[{:.0f}~{:.0f}]".format(
        d.get("task_node_id"), d.get("device"), d.get("cnt"),
        d.get("min_sec"), d.get("max_sec"),
        d.get("min_tps") or 0, d.get("max_tps") or 0, d.get("avg_tps") or 0,
        d.get("min_rbw") or 0, d.get("max_rbw") or 0))

# 2. latency_samples 概况
print("\n=== latency_samples ===")
rows = conn.execute("""
    SELECT task_node_id, COUNT(*) as cnt,
           MIN(second) as min_sec, MAX(second) as max_sec,
           MIN(iops) as min_iops, MAX(iops) as max_iops, AVG(iops) as avg_iops,
           MIN(bw) as min_bw, MAX(bw) as max_bw, AVG(bw) as avg_bw
    FROM latency_samples WHERE task_id=1068
    GROUP BY task_node_id
""").fetchall()
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    print("  node={}: count={}, sec={}~{}, iops=[{:.0f}~{:.0f}] avg={:.0f}, bw=[{:.0f}~{:.0f}] avg={:.0f}".format(
        d.get("task_node_id"), d.get("cnt"), d.get("min_sec"), d.get("max_sec"),
        d.get("min_iops") or 0, d.get("max_iops") or 0, d.get("avg_iops") or 0,
        d.get("min_bw") or 0, d.get("max_bw") or 0, d.get("avg_bw") or 0))

# 3. BW 突变点检测
print("\n=== BW jump points (latency_samples) ===")
rows = conn.execute("""
    SELECT second, task_node_id, iops, bw, lat_avg, timestamp
    FROM latency_samples WHERE task_id=1068
    ORDER BY task_node_id, second
""").fetchall()
prev_bw = {}
jumps = 0
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    tnid = d.get("task_node_id")
    bw = d.get("bw") or 0
    sec = d.get("second")
    if tnid in prev_bw and abs(bw - prev_bw[tnid]) > 200:
        print("  *** JUMP: node={}, sec={}, bw={:.0f}, prev={:.0f}, delta={:.0f}".format(
            tnid, sec, bw, prev_bw[tnid], bw - prev_bw[tnid]))
        jumps += 1
    prev_bw[tnid] = bw
if jumps == 0:
    print("  (no jumps > 200 - CLEAN)")

# 4. iostat gap 检测
print("\n=== iostat gap detection ===")
rows = conn.execute("""
    SELECT DISTINCT second FROM iostat_samples WHERE task_id=1068
    ORDER BY second
""").fetchall()
secs = [dict(r).get("second") for r in rows] if rows else []
gaps = []
for i in range(1, len(secs)):
    if secs[i] - secs[i-1] > 1:
        gaps.append((secs[i-1], secs[i]))
if gaps:
    print("  Found {} gaps:".format(len(gaps)))
    for prev, curr in gaps[:10]:
        print("    sec={} -> sec={} (gap={}s)".format(prev, curr, curr - prev - 1))
else:
    print("  (no gaps - CONTINUOUS)")

# 5. 逐秒对比前 20 秒
print("\n=== Per-second comparison (first 20s with data) ===")
for sec in sorted(set(secs))[:20]:
    lat_rows = conn.execute("""
        SELECT task_node_id, iops, bw FROM latency_samples
        WHERE task_id=1068 AND second={} ORDER BY task_node_id
    """.format(sec)).fetchall()
    io_rows = conn.execute("""
        SELECT task_node_id, device, tps, r_iops, w_iops, r_bw_kbs, is_valid
        FROM iostat_samples
        WHERE task_id=1068 AND second={} ORDER BY task_node_id, device
    """.format(sec)).fetchall()
    lat_str = ", ".join(["{}:iops={:.0f},bw={:.0f}".format(
        dict(r).get("task_node_id"), dict(r).get("iops") or 0, dict(r).get("bw") or 0) for r in lat_rows])
    io_str = ", ".join(["{}:{}:tps={:.0f},r_bw={:.0f},v={}".format(
        dict(r).get("task_node_id"), dict(r).get("device"),
        dict(r).get("tps") or 0, dict(r).get("r_bw_kbs") or 0, dict(r).get("is_valid")) for r in io_rows])
    print("  sec={:3d}: LAT[{}] IOSTAT[{}]".format(sec, lat_str, io_str))
