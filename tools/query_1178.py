import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 所有基线环境（只看 id 和 env_name）
rows = conn.execute("SELECT id, env_name, version_id FROM baseline_environments ORDER BY id").fetchall()
print("=== baseline_environments ===")
for r in rows:
    d = dict(r)
    print("  id={}, env_name={}, version_id={}".format(d["id"], d["env_name"], d["version_id"]))

# tasks 表 baseline 列
cols = conn.execute("DESCRIBE tasks").fetchall()
baseline_cols = [dict(c)["Field"] for c in cols if "baseline" in dict(c)["Field"].lower() or "compare" in dict(c)["Field"].lower()]
print("\n=== tasks baseline columns ===")
print("  ", baseline_cols)

# sub_tasks 表 baseline 列
cols = conn.execute("DESCRIBE sub_tasks").fetchall()
baseline_cols = [dict(c)["Field"] for c in cols if "baseline" in dict(c)["Field"].lower() or "compare" in dict(c)["Field"].lower()]
print("\n=== sub_tasks baseline columns ===")
print("  ", baseline_cols)

# sub_tasks 中 task 1178 的数据
rows = conn.execute("SELECT id, scenario_name, fio_bs, fio_rw, iops, bw, lat_avg FROM sub_tasks WHERE task_id=1178 LIMIT 5").fetchall()
print("\n=== sub_tasks sample ===")
for r in rows:
    d = dict(r)
    print("  id={}, scen={}, bs={}, rw={}, iops={}, bw={}, lat={}".format(
        d["id"], d["scenario_name"], d["fio_bs"], d["fio_rw"], d["iops"], d["bw"], d["lat_avg"]))

# baseline_perf_data 分布
rows = conn.execute("SELECT env_id, sheet_name, COUNT(*) as cnt FROM baseline_perf_data GROUP BY env_id, sheet_name ORDER BY env_id LIMIT 20").fetchall()
print("\n=== baseline_perf_data distribution (first 20) ===")
for r in rows:
    d = dict(r)
    env_row = conn.execute("SELECT env_name FROM baseline_environments WHERE id={}".format(d["env_id"])).fetchone()
    env_name = dict(env_row)["env_name"] if env_row else "unknown"
    print("  env_id={} ({}), sheet={}: {} rows".format(d["env_id"], env_name, d["sheet_name"], d["cnt"]))

# 看 baseline_perf_data 中 SSD 三副本的数据
rows = conn.execute("SELECT bp.env_id, be.env_name, bp.sheet_name, bp.test_case, bp.iops, bp.bw_mbs FROM baseline_perf_data bp JOIN baseline_environments be ON be.id=bp.env_id WHERE be.env_name LIKE '%SSD%' OR be.env_name LIKE '%ssd%' OR be.env_name LIKE '%三副本%' LIMIT 10").fetchall()
print("\n=== baseline_perf_data (SSD/三副本) ===")
for r in rows:
    d = dict(r)
    print("  env={} ({}), sheet={}, tc={}, iops={}, bw={}".format(
        d["env_id"], d["env_name"], d["sheet_name"], d["test_case"][:40], d["iops"], d["bw_mbs"]))
if not rows:
    print("  (no data)")
