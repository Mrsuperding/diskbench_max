import sys
sys.path.insert(0, "/app")
import time
from services.task_engine.orchestrator import TaskEngine

ssh = TaskEngine._build_ssh({"host": "26.209.92.43", "username": "root", "password": "Block@123", "node_id": 159})
print("SSH client:", ssh.client is not None)

# 测试 run_command
rc, out = ssh.run_command("echo hello", timeout=5)
print("run_command: rc={}, out={}".format(rc, repr(out)))

# 测试 exec_command
transport = ssh.client.get_transport()
print("transport:", transport is not None)

channel = transport.open_session()
channel.settimeout(5)
channel.exec_command("echo hello")
stdout = channel.makefile('r', 1)
line = stdout.readline()
print("readline:", repr(line))
channel.close()

# 测试 iostat 持续命令
channel = transport.open_session()
channel.settimeout(5)
channel.exec_command("LC_ALL=C iostat -x -y -d sdb sdc 1 2 2>/dev/null")
stdout = channel.makefile('r', 1)

print("Reading iostat lines...")
for i in range(20):
    try:
        line = stdout.readline()
        if line:
            print("  line {}: {}".format(i, repr(line[:80])))
        else:
            print("  line {}: empty".format(i))
    except Exception as e:
        print("  line {}: exception: {}".format(i, e))

channel.close()
ssh.close()
