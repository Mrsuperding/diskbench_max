import sys
sys.path.insert(0, "/app")
from services.task_engine.fio_command import build_runner_script
r = build_runner_script(
    "/tmp/fio", "/tmp/job.fio", "/tmp/sub", True,
    "/tmp/done", "/tmp/rc", "/tmp/log", "/tmp/int",
    "/tmp/json", "/tmp/err", "/tmp/status", "/tmp/pid",
    iostat_devices=["sdb", "sdc"], iostat_log="/tmp/iostat.log"
)
print(r[:800])
