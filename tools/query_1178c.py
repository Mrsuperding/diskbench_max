import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 sub_tasks 表中 task 1178 的 1024k write 128D 的子任务
rows = conn.execute("""
    SELECT id, node_id, device, fio_bs, fio_rw, fio_iodepth, rwmixread, status
    FROM sub_tasks
    WHERE task_id=1178 AND fio_bs='1024k' AND fio_rw='write' AND fio_iodepth=128
    ORDER BY id
""").fetchall()
print("sub_tasks (1024k write 128D):")
nodes = set()
devices = set()
for r in rows:
    d = dict(r)
    nodes.add(d["node_id"])
    dev = (d["device"] or "").replace("/dev/", "")
    if dev:
        devices.add("{}:{}".format(d["node_id"], dev))
    print("  id={}, node={}, dev={}, status={}".format(d["id"], d["node_id"], d["device"], d["status"]))

print("\nVM count: {}, VOL count: {}".format(len(nodes), len(devices)))

# 看 SubTaskModel.get_by_task_id 返回的数据
rows2 = conn.execute("""
    SELECT COUNT(*) as cnt, COUNT(DISTINCT node_id) as nodes, COUNT(DISTINCT CONCAT(node_id, ':', device)) as vols
    FROM sub_tasks WHERE task_id=1178 AND status='completed'
""").fetchall()
for r in rows2:
    d = dict(r)
    print("\nAll completed sub_tasks: count={}, nodes={}, vols={}".format(d["cnt"], d["nodes"], d["vols"]))
