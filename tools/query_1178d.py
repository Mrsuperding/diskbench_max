import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 task_nodes 中 1024k write 128D 的行
rows = conn.execute("""
    SELECT id, node_id, devices, fio_bs, fio_rw, fio_iodepth, status
    FROM task_nodes
    WHERE task_id=1178 AND fio_bs='1024k' AND fio_rw='write' AND fio_iodepth=128 AND status='completed'
    ORDER BY id
""").fetchall()
print("task_nodes (1024k write 128D):")
nodes = set()
devices = set()
for r in rows:
    d = dict(r)
    nodes.add(d["node_id"])
    dev_str = d.get("devices") or ""
    for dev in dev_str.split(","):
        dev = dev.strip().replace("/dev/", "")
        if dev:
            devices.add("{}:{}".format(d["node_id"], dev))
    print("  id={}, node={}, devices={}".format(d["id"], d["node_id"], d["devices"]))

print("\nVM count: {}, VOL count: {}".format(len(nodes), len(devices)))
print("nodes:", nodes)
print("devices:", sorted(devices))
