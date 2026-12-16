import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看 pipeline 342 的节点定义
rows = conn.execute("SELECT id, pipeline_id, name, failure_strategy FROM pipeline_nodes WHERE pipeline_id=342 ORDER BY id").fetchall()
print("=== pipeline_nodes for pipeline 342 ===")
for r in rows:
    d = dict(r)
    print("  id={}, name={}, failure_strategy={}".format(d["id"], d["name"], d["failure_strategy"]))

# 看最近的 run
rows = conn.execute("SELECT id, pipeline_id, status, started_at FROM pipeline_runs WHERE pipeline_id=342 ORDER BY id DESC LIMIT 3").fetchall()
print("\n=== pipeline_runs for pipeline 342 ===")
for r in rows:
    d = dict(r)
    print("  run_id={}, status={}, started={}".format(d["id"], d["status"], d["started_at"]))
    # 看节点状态
    rows2 = conn.execute("SELECT id, node_id, status, error_msg FROM pipeline_node_runs WHERE run_id={} ORDER BY id".format(d["id"])).fetchall()
    for r2 in rows2:
        d2 = dict(r2)
        print("    node_run id={}, node_id={}, status={}, error={}".format(
            d2["id"], d2["node_id"], d2["status"], str(d2.get("error_msg",""))[:100]))
