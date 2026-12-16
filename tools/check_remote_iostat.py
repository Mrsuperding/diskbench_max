import sys
sys.path.insert(0, "/app")
from services.task_engine.orchestrator import TaskEngine
ssh = TaskEngine._build_ssh({"host":"26.209.92.43","username":"root","password":"Block@123","node_id":159})
rc, out = ssh.run_command("cat /tmp/fio_platform/task_1108/subtask_98950/runner.log 2>/dev/null")
print("=== runner.log ===")
print(out[:1000])
rc2, out2 = ssh.run_command("ls -la /tmp/fio_platform/task_1108/iostat.log 2>/dev/null; wc -l /tmp/fio_platform/task_1108/iostat.log 2>/dev/null")
print("=== iostat.log ===")
print(out2)
rc3, out3 = ssh.run_command("ps -ef | grep iostat | grep -v grep")
print("=== iostat processes ===")
print(out3)
ssh.close()
