import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
from services.task_engine.orchestrator import TaskEngine
import time

conn = get_db_connection()
row = conn.execute("SELECT * FROM nodes WHERE id = 159").fetchone()
node = dict(row)
conn.close()

ssh = TaskEngine._build_ssh(node)
print("SSH connected")

# 用 exec_command 启动 iostat
cmd = "nohup iostat -x -y -d sdb 1 > /tmp/fio_platform/task_1131/iostat.log 2>/dev/null &"
rc, out = ssh.exec_command(cmd, timeout=15)
print(f"exec_command rc={rc}, out={repr(out[:100])}")

# 等 3 秒
time.sleep(3)

# 检查文件
rc, out = ssh.exec_command("ls -la /tmp/fio_platform/task_1131/iostat.log 2>/dev/null; wc -l /tmp/fio_platform/task_1131/iostat.log 2>/dev/null", timeout=10)
print(f"iostat.log: {out[:300]}")

# 检查进程
rc, out = ssh.exec_command("ps -ef | grep iostat | grep -v grep", timeout=10)
print(f"processes: {out[:200]}")

ssh.close()
