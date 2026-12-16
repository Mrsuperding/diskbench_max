import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
import json

conn = get_db_connection()

# 查看 raw_json 看实际 iostat 列名
rows = conn.execute("""
    SELECT second, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, raw_json
    FROM iostat_samples WHERE task_id=1066 AND r_bw_kbs > 0
    ORDER BY second LIMIT 5
""").fetchall()

print("=== iostat raw_json (with non-zero BW) ===")
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    raw = json.loads(d.get("raw_json") or "{}")
    print("sec={}, dev={}, tps={}, r_iops={}, w_iops={}, r_bw={}, w_bw={}".format(
        d.get("second"), d.get("device"), d.get("tps"),
        d.get("r_iops"), d.get("w_iops"),
        d.get("r_bw_kbs"), d.get("w_bw_kbs")))
    print("  raw columns: {}".format(list(raw.keys())))
    print("  raw values: {}".format(raw))
    print()

# 也看一条 tps=0 的
rows2 = conn.execute("""
    SELECT second, device, tps, r_iops, w_iops, r_bw_kbs, w_bw_kbs, raw_json
    FROM iostat_samples WHERE task_id=1066 AND second <= 5
    ORDER BY second, device LIMIT 10
""").fetchall()

print("=== First few samples (all zero) ===")
for r in rows2:
    d = dict(r) if isinstance(r, dict) else {}
    raw = json.loads(d.get("raw_json") or "{}")
    print("sec={}, dev={}, tps={}, r_iops={}, w_iops={}, r_bw={}, w_bw={}".format(
        d.get("second"), d.get("device"), d.get("tps"),
        d.get("r_iops"), d.get("w_iops"),
        d.get("r_bw_kbs"), d.get("w_bw_kbs")))
    print("  raw columns: {}".format(list(raw.keys())))
    print("  raw values: {}".format(raw))
