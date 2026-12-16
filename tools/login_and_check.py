import sys
sys.path.insert(0, "/app")
from services.task_engine.orchestrator import TaskEngine
from services.ssh.service import SSHService
import time

# 用 TaskEngine._build_ssh 建立连接（含跳板机）
ssh = TaskEngine._build_ssh({"host":"26.209.92.43","username":"root","password":"Block@123","node_id":159})
print("SSH connected")

# 1. 检查 iostat 是否可用
rc, out = ssh.run_command("which iostat 2>/dev/null; iostat -V 2>&1 | head -n 1", timeout=10)
print(f"iostat check: rc={rc}, out={out[:100]}")

# 2. 检查 /tmp/fio_platform/task_1129/ 目录
rc, out = ssh.run_command("ls -la /tmp/fio_platform/task_1129/ 2>/dev/null; echo '---'; ls -la /tmp/fio_platform/task_1129/iostat.log 2>/dev/null", timeout=10)
print(f"task dir: {out[:300]}")

# 3. 手动启动 iostat 后台进程
rc, out = ssh.run_command("mkdir -p /tmp/fio_platform/task_1129 && nohup iostat -x -y -d sdb sdc 1 > /tmp/fio_platform/task_1129/iostat.log 2>/dev/null &", timeout=10)
print(f"iostat start: rc={rc}")

# 4. 等 3 秒检查文件
time.sleep(3)
rc, out = ssh.run_command("ls -la /tmp/fio_platform/task_1129/iostat.log 2>/dev/null; wc -l /tmp/fio_platform/task_1129/iostat.log 2>/dev/null; head -n 5 /tmp/fio_platform/task_1129/iostat.log 2>/dev/null", timeout=10)
print(f"iostat.log after 3s: {out[:500]}")

# 5. 检查 iostat 进程
rc, out = ssh.run_command("ps -ef | grep iostat | grep -v grep", timeout=10)
print(f"iostat processes: {out[:200]}")

ssh.close()
