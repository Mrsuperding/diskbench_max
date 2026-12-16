import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection

conn = get_db_connection()

# 看 task_nodes 表中 task 1178 的时延字段
rows = conn.execute("""
    SELECT id, fio_bs, fio_rw, fio_iodepth, iops, bw,
           lat_avg, lat_99, lat_999, lat_9999, lat_max,
           read_lat, write_lat
    FROM task_nodes
    WHERE task_id=1178 AND status='completed' AND scenario_id != 0
    LIMIT 5
""").fetchall()
print("=== task_nodes 时延字段 ===")
for r in rows:
    d = dict(r)
    print("  id={}, bs={}, rw={}, depth={}".format(d["id"], d["fio_bs"], d["fio_rw"], d["fio_iodepth"]))
    print("    iops={}, bw={}".format(d["iops"], d["bw"]))
    print("    lat_avg={}, lat_99={}, lat_999={}, lat_9999={}, lat_max={}".format(
        d["lat_avg"], d["lat_99"], d["lat_999"], d["lat_9999"], d["lat_max"]))
    print("    read_lat={}, write_lat={}".format(d["read_lat"], d["write_lat"]))
    print()

# 看 FIO JSON 中的原始时延数据
rows2 = conn.execute("""
    SELECT id, fio_bs, fio_rw, fio_iodepth, fio_version, parser_version
    FROM task_nodes
    WHERE task_id=1178 AND status='completed' AND scenario_id != 0
    LIMIT 1
""").fetchall()
for r in rows2:
    d = dict(r)
    print("=== 采集信息 ===")
    print("  fio_version={}, parser_version={}".format(d["fio_version"], d["parser_version"]))
