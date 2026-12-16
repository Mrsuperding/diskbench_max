import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
from services.task_engine.orchestrator import TaskEngine
import time

# 从数据库获取节点 159 的完整信息
conn = get_db_connection()
row = conn.execute("SELECT * FROM nodes WHERE id = 159").fetchone()
node = dict(row)
conn.close()

# 构建 SSH 连接
ssh = TaskEngine._build_ssh(node)
print("SSH connected")

# 用 exec_command (invoke_shell) 启动 iostat，不用 run_command
# exec_command 通过 invoke_shell 发送命令，不消耗新的 channel
cmd = "mkdir -p /tmp/fio_platform/task_1129 && nohup iostat -x -y -d sdb sdc 1 > /tmp/fio_platform/task_1129/iostat.log 2>/dev/null &"
try:
    rc, out = ssh.exec_command(cmd, timeout=15)
    print(f"exec_command iostat start: rc={rc}, out={out[:100]}")
except Exception as e:
    print(f"exec_command failed: {e}")

# 等 3 秒检查文件
time.sleep(3)
try:
    rc, out = ssh.exec_command("ls -la /tmp/fio_platform/task_1129/iostat.log 2>/dev/null; wc -l /tmp/fio_platform/task_1129/iostat.log 2>/dev/null; head -n 5 /tmp/fio_platform/task_1129/iostat.log 2>/dev/null", timeout=10)
    print(f"iostat.log after 3s: {out[:500]}")
except Exception as e:
    print(f"check failed: {e}")

# 检查进程
try:
    rc, out = ssh.exec_command("ps -ef | grep iostat | grep -v grep", timeout=10)
    print(f"iostat processes: {out[:200]}")
except Exception as e:
    print(f"ps failed: {e}")

ssh.close()
