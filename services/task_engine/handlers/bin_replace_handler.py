# -*- coding: utf-8 -*-
"""
Bin 文件替换/恢复 Handler

BinReplaceHandler: 任务开始前，将节点上的 dsware bin 文件替换为指定基线环境的 bin
  - 插在 PreCheckHandler 之后、SysinfoHandler 之前
  - on_failure='abort'：换 bin 失败则终止任务
  - rollback：后续 handler 失败时自动恢复原 bin

BinRestoreHandler: 任务结束后，恢复节点上的原始 bin 文件
  - 插在 CleanupHandler 之后、CompleteHandler 之前
  - on_failure='skip'：恢复失败不阻断任务完成
"""
import json
import os
import re
import time

from services.task_engine.handlers.base import Handler
from models.database import get_db_connection
from models.node import NodeModel

import logging
logger = logging.getLogger(__name__)

DSWARE_BIN_PATHS = [
    '/opt/dsware/osd/bin/dsware_osd',
    '/opt/dsware/idx/bin/dsware_idx',
    '/opt/dsware/vbs/bin/dsware_vbs',
    '/opt/dsware/mdc/bin/dsware_mdc',
    '/opt/dsware/vbs_v2/bin/libdswarevbs.so',
    '/opt/dsware/tgt/bin/dsware_tgt',
]

DSWARE_PROCESS_NAMES = [
    'dsware_osd',
    'dsware_idx',
    'dsware_vbs',
    'dsware_mdc',
    'dsware_tgt',
]


def _get_bin_replace_config(task_id):
    """从 tasks 表读取 bin_replace_config JSON"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('SELECT bin_replace_config FROM tasks WHERE id = %s', (task_id,))
        row = cursor.fetchone()
        if not row:
            return None
        raw = row['bin_replace_config'] if isinstance(row, dict) else row[0]
        if not raw:
            return None
        return json.loads(raw)
    except Exception as e:
        if 'Unknown column' in str(e) or 'no such column' in str(e):
            return None
        raise
    finally:
        conn.close()


def _get_baseline_bin_files(env_id):
    """从 baseline_environments.env_info 读取 bin_files 列表"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('SELECT env_info FROM baseline_environments WHERE id = %s', (env_id,))
        row = cursor.fetchone()
        if not row:
            return []
        raw = row['env_info'] if isinstance(row, dict) else row[0]
        if not raw:
            return []
        env_info = json.loads(raw) if isinstance(raw, str) else raw
        return env_info.get('bin_files', [])
    finally:
        conn.close()


def _extract_version_suffix(ssh):
    """执行 cat /opt/dsware/DSware* 提取 nodeVersion 作为备份后缀"""
    rc, out = ssh.run_command('cat /opt/dsware/DSware* 2>/dev/null | head -50', timeout=15)
    if rc != 0 or not out:
        return 'unknown'
    m = re.search(r'nodeVersion=([^\s,;]+)', out)
    if m:
        return m.group(1).strip()
    return 'unknown'


def _check_bin_exists(ssh, bin_path):
    """检查远端 bin 文件是否存在"""
    rc, out = ssh.run_command(f'test -f {bin_path} && echo EXISTS || echo NOTFOUND', timeout=10)
    return rc == 0 and 'EXISTS' in (out or '')


def _build_ssh_for_node(node_id):
    """构建 SSH 连接"""
    from services.ssh.utils import build_ssh_from_node
    node = NodeModel.get_by_id(node_id)
    if not node:
        raise ValueError(f'节点 {node_id} 不存在')
    return build_ssh_from_node(node)


