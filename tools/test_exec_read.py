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

# 1. 启动 iostat
rc, out = ssh.exec_command("nohup setsid iostat -x -y -d sdb 1 > /tmp/test_iostat.log 2>/dev/null &", timeout=15)
print(f"start iostat: rc={rc}")

# 等 3 秒
time.sleep(3)

# 2. 用 exec_command 读取文件
rc, out = ssh.exec_command("tail -c +1 /tmp/test_iostat.log 2>/dev/null", timeout=8)
print(f"read file: rc={rc}, len={len(out) if out else 0}")
if out:
    # 去掉终端控制字符
    import re
    clean = re.sub(r'\x1b\[[?0-9]*[a-zA-Z]', '', out)
    clean = clean.replace('\r', '')
    print(f"clean content (first 300): {clean[:300]}")
    print(f"clean content (last 100): {clean[-100:]}")

# 3. 检查进程
rc, out = ssh.exec_command("ps -ef | grep iostat | grep -v grep", timeout=8)
print(f"processes: {out[:200]}")

ssh.close()
