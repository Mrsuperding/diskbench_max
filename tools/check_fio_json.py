import sys, json
sys.path.insert(0, "/app")
from services.task_engine.orchestrator import TaskEngine
from services.ssh.service import SSHService

# 连接到测试节点，读取 FIO JSON
ssh = TaskEngine._build_ssh({"host": "26.152.143.199", "username": "root", "password": "Block@123", "node_id": 68})

# 找 task 1178 的 FIO JSON 文件
rc, out = ssh.run_command("find /tmp/fio_platform/task_1178 -name 'fio_json.txt' 2>/dev/null | head -3")
files = out.strip().split('\n') if out.strip() else []
print("JSON files:", files)

if files:
    # 读第一个 JSON 文件
    content = ssh.read_file(files[0])
    if content:
        data = json.loads(content)
        job = data['jobs'][0]
        write = job.get('write', {})
        clat_ns = write.get('clat_ns', {})
        pct = clat_ns.get('percentile', {})
        print("\n=== write clat_ns.percentile keys ===")
        for k in sorted(pct.keys()):
            print("  '{}': {}".format(k, pct[k]))
        
        # 看 read 的 percentile
        read = job.get('read', {})
        read_clat_ns = read.get('clat_ns', {})
        read_pct = read_clat_ns.get('percentile', {})
        print("\n=== read clat_ns.percentile keys ===")
        for k in sorted(read_pct.keys()):
            print("  '{}': {}".format(k, read_pct[k]))
        
        # 看 clat_ns 的 mean/max
        print("\n=== write clat_ns ===")
        print("  mean={}, max={}".format(clat_ns.get('mean'), clat_ns.get('max')))
        print("\n=== read clat_ns ===")
        print("  mean={}, max={}".format(read_clat_ns.get('mean'), read_clat_ns.get('max')))

ssh.close()
