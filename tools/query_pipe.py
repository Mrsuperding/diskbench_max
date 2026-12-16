import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 先看表结构
cols = conn.execute("DESCRIBE pipeline_node_runs").fetchall()
col_names = [dict(c)["Field"] for c in cols]
print("pipeline_node_runs columns:", col_names)

# 用正确的列名查询
rows = conn.execute("SELECT * FROM pipeline_node_runs WHERE run_id=254 ORDER BY id").fetchall()
print("\n=== pipeline_node_runs for run 254 ===")
for r in rows:
    d = dict(r)
    print("  ", d)

# 看 pipeline 341 的定义
rows = conn.execute("SELECT id, name, definition FROM pipelines WHERE id=341").fetchall()
for r in rows:
    d = dict(r)
    print("\n=== pipeline 341 ===")
    print("  name:", d["name"])
    import json
    defn = d.get("definition")
    if defn:
        if isinstance(defn, str):
            defn = json.loads(defn)
        nodes = defn.get("nodes", [])
        for n in nodes:
            print("  node: id={}, name={}, failure_strategy={}".format(
                n.get("id"), n.get("name"), n.get("failure_strategy", "(not set)")))
