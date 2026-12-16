import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看 pipeline_nodes 表
cols = conn.execute("DESCRIBE pipeline_nodes").fetchall()
col_names = [dict(c)["Field"] for c in cols]
print("pipeline_nodes columns:", col_names)

rows = conn.execute("SELECT * FROM pipeline_nodes WHERE pipeline_id=341 ORDER BY id").fetchall()
print("\n=== pipeline_nodes for pipeline 341 ===")
for r in rows:
    d = dict(r)
    print("  ", d)
