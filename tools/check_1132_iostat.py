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

# 检查 Task 1132 的 iostat.log
try:
    sftp = ssh.client.open_sftp()
    try:
        st = sftp.stat("/tmp/fio_platform/task_1132/iostat.log")
        print(f"iostat.log exists, size={st.st_size}")
        with sftp.open("/tmp/fio_platform/task_1132/iostat.log", "r") as f:
            content = f.read(500).decode("utf-8", errors="replace")
            print(f"content: {content[:300]}")
    except Exception as e:
        print(f"iostat.log not found: {e}")
    sftp.close()
except Exception as e:
    print(f"SFTP failed: {e}")

# 检查进程
rc, out = ssh.exec_command("ps -ef | grep iostat | grep -v grep", timeout=10)
print(f"processes: {out[:200]}")

ssh.close()
