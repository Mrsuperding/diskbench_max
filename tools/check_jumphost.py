import sys
sys.path.insert(0, "/app")
import socket, paramiko

# 1. 测试 host.docker.internal:2222 是否能连接
try:
    s = socket.socket()
    s.settimeout(5)
    s.connect(("host.docker.internal", 2222))
    print("TCP host.docker.internal:2222: OK")
    s.close()
except Exception as e:
    print("TCP host.docker.internal:2222: FAIL -", e)

# 2. 测试 SSH 连接
try:
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect("host.docker.internal", port=2222, username="root", password="Y[WgUbL1Zr5iEE9i", timeout=5)
    print("SSH host.docker.internal:2222: OK")
    # 测试从跳板机连 8.5.135.7
    stdin, stdout, stderr = ssh.exec_command("ssh -o StrictHostKeyChecking=no -o ConnectTimeout=5 root@8.5.135.7 'echo OK' 2>&1")
    out = stdout.read().decode()
    print("Jump to 8.5.135.7:", out.strip())
    ssh.close()
except Exception as e:
    print("SSH host.docker.internal:2222: FAIL -", e)
