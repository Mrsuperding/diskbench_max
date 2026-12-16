import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
conn = get_db_connection()

# 看使用 jump_host_id=8 的节点
rows = conn.execute("SELECT id, name, host, jump_host_id, username FROM nodes WHERE jump_host_id=8 ORDER BY id").fetchall()
print("=== Nodes using jumphost 8 (host.docker.internal:2222) ===")
for r in rows:
    d = dict(r)
    print("  id={}, name={}, host={}, jump_host_id={}".format(d["id"], d["name"], d["host"], d["jump_host_id"]))

# 看 jumphost 8 的配置
rows = conn.execute("SELECT id, name, host, port, username FROM jump_hosts WHERE id=8").fetchall()
print("\n=== Jumphost 8 ===")
for r in rows:
    d = dict(r)
    print("  id={}, name={}, host={}, port={}, username={}".format(d["id"], d["name"], d["host"], d["port"], d["username"]))
