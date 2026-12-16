import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# latency_samples
rows = conn.execute("SELECT second, iops, bw, lat_avg, lat_p99, lat_max, timestamp FROM latency_samples WHERE task_id=1065 ORDER BY second LIMIT 50").fetchall()
print("latency_samples: {} rows".format(len(rows)))
for r in rows:
    d = dict(r) if isinstance(r, dict) else {}
    print("  sec={}, iops={}, bw={}, lat_avg={}, p99={}, max={}, ts={}".format(
        d.get("second"), d.get("iops"), d.get("bw"), d.get("lat_avg"),
        d.get("lat_p99"), d.get("lat_max"), d.get("timestamp")))

# iostat_samples
rows2 = conn.execute("SELECT second, r_iops, w_iops, r_kb, w_kb, svctm, await, util FROM iostat_samples WHERE task_id=1065 ORDER BY second LIMIT 50").fetchall()
print("\niostat_samples: {} rows".format(len(rows2)))
for r in rows2:
    d = dict(r) if isinstance(r, dict) else {}
    print("  sec={}, r_iops={}, w_iops={}, r_kb={}, w_kb={}, await={}, util={}".format(
        d.get("second"), d.get("r_iops"), d.get("w_iops"), d.get("r_kb"),
        d.get("w_kb"), d.get("await"), d.get("util")))