class BinReplaceHandler(Handler):
    name = 'bin_replace'
    description = '替换节点 bin 文件为基线环境版本'

    def execute(self, ctx):
        task_id = ctx.task_id
        config = _get_bin_replace_config(task_id)
        if not config or not config.get('enabled'):
            ctx.log('未启用 bin 文件替换，跳过')
            return

        env_id = config.get('baseline_env_id')
        node_ids = config.get('node_ids', [])
        if not env_id or not node_ids:
            ctx.log('bin 替换配置缺少 baseline_env_id 或 node_ids，跳过')
            return

        baseline_bins = _get_baseline_bin_files(env_id)
        if not baseline_bins:
            raise RuntimeError(f'基线环境 {env_id} 没有 bin 文件，无法替换')

        bin_map = {}
        for bf in baseline_bins:
            path = bf.get('path')
            local_path = bf.get('local_path')
            if path and local_path and os.path.isfile(local_path):
                bin_map[path] = bf

        if not bin_map:
            raise RuntimeError(f'基线环境 {env_id} 的 bin 文件本地路径无效')

        ctx.log(f'开始 bin 文件替换：{len(node_ids)} 个节点，{len(bin_map)} 个 bin 文件')

        backup_records = []
        for node_id in node_ids:
            ssh = None
            try:
                ssh = _build_ssh_for_node(node_id)
                if not ssh.test_connection():
                    raise RuntimeError(f'节点 {node_id} SSH 连接失败')
                node = NodeModel.get_by_id(node_id)
                node_name = node.get('name', str(node_id)) if node else str(node_id)

                version_suffix = _extract_version_suffix(ssh)
                ctx.log(f'节点 {node_name}: 版本后缀={version_suffix}')

                node_backups = []
                for bin_path in DSWARE_BIN_PATHS:
                    if bin_path not in bin_map:
                        continue
                    if not _check_bin_exists(ssh, bin_path):
                        ctx.log(f'节点 {node_name}: {bin_path} 不存在，跳过')
                        continue

                    backup_path = f'{bin_path}_{version_suffix}'
                    rc, out = ssh.run_command(f'mv {bin_path} {backup_path} 2>&1', timeout=15)
                    if rc != 0:
                        raise RuntimeError(f'节点 {node_name}: 备份 {bin_path} 失败: {out}')

                    local_file = bin_map[bin_path]['local_path']
                    ssh.upload_file(local_file, bin_path)

                    ssh.run_command(f'chown dsware_run:storage {bin_path} 2>/dev/null; chmod 777 {bin_path}', timeout=10)

                    node_backups.append({
                        'bin_path': bin_path,
                        'backup_path': backup_path,
                    })
                    ctx.log(f'节点 {node_name}: {bin_path} 已替换（备份 → {backup_path}）')

                for proc_name in DSWARE_PROCESS_NAMES:
                    ssh.run_command(f'pkill {proc_name} 2>/dev/null', timeout=10)

                time.sleep(3)

                backup_records.append({
                    'node_id': node_id,
                    'node_name': node_name,
                    'version_suffix': version_suffix,
                    'backups': node_backups,
                })
                ctx.log(f'节点 {node_name}: bin 替换完成，已杀进程等待 systemd 拉起')

            finally:
                if ssh:
                    try:
                        ssh.close()
                    except Exception:
                        pass

        ctx.set('bin_replace_backup_records', backup_records)
        ctx.log(f'bin 文件替换完成：{len(backup_records)} 个节点')

    def rollback(self, ctx):
        """回滚：恢复原 bin 文件"""
        backup_records = ctx.get('bin_replace_backup_records', [])
        if not backup_records:
            return
        ctx.log(f'[rollback] 开始恢复 bin 文件：{len(backup_records)} 个节点')
        for record in backup_records:
            ssh = None
            try:
                ssh = _build_ssh_for_node(record['node_id'])
                if not ssh.test_connection():
                    ctx.log(f'[rollback] 节点 {record["node_name"]} SSH 连接失败，跳过')
                    continue
                for backup in record['backups']:
                    bin_path = backup['bin_path']
                    backup_path = backup['backup_path']
                    ssh.run_command(f'mv {backup_path} {bin_path} 2>/dev/null', timeout=15)
                for proc_name in DSWARE_PROCESS_NAMES:
                    ssh.run_command(f'pkill {proc_name} 2>/dev/null', timeout=10)
                ctx.log(f'[rollback] 节点 {record["node_name"]} bin 已恢复')
            except Exception as e:
                ctx.log(f'[rollback] 节点 {record.get("node_name", record["node_id"])} 恢复失败: {e}')
            finally:
                if ssh:
                    try:
                        ssh.close()
                    except Exception:
                        pass

    def on_failure(self):
        return 'abort'


class BinRestoreHandler(Handler):
    name = 'bin_restore'
    description = '恢复节点原始 bin 文件'

    def execute(self, ctx):
        backup_records = ctx.get('bin_replace_backup_records', [])
        if not backup_records:
            ctx.log('无 bin 替换记录，跳过恢复')
            return

        ctx.log(f'开始恢复 bin 文件：{len(backup_records)} 个节点')
        for record in backup_records:
            ssh = None
            try:
                ssh = _build_ssh_for_node(record['node_id'])
                if not ssh.test_connection():
                    ctx.log(f'节点 {record["node_name"]} SSH 连接失败，跳过恢复')
                    continue
                for backup in record['backups']:
                    bin_path = backup['bin_path']
                    backup_path = backup['backup_path']
                    rc, out = ssh.run_command(f'test -f {backup_path} && echo EXISTS || echo NOTFOUND', timeout=10)
                    if rc == 0 and 'EXISTS' in (out or ''):
                        ssh.run_command(f'mv {backup_path} {bin_path} 2>/dev/null', timeout=15)
                        ctx.log(f'节点 {record["node_name"]}: {bin_path} 已恢复')
                    else:
                        ctx.log(f'节点 {record["node_name"]}: 备份 {backup_path} 不存在，跳过')
                for proc_name in DSWARE_PROCESS_NAMES:
                    ssh.run_command(f'pkill {proc_name} 2>/dev/null', timeout=10)
                ctx.log(f'节点 {record["node_name"]}: bin 恢复完成，已杀进程等待 systemd 拉起')
            except Exception as e:
                ctx.log(f'节点 {record.get("node_name", record["node_id"])} 恢复失败: {e}')
            finally:
                if ssh:
                    try:
                        ssh.close()
                    except Exception:
                        pass

    def on_failure(self):
        return 'skip'
