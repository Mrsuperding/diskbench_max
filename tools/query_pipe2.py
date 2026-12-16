import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看 pipelines 表结构
cols = conn.execute("DESCRIBE pipelines").fetchall()
col_names = [dict(c)["Field"] for c in cols]
print("pipelines columns:", col_names)

# 看 pipeline 341
rows = conn.execute("SELECT * FROM pipelines WHERE id=341").fetchall()
for r in rows:
    d = dict(r)
    for k, v in d.items():
        if v and len(str(v)) > 200:
            print("  {}: {}...".format(k, str(v)[:200]))
        else:
            print("  {}: {}".format(k, v))
