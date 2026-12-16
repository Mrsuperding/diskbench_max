import sys
sys.path.insert(0, "/app")
from services.monitoring.iostat_collector import IostatCollector
import time

# 用 db_writer 收集数据而不是写数据库
collected = []
def test_writer(row):
    collected.append(row)

collector = IostatCollector(
    task_id=999,
    node_info={"host": "26.209.92.43", "username": "root", "password": "Block@123", "node_id": 159},
    target_devices=["sdb", "sdc"],
    db_writer=test_writer,
    default_task_node_id=999
)

collector.start()
print("Started, waiting 10s...")
time.sleep(10)
collector.stop()

print("Collected {} samples".format(len(collected)))
for r in collected[:5]:
    print("  sec={}, dev={}, tps={}, r_bw={}".format(
        r["second"], r["device"], r["tps"], r["r_bw_kbs"]))
