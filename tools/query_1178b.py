import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 1. tasks 表 baseline 列
cols = conn.execute("DESCRIBE tasks").fetchall()
bcols = [dict(c)["Field"] for c in cols if "baseline" in dict(c)["Field"].lower() or "compare" in dict(c)["Field"].lower()]
print("tasks baseline cols:", bcols)

# 2. sub_tasks 表 baseline 列
cols = conn.execute("DESCRIBE sub_tasks").fetchall()
bcols = [dict(c)["Field"] for c in cols if "baseline" in dict(c)["Field"].lower() or "compare" in dict(c)["Field"].lower()]
print("sub_tasks baseline cols:", bcols)

# 3. baseline_perf_data 中 SSD 三副本的数据
rows = conn.execute("SELECT bp.env_id, be.env_name, bp.sheet_name, COUNT(*) as cnt FROM baseline_perf_data bp JOIN baseline_environments be ON be.id=bp.env_id WHERE be.env_name LIKE '%SSD%' OR be.env_name LIKE '%ssd%' GROUP BY bp.env_id, be.env_name, bp.sheet_name ORDER BY bp.env_id").fetchall()
print("\nbaseline_perf_data (SSD):")
for r in rows:
    d = dict(r)
    print("  env_id={} ({}), sheet={}: {} rows".format(d["env_id"], d["env_name"], d["sheet_name"], d["cnt"]))
if not rows:
    print("  (no data)")

# 4. 看 env_name 含 SSD 的环境
rows = conn.execute("SELECT id, env_name, version_id FROM baseline_environments WHERE env_name LIKE '%SSD%' OR env_name LIKE '%ssd%'").fetchall()
print("\nSSD environments:")
for r in rows:
    d = dict(r)
    print("  id={}, env_name={}, version_id={}".format(d["id"], d["env_name"], d["version_id"]))

# 5. 看 env_name 含 三副本 的环境
rows = conn.execute("SELECT id, env_name, version_id FROM baseline_environments WHERE env_name LIKE '%三副本%'").fetchall()
print("\n三副本 environments:")
for r in rows:
    d = dict(r)
    print("  id={}, env_name={}, version_id={}".format(d["id"], d["env_name"], d["version_id"]))

# 6. 看 baseline_perf_data 中 env_id=924 的数据
rows = conn.execute("SELECT sheet_name, perf_level, COUNT(*) as cnt FROM baseline_perf_data WHERE env_id=924 GROUP BY sheet_name, perf_level").fetchall()
print("\nbaseline_perf_data env_id=924:")
for r in rows:
    d = dict(r)
    print("  sheet={}, level={}: {} rows".format(d["sheet_name"], d["perf_level"], d["cnt"]))
