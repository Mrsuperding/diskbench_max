import sys
sys.path.insert(0, "/app")
from services.task_engine.orchestrator import TaskEngine

ssh = TaskEngine._build_ssh({"host": "26.209.99.10", "username": "root", "password": "Block@123", "node_id": 85})
rc, out = ssh.run_command("ls -la /tmp/fio_platform/task_1069/subtask_98819/ 2>/dev/null | head -25")
print("=== subtask_98819 dir ===")
print(out)

rc, out = ssh.run_command("wc -l /tmp/fio_platform/task_1069/subtask_98819/fio_log_iops.1.log 2>/dev/null; head -5 /tmp/fio_platform/task_1069/subtask_98819/fio_log_iops.1.log 2>/dev/null")
print("=== iops.1.log ===")
print(out)

rc, out = ssh.run_command("wc -l /tmp/fio_platform/task_1069/subtask_98819/fio_log_bw.1.log 2>/dev/null; head -5 /tmp/fio_platform/task_1069/subtask_98819/fio_log_bw.1.log 2>/dev/null")
print("=== bw.1.log ===")
print(out)

rc, out = ssh.run_command("wc -l /tmp/fio_platform/task_1069/subtask_98819/fio_log_clat.1.log 2>/dev/null; head -5 /tmp/fio_platform/task_1069/subtask_98819/fio_log_clat.1.log 2>/dev/null")
print("=== clat.1.log ===")
print(out)

# 也看 status_interval.log
rc, out = ssh.run_command("wc -l /tmp/fio_platform/task_1069/subtask_98819/status_interval.log 2>/dev/null; tail -3 /tmp/fio_platform/task_1069/subtask_98819/status_interval.log 2>/dev/null | head -3")
print("=== status_interval.log ===")
print(out[:500])

ssh.close()
