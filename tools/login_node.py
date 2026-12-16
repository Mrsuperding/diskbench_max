import sys
sys.path.insert(0, "/app")
from models.database import get_db_connection
from services.task_engine.orchestrator import TaskEngine
import time

# 从数据库获取节点 159 的完整信息
conn = get_db_connection()
row = conn.execute("SELECT * FROM nodes WHERE id = 159").fetchone()
if not row:
    print("Node 159 not found")
    sys.exit(1)
node = dict(row)
print(f"Node: {node.get('name')}, host={node.get('host')}")

# 获取跳板机信息
jh_id = node.get('jump_host_id')
if jh_id:
    jh = dict(conn.execute("SELECT * FROM jump_hosts WHERE id = %s" % jh_id).fetchone())
    print(f"Jump host: {jh.get('name')}, host={jh.get('host')}")
else:
    jh = None
    print("No jump host")

conn.close()

# 构建 SSH 连接
ssh = TaskEngine._build_ssh(node)
print("SSH connected")

# 1. 检查 iostat
rc, out = ssh.run_command("which iostat 2>/dev/null; iostat -V 2>&1 | head -n 1", timeout=10)
print(f"iostat check: rc={rc}, out={out[:100]}")

# 2. 手动启动 iostat
rc, out = ssh.run_command("mkdir -p /tmp/fio_platform/task_1129 && nohup iostat -x -y -d sdb sdc 1 > /tmp/fio_platform/task_1129/iostat.log 2>/dev/null &", timeout=10)
print(f"iostat start: rc={rc}")

# 3. 等 3 秒检查
time.sleep(3)
rc, out = ssh.run_command("ls -la /tmp/fio_platform/task_1129/iostat.log 2>/dev/null; wc -l /tmp/fio_platform/task_1129/iostat.log 2>/dev/null; head -n 5 /tmp/fio_platform/task_1129/iostat.log 2>/dev/null", timeout=10)
print(f"iostat.log after 3s: {out[:500]}")

# 4. 检查进程
rc, out = ssh.run_command("ps -ef | grep iostat | grep -v grep", timeout=10)
print(f"iostat processes: {out[:200]}")

ssh.close()
