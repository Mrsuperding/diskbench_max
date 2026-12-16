import sys
sys.path.insert(0, "/app")
from services.task_engine.orchestrator import TaskEngine
ssh = TaskEngine._build_ssh({"host":"26.209.92.43","username":"root","password":"Block@123","node_id":159})
# 测试 iostat 是否可用
rc, out = ssh.run_command("which iostat 2>/dev/null; iostat -V 2>&1 | head -n 1; echo '---'; ls -la /tmp/fio_platform/task_1113/iostat.log 2>/dev/null; echo '---'; cat /tmp/fio_platform/task_1113/subtask_*/runner.log 2>/dev/null | head -n 10")
print(out)
ssh.close()
