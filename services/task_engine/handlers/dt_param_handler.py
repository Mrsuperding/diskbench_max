# -*- coding: utf-8 -*-
"""
DT 参数修改 Handler

任务开始前，从 dt_param_config.selected_params 读取用户勾选的环境参数，
合并同类参数后注入脚本 286 的 PARAMS_CONFIG 区域，
上传到 FSM 节点执行，结果输出到任务日志。

执行位置：BinReplaceHandler 之后、SysinfoHandler 之前
on_failure='abort'：DT 参数修改失败则终止任务
"""
import json
import os
import re
import tempfile
import time

from services.task_engine.handlers.base import Handler
from models.database import get_db_connection
from models.node import NodeModel
from models.script_version import ScriptVersionModel

import logging
logger = logging.getLogger(__name__)


def _get_dt_param_config(task_id):
    """从 tasks 表读取 dt_param_config JSON"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('SELECT dt_param_config FROM tasks WHERE id = %s', (task_id,))
        row = cursor.fetchone()
        if not row:
            return None
        raw = row['dt_param_config'] if isinstance(row, dict) else row[0]
        if not raw:
            return None
        return json.loads(raw)
    except Exception as e:
        if 'Unknown column' in str(e) or 'no such column' in str(e):
            return None
        raise
    finally:
        conn.close()


def _merge_params(selected_params):
    """合并同类参数（按 param_name 去重，后出现的覆盖先出现的）"""
    merged = {}
    for item in selected_params:
        name = item.get('param_name')
        value = item.get('param_value')
        if name and value is not None:
            merged[name] = value
    return merged


def _inject_params_into_script(script_content, merged_params, env_type_name):
    """将合并后的参数注入脚本的 PARAMS_CONFIG 区域"""
    lines = []
    lines.append(f'# 由平台自动注入参数')
    lines.append(f'# 来源环境类型: {env_type_name or "未知"}')
    lines.append(f'# 参数数量: {len(merged_params)}')
    lines.append('')
    for name in sorted(merged_params.keys()):
        lines.append(f'{name}={merged_params[name]}')
    new_config = '\n'.join(lines)

    pattern = r'PARAMS_CONFIG="[^"]*"'
    replacement = f'PARAMS_CONFIG="\n{new_config}\n"'
    new_content, count = re.subn(pattern, replacement, script_content, count=1)
    if count == 0:
        raise RuntimeError('脚本中未找到 PARAMS_CONFIG="..." 区域，无法注入参数')
    return new_content


def _get_latest_script_version(script_id):
    """获取脚本的最新版本信息"""
    version_info = ScriptVersionModel.get_latest(script_id)
    if not version_info:
        raise RuntimeError(f'脚本 {script_id} 没有任何版本')
    return version_info


def _build_ssh_for_node(node_id):
    """构建 SSH 连接"""
    from services.ssh.utils import build_ssh_from_node
    node = NodeModel.get_by_id(node_id)
    if not node:
        raise ValueError(f'节点 {node_id} 不存在')
    return build_ssh_from_node(node)


class DtParamHandler(Handler):
    name = 'dt_param'
    description = 'DT 参数修改（注入环境参数到脚本并执行）'

    def execute(self, ctx):
        task_id = ctx.task_id
        config = _get_dt_param_config(task_id)
        if not config or not config.get('enabled'):
            ctx.log('未启用 DT 参数修改，跳过')
            return

        script_id = config.get('script_id', 286)
        mode = config.get('mode', '2')
        poolid = config.get('poolid', '0')
        node_ids = config.get('node_ids', [])
        timeout = config.get('timeout', 300)
        selected_params = config.get('selected_params', [])
        env_type_name = config.get('env_type_name', '')

        if not node_ids:
            ctx.log('DT 参数修改未选择节点，跳过')
            return

        if not selected_params:
            ctx.log('DT 参数修改未选择参数，跳过')
            return

        ctx.log(f'开始 DT 参数修改：脚本={script_id}, mode={mode}, poolid={poolid}, 节点数={len(node_ids)}, 参数数={len(selected_params)}')

        merged_params = _merge_params(selected_params)
        if not merged_params:
            raise RuntimeError('选中的参数合并后为空，无法注入')

        ctx.log(f'已合并 {len(merged_params)} 个环境参数（来源: {env_type_name or "用户选择"}）')

        version_info = _get_latest_script_version(script_id)
        script_content = ScriptVersionModel.get_content(version_info['id'])
        if not script_content:
            raise RuntimeError(f'读取脚本 {script_id} v{version_info["version"]} 内容失败')

        modified_script = _inject_params_into_script(script_content, merged_params, env_type_name)
        ctx.log('参数已注入脚本 PARAMS_CONFIG 区域')

        tmp_script = tempfile.NamedTemporaryFile(mode='w', suffix='.sh', delete=False, encoding='utf-8', newline='\n')
        tmp_script.write(modified_script)
        tmp_script.close()

        try:
            for node_id in node_ids:
                ssh = None
                try:
                    ssh = _build_ssh_for_node(node_id)
                    if not ssh.test_connection():
                        raise RuntimeError(f'节点 {node_id} SSH 连接失败')
                    node = NodeModel.get_by_id(node_id)
                    node_name = node.get('name', str(node_id)) if node else str(node_id)

                    remote_dir = f'/tmp/dt_param_{task_id}'
                    ssh.run_command(f'mkdir -p {remote_dir}', timeout=15)
                    remote_script = f'{remote_dir}/dt_param.sh'
                    ssh.upload_file(tmp_script.name, remote_script)
                    ssh.run_command(f'chmod +x {remote_script}', timeout=10)
                    ssh.run_command(f"sed -i 's/\\r$//' {remote_script}", timeout=10)

                    cmd = f'bash {remote_script} -mode {mode} -poolid {poolid}'
                    ctx.log(f'节点 {node_name}: 执行 DT 参数修改 (mode={mode}, poolid={poolid})')

                    rc, output = ssh.run_command(cmd, timeout=timeout)
                    output_lines = (output or '').strip().split('\n') if output else []
                    for line in output_lines:
                        ctx.log(f'[{node_name}] {line}')

                    if rc != 0:
                        raise RuntimeError(f'节点 {node_name}: 脚本执行失败 (rc={rc})')

                    ctx.log(f'节点 {node_name}: DT 参数修改完成')

                    ssh.run_command(f'rm -f {remote_script}', timeout=10)

                finally:
                    if ssh:
                        try:
                            ssh.close()
                        except Exception:
                            pass
        finally:
            os.unlink(tmp_script.name)

        ctx.log(f'DT 参数修改全部完成：{len(node_ids)} 个节点')

    def on_failure(self):
        return 'abort'
