import sys
sys.path.insert(0, "/app")
import time
from services.task_engine.orchestrator import TaskEngine
from services.monitoring.iostat_parser import parse_iostat_output

# 直接测试 SSH 连接和 iostat 命令
ssh = TaskEngine._build_ssh({"host": "26.209.92.43", "username": "root", "password": "Block@123", "node_id": 159})
print("SSH connected:", ssh.client is not None)

# 测试 iostat 命令
rc, out = ssh.run_command("LC_ALL=C iostat -x -y -d sdb sdc 1 2 2>/dev/null", timeout=15)
print("iostat rc:", rc)
print("iostat output length:", len(out))
print("First 500 chars:", repr(out[:500]))

# 测试 channel 流模式
transport = ssh.client.get_transport()
print("transport:", transport is not None)

channel = transport.open_session()
channel.settimeout(3)
channel.exec_command("LC_ALL=C iostat -x -y -d sdb sdc 1 2>/dev/null")

buf = ""
for i in range(10):
    try:
        data = channel.recv(65536).decode('utf-8', errors='replace')
        if data:
            buf += data
            print("  recv {} bytes, total buf {} bytes".format(len(data), len(buf)))
    except Exception as e:
        print("  recv exception: {}".format(e))

print("\nbuf length:", len(buf))
print("buf first 500:", repr(buf[:500]))

# 尝试解析
if buf:
    # 找 Linux 分隔符
    linux_idx = buf.find('Linux')
    next_linux_idx = buf.find('Linux', linux_idx + 5) if linux_idx >= 0 else -1
    if linux_idx >= 0 and next_linux_idx >= 0:
        segment = buf[:next_linux_idx]
        results = parse_iostat_output(segment, target_devices=['sdb', 'sdc'])
        print("\nparsed {} devices".format(len(results)))
        for r in results:
            print("  dev={}, tps={}, r_bw={}".format(r['device'], r['tps'], r['r_bw_kbs']))

ssh.close()
