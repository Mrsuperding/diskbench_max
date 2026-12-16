import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 1. latency_samples 概况
print("=== latency_samples for task 1067 ===")
rows = conn.execute("""
    SELECT task_node_id, COUNT(*) as cnt,
           MIN(second) as min_sec, MAX(second) as max_sec,
           MIN(iops) as min_iops, MAX(iops) as max_iops,
           AVG(iops) as avg_iops,
           MIN(bw) as min_bw, MAX(bw) as max_bw, AVG(bw) as avg_bw,
           MIN(lat_avg) as min_lat, MAX(lat_avg) as max_lat
    FROM latency_samples WHERE task_id=1067
    GROUP BY task_node_id
""").fetchall()
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    print("  node={}: count={}, sec={}~{}, iops=[{:.0f}~{:.0f}] avg={:.0f}, bw=[{:.0f}~{:.0f}] avg={:.0f}, lat=[{:.1f}~{:.1f}]".format(
        d.get("task_node_id"), d.get("cnt"), d.get("min_sec"), d.get("max_sec"),
        d.get("min_iops") or 0, d.get("max_iops") or 0, d.get("avg_iops") or 0,
        d.get("min_bw") or 0, d.get("max_bw") or 0, d.get("avg_bw") or 0,
        d.get("min_lat") or 0, d.get("max_lat") or 0))

# 2. iostat_samples 概况
print("\n=== iostat_samples for task 1067 ===")
rows = conn.execute("""
    SELECT task_node_id, device, COUNT(*) as cnt,
           MIN(second) as min_sec, MAX(second) as max_sec,
           SUM(CASE WHEN is_valid=1 THEN 1 ELSE 0 END) as valid_cnt,
           SUM(CASE WHEN is_valid=0 OR is_valid IS NULL THEN 1 ELSE 0 END) as invalid_cnt,
           MIN(tps) as min_tps, MAX(tps) as max_tps, AVG(tps) as avg_tps,
           MIN(r_iops) as min_ri, MAX(r_iops) as max_ri,
           MIN(r_bw_kbs) as min_rbw, MAX(r_bw_kbs) as max_rbw
    FROM iostat_samples WHERE task_id=1067
    GROUP BY task_node_id, device
""").fetchall()
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    print("  node={}, dev={}: count={}, valid={}, invalid={}, sec={}~{}".format(
        d.get("task_node_id"), d.get("device"), d.get("cnt"),
        d.get("valid_cnt"), d.get("invalid_cnt"),
        d.get("min_sec"), d.get("max_sec")))
    print("    tps=[{:.0f}~{:.0f}] avg={:.0f}, r_iops=[{:.0f}~{:.0f}], r_bw=[{:.0f}~{:.0f}]".format(
        d.get("min_tps") or 0, d.get("max_tps") or 0, d.get("avg_tps") or 0,
        d.get("min_ri") or 0, d.get("max_ri") or 0,
        d.get("min_rbw") or 0, d.get("max_rbw") or 0))

# 3. 逐秒对比 latency vs iostat（前 30 秒）
print("\n=== Per-second comparison (first 30s) ===")
for sec in range(0, 30):
    lat_rows = conn.execute("""
        SELECT task_node_id, iops, bw FROM latency_samples
        WHERE task_id=1067 AND second={} ORDER BY task_node_id
    """.format(sec)).fetchall()
    io_rows = conn.execute("""
        SELECT task_node_id, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, is_valid
        FROM iostat_samples
        WHERE task_id=1067 AND second={} ORDER BY task_node_id, device
    """.format(sec)).fetchall()

    lat_str = ", ".join(["{}:iops={:.0f},bw={:.0f}".format(
        dict(r).get("task_node_id"), dict(r).get("iops") or 0, dict(r).get("bw") or 0) for r in lat_rows])
    io_str = ", ".join(["{}:{}:tps={:.0f},r_iops={:.0f},w_iops={:.0f},r_bw={:.0f},v={}".format(
        dict(r).get("task_node_id"), dict(r).get("device"),
        dict(r).get("tps") or 0, dict(r).get("r_iops") or 0, dict(r).get("w_iops") or 0,
        dict(r).get("r_bw_kbs") or 0, dict(r).get("is_valid")) for r in io_rows])
    print("  sec={:3d}: LAT[{}] IOSTAT[{}]".format(sec, lat_str, io_str))

# 4. 找 BW 突变点
print("\n=== BW jump points (latency_samples) ===")
rows = conn.execute("""
    SELECT second, task_node_id, iops, bw, lat_avg, timestamp
    FROM latency_samples WHERE task_id=1067
    ORDER BY task_node_id, second
""").fetchall()
prev_bw = {}
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    tnid = d.get("task_node_id")
    bw = d.get("bw") or 0
    sec = d.get("second")
    if tnid in prev_bw and abs(bw - prev_bw[tnid]) > 200:
        print("  *** JUMP: node={}, sec={}, bw={:.0f}, prev_bw={:.0f}, delta={:.0f}".format(
            tnid, sec, bw, prev_bw[tnid], bw - prev_bw[tnid]))
    prev_bw[tnid] = bw

# 5. 找 iostat 中 tps=0 但 r_bw>0 的行
print("\n=== iostat rows: tps=0 but r_bw>0 (bug check) ===")
rows = conn.execute("""
    SELECT second, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, is_valid
    FROM iostat_samples WHERE task_id=1067 AND tps=0 AND r_bw_kbs > 0
    LIMIT 5
""").fetchall()
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    print("  sec={}, dev={}, tps={}, r_iops={}, w_iops={}, r_bw={}, is_valid={}".format(
        d.get("second"), d.get("device"), d.get("tps"),
        d.get("r_iops"), d.get("w_iops"), d.get("r_bw_kbs"), d.get("is_valid")))
if not rows:
    print("  (none - tps bug fixed)")
