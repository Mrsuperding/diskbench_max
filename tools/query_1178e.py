import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 devices 为空的行的 device_id
rows = conn.execute("""
    SELECT id, node_id, devices, device_id, fio_bs, fio_rw, fio_iodepth
    FROM task_nodes
    WHERE task_id=1178 AND fio_bs='1024k' AND fio_rw='write' AND fio_iodepth=128
      AND (devices IS NULL OR devices = '')
    ORDER BY id
""").fetchall()
print("task_nodes with empty devices:")
for r in rows:
    d = dict(r)
    print("  id={}, node={}, devices={}, device_id={}".format(d["id"], d["node_id"], d["devices"], d["device_id"]))

# 看 node_devices 表中 node 68 的设备
rows2 = conn.execute("""
    SELECT id, node_id, device_name, device_path
    FROM node_devices
    WHERE node_id=68
    ORDER BY id
""").fetchall()
print("\nnode_devices (node 68):")
for r in rows2:
    d = dict(r)
    print("  id={}, device_name={}, device_path={}".format(d["id"], d["device_name"], d["device_path"]))

# 看 device_id 对应的设备路径
rows3 = conn.execute("""
    SELECT tn.id, tn.node_id, tn.devices, tn.device_id, nd.device_path
    FROM task_nodes tn
    LEFT JOIN node_devices nd ON nd.id = tn.device_id
    WHERE tn.task_id=1178 AND tn.fio_bs='1024k' AND tn.fio_rw='write' AND tn.fio_iodepth=128
    ORDER BY tn.id
""").fetchall()
print("\ntask_nodes with device_path:")
nodes = set()
devices = set()
for r in rows3:
    d = dict(r)
    nodes.add(d["node_id"])
    # 用 devices 字段或 device_path
    dev_str = d.get("devices") or ""
    if not dev_str and d.get("device_path"):
        dev_str = d["device_path"]
    for dev in dev_str.split(","):
        dev = dev.strip().replace("/dev/", "")
        if dev:
            devices.add("{}:{}".format(d["node_id"], dev))
    print("  id={}, node={}, devices={}, device_id={}, device_path={}".format(
        d["id"], d["node_id"], d["devices"], d["device_id"], d.get("device_path")))

print("\nVM count: {}, VOL count: {}".format(len(nodes), len(devices)))
