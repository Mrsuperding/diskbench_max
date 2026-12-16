#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
验证 SSH 连接失败时跳板机连接不泄漏的测试。

测试逻辑：
  1. 记录测试前隧道端口的 ESTABLISHED 连接数
  2. 用错误的节点凭证（host 正确但密码错误）调用 connect_with_retry
  3. 连接必然失败，但跳板机连接应该被 close() 清理
  4. 检查测试后隧道端口的 ESTABLISHED 连接数是否回到测试前水平
  5. 如果连接数增加 → 泄漏未修复
  6. 如果连接数不变 → 修复成功
"""
import sys
import os
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from services.task_engine.ssh_factory import SSHFactory
from models.jump_host import JumpHostModel
from models.database import get_db_connection


def count_tunnel_connections(port):
    """统计指定隧道端口的 ESTABLISHED 连接数"""
    import subprocess
    cmd = f'ss -tn state established sport = :{port} 2>/dev/null | tail -n +2 | wc -l'
    proc = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, _ = proc.communicate(timeout=10)
    return int(out.decode().strip()) if out.decode().strip() else 0


def main():
    # 找一个使用跳板机的节点
    conn = get_db_connection()
    row = conn.execute(
        'SELECT n.id, n.host, n.username, n.jump_host_id '
        'FROM nodes n WHERE n.jump_host_id IS NOT NULL AND n.status = "online" LIMIT 1'
    ).fetchone()
    conn.close()

    if not row:
        print('FAIL: No node with jump_host found')
        return False

    node_info = {
        'host': row['host'],
        'username': row['username'],
        'password': 'WRONG_PASSWORD_FOR_TEST',  # 故意用错误密码
        'port': 22,
        'auth_type': 'password',
        'jump_host_id': row['jump_host_id'],
    }

    # 获取跳板机端口
    jh = JumpHostModel.get_credentials(row['jump_host_id'])
    jh_port = jh.get('port', 22) if jh else None
    # 新跳板机用 host.docker.internal:10085/10086
    if jh and 'host.docker.internal' in jh.get('host', ''):
        jh_port = jh['port']

    print(f'Test node: {row["host"]} (jump_host_id={row["jump_host_id"]}, jh_port={jh_port})')
    print(f'Using WRONG password to trigger connection failure')

    # 记录测试前连接数
    before = count_tunnel_connections(jh_port) if jh_port else -1
    print(f'\nBefore test: port {jh_port} = {before} ESTABLISHED connections')

    # 执行 5 次连接尝试（全部会失败）
    print('\nRunning 5 connection attempts (all should fail)...')
    for i in range(5):
        try:
            ssh = SSHFactory.connect_with_retry(
                node_info, max_attempts=2,  # 每次只重试 2 次以加快测试
                label=f'[LEAK_TEST_{i+1}]'
            )
            print(f'  Attempt {i+1}: UNEXPECTED SUCCESS (should have failed)')
            ssh.close()
        except Exception as e:
            print(f'  Attempt {i+1}: FAILED as expected ({str(e)[:80]})')

    # 等待 TCP 连接清理
    time.sleep(3)

    # 记录测试后连接数
    after = count_tunnel_connections(jh_port) if jh_port else -1
    print(f'\nAfter test: port {jh_port} = {after} ESTABLISHED connections')

    # 判断结果
    if jh_port and before >= 0 and after >= 0:
        diff = after - before
        if diff <= 0:
            print(f'\n✅ PASS: No connection leak (before={before}, after={after}, diff={diff})')
            return True
        else:
            print(f'\n❌ FAIL: Connection leak detected (before={before}, after={after}, leaked={diff})')
            return False
    else:
        print(f'\n⚠️ CANNOT DETERMINE: jh_port={jh_port}, before={before}, after={after}')
        return False


if __name__ == '__main__':
    success = main()
    sys.exit(0 if success else 1)
