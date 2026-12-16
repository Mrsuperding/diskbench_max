# -*- coding: utf-8 -*-
"""
执行引擎 — 脚本执行的全生命周期管理（分发、启动、监控、采集、清理）
"""
import os
import time
import json
import logging
import threading

from config import SCRIPT_LOGS_DIR
from models.script_execution import ScriptExecutionModel
from models.execution_node import ExecutionNodeModel
from models.script_version import ScriptVersionModel
from models.node import NodeModel
from models.sub_task import SubTaskModel
from services.ssh.utils import build_ssh_from_node
from services.custom_script.param_validator import (
    validate_execution_name, validate_timeout, validate_input_values, shell_escape
)
from services.custom_script.output_parser import parse as parse_output
from services.custom_script.fio_upload import check_fio_binaries_available, upload_fio_to_canonical_path
from services.fio.config import FIO_EXPECTED_VERSION, FIO_REMOTE_PATH

logger = logging.getLogger(__name__)

POLL_INTERVAL = 5
SIGTERM_WAIT = 5
SSH_MAX_RETRIES = 5
SSH_BASE_DELAY = 10
SFTP_MAX_RETRIES = 3
LOG_PREVIEW_SIZE = 1 * 1024 * 1024

LONG_RUNNING_THRESHOLD = 3600
LONG_POLL_INTERVAL = 30
MAX_CONSECUTIVE_FAILURES = 10
INCREMENTAL_LOG_MAX_BYTES = 1 * 1024 * 1024  # 1MB


class ExecutionEngine:
    """脚本执行引擎"""

    @staticmethod
    def create_execution(name, script_id, script_version, node_ids, input_values, timeout=300, execution_mode='parallel', upload_fio=False, node_configs=None, _skip_log=False):
        """创建执行记录（不启动执行）

        Args:
            node_configs: dict, {node_id: {script_id, input_values, upload_fio}} 节点级配置覆盖
            _skip_log: bool, 内部参数，clone_execution 时跳过进度日志写入

        Returns:
            (execution_id, None) 或 (None, error_msg)
        """
        from models.custom_script import CustomScriptModel

        err = validate_execution_name(name)
        if err:
            return None, err

        err = validate_timeout(timeout)
        if err:
            return None, err

        version_info = ScriptVersionModel.get(script_id, script_version)
        if not version_info:
            version_info = ScriptVersionModel.get_latest(script_id)
            if not version_info:
                return None, '脚本版本不存在'
            script_version = version_info['version']

        err = validate_input_values(version_info.get('input_params', []), input_values)
        if err:
            return None, err

        if not node_ids:
            return None, '请至少选择一个目标节点'

        if upload_fio:
            fio_info = check_fio_binaries_available()
            if not fio_info['available_archs']:
                return None, 'FIO 二进制文件不可用，无法上传'

        if node_configs:
            for nid_str, cfg in node_configs.items():
                nid = int(nid_str)
                nc_script_id = cfg.get('script_id')
                if nc_script_id:
                    nc_script = CustomScriptModel.get_by_id(nc_script_id)
                    if not nc_script:
                        return None, f'节点 {nid} 指定的脚本 ID={nc_script_id} 不存在'
                    nc_version = ScriptVersionModel.get_latest(nc_script_id)
                    if not nc_version:
                        return None, f'节点 {nid} 指定的脚本 ID={nc_script_id} 无可用版本'
                    nc_input_values = cfg.get('input_values', {})
                    err = validate_input_values(nc_version.get('input_params', []), nc_input_values)
                    if err:
                        return None, f'节点 {nid} 参数校验失败: {err}'
                nc_upload_fio = cfg.get('upload_fio')
                if nc_upload_fio is not None:
                    effective_fio = nc_upload_fio if nc_upload_fio else upload_fio
                else:
                    effective_fio = upload_fio
                if effective_fio:
                    fio_info = check_fio_binaries_available()
                    if not fio_info['available_archs']:
                        return None, f'节点 {nid} 需要 FIO 上传但二进制文件不可用'

        fio_version = ''
        if upload_fio:
            fio_info = check_fio_binaries_available()
            fio_version = fio_info['fio_version']

        execution_id = ScriptExecutionModel.create(
            name, script_id, script_version, timeout, input_values or {}, execution_mode,
            upload_fio=upload_fio, fio_version=fio_version
        )

        for idx, nid in enumerate(node_ids):
            cfg = (node_configs or {}).get(str(nid)) or (node_configs or {}).get(nid)
            if cfg:
                ExecutionNodeModel.create(
                    execution_id, nid,
                    script_id=cfg.get('script_id'),
                    input_values=cfg.get('input_values'),
                    upload_fio=cfg.get('upload_fio'),
                    sort_order=(idx + 1) * 10,
                )
            else:
                ExecutionNodeModel.create(execution_id, nid, sort_order=(idx + 1) * 10)

        arg_display = ''
        if input_values:
            arg_display = ' ' + ' '.join(f'-{k} {shell_escape(v)}' for k, v in input_values.items())
        fio_display = f'，上传 FIO ({fio_version})' if upload_fio else ''
        # 从 version_info 的 file_path 提取脚本文件名用于日志展示
        script_display = os.path.basename(version_info.get('file_path', '<script>')) if version_info else '<script>'
        if not _skip_log:
            ScriptExecutionModel.append_progress_log(
                execution_id,
                f'执行创建，脚本ID={script_id} v{script_version}，节点IDs={",".join(str(n) for n in node_ids)}{fio_display}\n  执行指令: bash {script_display}{arg_display}\n  状态: 待手动触发执行'
            )

        return execution_id, None

    @staticmethod
    def clone_execution(source_execution_id, new_name):
        """基于源执行记录克隆一条新执行记录（不启动、不复制运行时数据）

        关键约束：
        - 不复制 ext_meta（由调用方如流水线引擎写入 pipeline_source）
        - 不复制 output_values/exit_code/progress_log（运行时数据）
        - 不启动——启动由调用方控制
        - 克隆记录状态初始为 pending（create_execution 内部已保证）

        Returns:
            (new_execution_id, None) 或 (None, error_msg)
        """
        source = ScriptExecutionModel.get_by_id(source_execution_id)
        if not source:
            return None, 'Script execution record not found'

        node_execs = ExecutionNodeModel.get_by_execution(source_execution_id)
        node_ids = [ne['node_id'] for ne in node_execs]

        node_configs = {}
        for ne in node_execs:
            nid = ne['node_id']
            cfg = {}
            if ne.get('script_id') is not None:
                cfg['script_id'] = ne['script_id']
            if ne.get('input_values') is not None and ne.get('input_values') != {}:
                cfg['input_values'] = ne['input_values']
            if ne.get('upload_fio') is not None:
                cfg['upload_fio'] = ne['upload_fio']
            if cfg:
                node_configs[str(nid)] = cfg

        return ExecutionEngine.create_execution(
            new_name,
            source['script_id'],
            source['script_version'],
            node_ids,
            source.get('input_values', {}),
            timeout=source.get('timeout', 300),
            execution_mode=source.get('execution_mode', 'parallel'),
            upload_fio=bool(source.get('upload_fio', False)),
            node_configs=node_configs if node_configs else None,
            _skip_log=True,
        )

    @staticmethod
    def start_execution(execution_id, force=False):
        """开始执行（仅 pending 状态可用）

        Returns:
            (True, None) 或 (False, error_msg) 或 (True, 'need_confirm')
        """
        execution = ScriptExecutionModel.get_by_id(execution_id)
        if not execution:
            return False, '执行不存在'
        if execution['status'] != 'pending':
            return False, f'执行状态为 {execution["status"]}，无法开始'

        # 校验脚本未删除
        from models.custom_script import CustomScriptModel
        script = CustomScriptModel.get_by_id(execution['script_id'])
        if not script:
            return False, '脚本已被删除'

        # 校验脚本版本文件存在
        version_info = ScriptVersionModel.get(execution['script_id'], execution['script_version'])
        if not version_info or not os.path.isfile(version_info.get('file_path', '')):
            return False, '脚本版本文件不存在'

        # 校验节点可用性
        node_execs = ExecutionNodeModel.get_by_execution(execution_id)
        unavailable_nodes = []
        for ne in node_execs:
            node = NodeModel.get_by_id(ne['node_id'])
            if not node:
                return False, f'节点不存在: ID={ne["node_id"]}'
            if node.get('ssh_status') not in ('available', 'online', 'unknown'):
                unavailable_nodes.append(node.get('name', str(ne['node_id'])))
        if unavailable_nodes:
            return False, f'节点不可用: {", ".join(unavailable_nodes)}'

        # 校验 FIO 二进制（如果 upload_fio=True）
        if execution.get('upload_fio'):
            fio_info = check_fio_binaries_available()
            if not fio_info['available_archs']:
                return False, 'FIO 二进制文件不可用，无法上传'

        # 校验节点级配置覆盖（脚本/版本/FIO）
        node_config_errors = []
        for ne in node_execs:
            resolved = ExecutionEngine.resolve_node_config(execution, ne)
            if not resolved:
                node_name = NodeModel.get_by_id(ne['node_id'])
                node_label = node_name.get('name', str(ne['node_id'])) if node_name else str(ne['node_id'])
                node_config_errors.append(f'{node_label}: 脚本或版本不存在')
            elif not os.path.isfile(resolved['version_info'].get('file_path', '')):
                node_name = NodeModel.get_by_id(ne['node_id'])
                node_label = node_name.get('name', str(ne['node_id'])) if node_name else str(ne['node_id'])
                node_config_errors.append(f'{node_label}: 脚本版本文件不存在')
            elif resolved['upload_fio']:
                fio_info = check_fio_binaries_available()
                if not fio_info['available_archs']:
                    node_name = NodeModel.get_by_id(ne['node_id'])
                    node_label = node_name.get('name', str(ne['node_id'])) if node_name else str(ne['node_id'])
                    node_config_errors.append(f'{node_label}: 需要 FIO 上传但二进制文件不可用')
        if node_config_errors:
            return False, '节点配置校验失败: ' + '; '.join(node_config_errors)

        # 冲突检查
        if not force:
            conflicts = ExecutionEngine.check_fio_conflicts([ne['node_id'] for ne in node_execs])
            script_conflicts = ExecutionEngine.check_script_conflicts([ne['node_id'] for ne in node_execs])
            all_conflicts = conflicts + script_conflicts
            if all_conflicts:
                return True, 'need_confirm'

        # 启动执行
        input_values = execution.get('input_values', {})
        if isinstance(input_values, str):
            input_values = json.loads(input_values)

        ScriptExecutionModel.update_status(execution_id, 'running')

        t = threading.Thread(
            target=ExecutionEngine._dispatch_execution,
            args=(execution_id, [ne['node_id'] for ne in node_execs],
                  execution['script_id'], execution['script_version'],
                  input_values, execution['timeout'], execution.get('upload_fio', False)),
            daemon=True
        )
        t.start()

        return True, None

    @staticmethod
    def resolve_node_config(execution, node_exec):
        """解析节点级配置覆盖（唯一回退入口）

        Returns:
            dict: {script_id, script_version, version_info, input_values, upload_fio}
            None: 脚本或版本不存在
        """
        from models.custom_script import CustomScriptModel

        node_script_id = node_exec.get('script_id')
        effective_script_id = node_script_id if node_script_id else execution.get('script_id')

        if node_script_id:
            script = CustomScriptModel.get_by_id(node_script_id)
            if not script:
                return None
            effective_script_version = script.get('current_version', 1)
        else:
            effective_script_version = execution.get('script_version', 1)

        version_info = ScriptVersionModel.get(effective_script_id, effective_script_version)
        if not version_info:
            return None

        node_upload_fio = node_exec.get('upload_fio')
        if node_upload_fio is None:
            effective_upload_fio = bool(execution.get('upload_fio', False))
        elif node_upload_fio == 1:
            effective_upload_fio = True
        else:
            effective_upload_fio = False

        exec_input = execution.get('input_values', {})
        if isinstance(exec_input, str):
            try:
                exec_input = json.loads(exec_input)
            except (json.JSONDecodeError, TypeError):
                exec_input = {}
        if not isinstance(exec_input, dict):
            exec_input = {}

        node_input = node_exec.get('input_values')
        if isinstance(node_input, str):
            try:
                node_input = json.loads(node_input)
            except (json.JSONDecodeError, TypeError):
                node_input = {}
        if not isinstance(node_input, dict) or not node_input:
            effective_input_values = dict(exec_input)
        else:
            effective_input_values = dict(exec_input)
            effective_input_values.update(node_input)

        return {
            'script_id': effective_script_id,
            'script_version': effective_script_version,
            'version_info': version_info,
            'input_values': effective_input_values,
            'upload_fio': effective_upload_fio,
        }

    @staticmethod
    def submit_execution(name, script_id, script_version, node_ids, input_values, timeout=300, execution_mode='parallel', auto_start=True, upload_fio=False, node_configs=None):
        """提交执行（兼容入口：auto_start=True 时立即执行，False 时仅创建）

        Returns:
            (execution_id, None) 或 (None, error_msg)
        """
        execution_id, err = ExecutionEngine.create_execution(
            name, script_id, script_version, node_ids, input_values,
            timeout, execution_mode, upload_fio=upload_fio, node_configs=node_configs
        )
        if err:
            return None, err

        if auto_start:
            ExecutionEngine.start_execution(execution_id, force=True)

        return execution_id, None

    @staticmethod
    def _dispatch_execution(execution_id, node_ids, script_id, script_version, input_values, timeout, upload_fio=False):
        """后台线程：分发执行到各节点（串行按 sort_order 逐个执行，并行同时启动）"""
        ScriptExecutionModel.update_status(execution_id, 'running')

        execution = ScriptExecutionModel.get_by_id(execution_id)
        if not execution:
            ScriptExecutionModel.update_status(execution_id, 'failed', '执行记录不存在')
            return

        node_execs = ExecutionNodeModel.get_by_execution(execution_id)
        execution_mode = execution.get('execution_mode', 'parallel')

        if execution_mode == 'serial':
            for ne in node_execs:
                node_info = NodeModel.get_by_id(ne['node_id'])
                if not node_info:
                    ExecutionNodeModel.update_failed(ne['id'], f'节点信息不存在: ID={ne["node_id"]}')
                    continue
                resolved = ExecutionEngine.resolve_node_config(execution, ne)
                if not resolved:
                    ExecutionNodeModel.update_failed(ne['id'], '脚本或版本不存在（节点级配置解析失败）')
                    continue
                ExecutionEngine._run_on_node(
                    execution_id, ne['id'], node_info, resolved['version_info'],
                    resolved['input_values'], timeout, resolved['upload_fio']
                )
        else:
            threads = []
            for ne in node_execs:
                node_info = NodeModel.get_by_id(ne['node_id'])
                if not node_info:
                    ExecutionNodeModel.update_failed(ne['id'], f'节点信息不存在: ID={ne["node_id"]}')
                    continue
                resolved = ExecutionEngine.resolve_node_config(execution, ne)
                if not resolved:
                    ExecutionNodeModel.update_failed(ne['id'], '脚本或版本不存在（节点级配置解析失败）')
                    continue
                t = threading.Thread(
                    target=ExecutionEngine._run_on_node,
                    args=(execution_id, ne['id'], node_info, resolved['version_info'], resolved['input_values'], timeout, resolved['upload_fio']),
                    daemon=True
                )
                t.start()
                threads.append(t)
            for t in threads:
                t.join()

        # 汇总整体状态
        ExecutionEngine._aggregate_execution_status(execution_id)

    @staticmethod
    def _generate_wrapper_script(execution_id, env_exports, arg_str):
        """生成 wrapper 脚本内容（前台执行脚本 + 写 exit_code）

        SIGTERM 处理（修复 dsware 环境误杀 842/914 等）：
        旧实现 trap 'kill -15 0' SIGTERM = 收到信号杀整个进程组（含 wrapper 自身）
        → printf exit_code 永远执行不到 → 平台读不到退出码兜底 -1 判 failed。
        dsware 存储环境会概率性向进程组发 SIGTERM（脚本本身不受影响继续跑完），
        每次都引爆这个自毁 trap。
        新实现：收到 SIGTERM 只记录到 signal.log（H 实验 signal.log 实证：
        去掉自毁 trap 后脚本正常跑完 + exit_code 正常写出=0），
        wrapper 是 setsid 独立会话不受 SSH 断连影响，无需防 SIGHUP。
        平台超时终止路径（_terminate_and_collect）改为直接 kill 脚本进程，
        不再依赖 wrapper 自毁转发。
        """
        return f'''#!/bin/bash
REMOTE_DIR="/tmp/custom_script_{execution_id}"
EXIT_CODE_FILE="$REMOTE_DIR/exit_code"

# 收到 SIGTERM/SIGINT 仅记录（自毁式 trap 会让 exit_code 永不写出 → 误判 failed）
trap 'echo "[wrapper] got SIGTERM at $(date +%T)" >> "$REMOTE_DIR/signal.log" 2>/dev/null' SIGTERM
trap 'echo "[wrapper] got SIGINT at $(date +%T)" >> "$REMOTE_DIR/signal.log" 2>/dev/null' SIGINT

{env_exports}bash "$REMOTE_DIR/script.sh" {arg_str} \\
    > "$REMOTE_DIR/stdout.log" 2> "$REMOTE_DIR/stderr.log"
EXIT_CODE=$?

printf '%d' "$EXIT_CODE" > "$EXIT_CODE_FILE"
sync
exit $EXIT_CODE
'''

    @staticmethod
    def _run_on_node(execution_id, node_exec_id, node_info, version_info, input_values, timeout, upload_fio=False):
        """单节点执行（统一使用 wrapper 启动）"""
        ssh = None
        try:
            ssh = build_ssh_from_node(node_info)
            remote_dir = f'/tmp/custom_script_{execution_id}'

            # 创建远端目录
            rc, output = ssh.run_command(f'mkdir -p {remote_dir}', timeout=30)
            if rc != 0:
                ExecutionNodeModel.update_failed(node_exec_id, f'创建远端目录失败: {output}')
                return

            # SFTP 上传脚本
            local_path = version_info['file_path']
            remote_script = f'{remote_dir}/script.sh'
            try:
                ssh.upload_file(local_path, remote_script)
                ssh.run_command(f'chmod +x {remote_script}', timeout=10)
                # Windows CRLF → Unix LF，防止 bash 报 $'\r': command not found
                ssh.run_command(f"sed -i 's/\\r$//' {remote_script}", timeout=10)
            except Exception as e:
                ExecutionNodeModel.update_failed(node_exec_id, f'脚本分发失败: {e}')
                return

            # FIO 工具上传（可选）
            if upload_fio:
                try:
                    fio_remote_path, was_uploaded = upload_fio_to_canonical_path(
                        ssh, node_info.get('name', node_info['host'])
                    )
                    node_label = node_info.get('name', node_info['host'])
                    if was_uploaded:
                        ScriptExecutionModel.append_progress_log(
                            execution_id,
                            f'节点 {node_label}: FIO 工具上传成功: fio-{FIO_EXPECTED_VERSION} → {fio_remote_path}'
                        )
                    else:
                        ScriptExecutionModel.append_progress_log(
                            execution_id,
                            f'节点 {node_label}: 远端 FIO 版本一致 (fio-{FIO_EXPECTED_VERSION})，跳过上传: {fio_remote_path}'
                        )
                except Exception as e:
                    ScriptExecutionModel.append_progress_log(
                        execution_id,
                        f'节点 {node_info.get("name", node_info["host"])}: FIO 工具上传失败: {e}'
                    )
                    ExecutionNodeModel.update_failed(node_exec_id, f'FIO 工具上传失败: {e}')
                    return

            # 构造环境变量和命令行参数
            env_parts = []
            arg_parts = []
            if input_values:
                for k, v in input_values.items():
                    env_parts.append(f'export {k}={shell_escape(v)}')
                    arg_parts.append(f'-{k} {shell_escape(v)}')
            if upload_fio:
                env_parts.append(f'export FIO_BIN={FIO_REMOTE_PATH}')
            env_exports = '; '.join(env_parts) + '; ' if env_parts else ''
            arg_str = ' '.join(arg_parts)

            is_long_running = timeout > LONG_RUNNING_THRESHOLD

            # === 统一使用 wrapper 启动 ===
            wrapper_content = ExecutionEngine._generate_wrapper_script(
                execution_id, env_exports, arg_str
            )
            wrapper_local = os.path.join(SCRIPT_LOGS_DIR, f'{execution_id}_wrapper.sh')
            os.makedirs(SCRIPT_LOGS_DIR, exist_ok=True)
            with open(wrapper_local, 'w', encoding='utf-8', newline='\n') as f:
                f.write(wrapper_content)
            ssh.upload_file(wrapper_local, f'{remote_dir}/wrapper.sh')
            ssh.run_command(f'chmod 700 {remote_dir}/wrapper.sh', timeout=10)
            ssh.run_command(f"sed -i 's/\\r$//' {remote_dir}/wrapper.sh", timeout=10)

            # setsid 启动 wrapper（setsid 让脚本进程完全脱离 SSH 会话，SSH 断开时不会被 SIGHUP 杀死）
            run_cmd = f'setsid bash {remote_dir}/wrapper.sh > /dev/null 2>&1 & echo $!'
            full_cmd_display = f'bash {remote_script} {arg_str}'.strip()

            rc, output = ssh.run_command(run_cmd, timeout=30)
            if rc != 0 and not output.strip():
                ExecutionNodeModel.update_failed(node_exec_id, f'脚本启动失败: rc={rc}, output={output[:200]}')
                return

            try:
                pid = int(output.strip().split('\n')[-1])
            except (ValueError, IndexError):
                ExecutionNodeModel.update_failed(node_exec_id, f'无法解析脚本PID: output={output[:200]}')
                return

            ext_meta = {
                'is_long_running': is_long_running,
                'stdout_offset': 0,
                'stderr_offset': 0,
                'consecutive_failures': 0
            }
            ExecutionNodeModel.update_running(node_exec_id, pid, ext_meta=ext_meta)
            ScriptExecutionModel.append_progress_log(
                execution_id,
                f'节点 {node_info.get("name", node_info["host"])}: 脚本启动，PID={pid}\n  执行指令: {full_cmd_display}'
            )

            ExecutionEngine._poll_node(
                execution_id, node_exec_id, ssh, pid, timeout, remote_dir, node_info,
                is_long_running=is_long_running
            )

        except Exception as e:
            error_msg = f'节点 {node_info.get("name", node_info["host"])}: 执行异常 - {e}'
            logger.error(error_msg, exc_info=True)
            ExecutionNodeModel.update_failed(node_exec_id, error_msg)
        finally:
            if ssh:
                try:
                    ssh.close()
                except Exception:
                    pass

    @staticmethod
    def _poll_node(execution_id, node_exec_id, ssh, pid, timeout, remote_dir, node_info, is_long_running=False):
        """轮询远端进程状态（短运行5s/长运行30s，长运行支持断连容错）"""
        start_time = time.time()
        node_name = node_info.get('name', node_info['host'])
        poll_interval = LONG_POLL_INTERVAL if is_long_running else POLL_INTERVAL

        ext_meta = ExecutionNodeModel.get_ext_meta(node_exec_id)
        consecutive_failures = ext_meta.get('consecutive_failures', 0) if ext_meta else 0

        while True:
            time.sleep(poll_interval)
            elapsed = time.time() - start_time

            # 超时检测（超时计算不受断连影响）
            if elapsed > timeout:
                ExecutionEngine._terminate_and_collect(
                    execution_id, node_exec_id, ssh, pid, timeout, remote_dir, node_name,
                    is_long_running=is_long_running
                )
                return

            # === 连接健康检查（长运行模式）===
            if is_long_running:
                try:
                    ExecutionEngine._health_check_and_reconnect(ssh, node_name)
                except Exception:
                    consecutive_failures += 1
                    ExecutionNodeModel.update_ext_meta(node_exec_id, {'consecutive_failures': consecutive_failures})
                    ScriptExecutionModel.append_progress_log(
                        execution_id,
                        f'节点 {node_name}: SSH 连接不可达（连续第 {consecutive_failures} 轮），重试中'
                    )
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        ExecutionNodeModel.update_failed(
                            node_exec_id,
                            f'SSH 连续 {MAX_CONSECUTIVE_FAILURES} 轮不可达，无法继续监控进程 PID={pid}'
                        )
                        return
                    continue

            # === 进程存活检测 ===
            try:
                rc, output = ssh.run_command(f'ps -p {pid} -o pid=', timeout=10)

                # 连接恢复正常，重置失败计数
                if is_long_running and consecutive_failures > 0:
                    ScriptExecutionModel.append_progress_log(
                        execution_id,
                        f'节点 {node_name}: SSH 连接恢复（之前连续 {consecutive_failures} 轮不可达）'
                    )
                    consecutive_failures = 0
                    ExecutionNodeModel.update_ext_meta(node_exec_id, {'consecutive_failures': 0})

                if rc != 0:
                    # 进程已结束 → 采集结果
                    ExecutionEngine._collect_results(
                        execution_id, node_exec_id, ssh, pid, remote_dir, node_name, 'completed',
                        is_long_running=is_long_running
                    )
                    return

                # 进程存活 → 检查 exit_code 文件是否已写入
                # （wrapper 在 sync 阶段可能卡住很久，但脚本实际已完成）
                try:
                    ec_rc, ec_out = ssh.run_command(f'cat {remote_dir}/exit_code 2>/dev/null', timeout=5)
                    if ec_rc == 0 and ec_out.strip():
                        # exit_code 文件存在 → 脚本已完成，直接采集结果
                        logger.info(f'节点 {node_name}: exit_code 文件已存在({ec_out.strip()})，脚本完成但 wrapper 未退出，直接采集')
                        # 终止 wrapper（可能卡在 sync）
                        try:
                            ssh.run_command(f'kill -15 {pid}', timeout=5)
                        except Exception:
                            pass
                        ExecutionEngine._collect_results(
                            execution_id, node_exec_id, ssh, pid, remote_dir, node_name, 'completed',
                            is_long_running=is_long_running
                        )
                        return
                except Exception:
                    pass  # exit_code 文件不存在，继续正常轮询

                # 进程存活 → 执行增量日志采集（短运行也需要实时输出）
                ExecutionEngine._collect_incremental_log(
                    execution_id, node_exec_id, ssh, remote_dir, node_name
                )

            except Exception as e:
                if is_long_running:
                    logger.warning(f'节点 {node_name} SSH 命令执行失败: {e}')
                    consecutive_failures += 1
                    ExecutionNodeModel.update_ext_meta(node_exec_id, {'consecutive_failures': consecutive_failures})
                    if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                        ExecutionNodeModel.update_failed(
                            node_exec_id,
                            f'SSH 连续 {MAX_CONSECUTIVE_FAILURES} 轮不可达，无法继续监控进程 PID={pid}'
                        )
                        return
                else:
                    # 短运行模式：原有重试逻辑
                    logger.warning(f'节点 {node_name} SSH 轮询失败: {e}')
                    retry_ok = ExecutionEngine._retry_with_backoff(
                        lambda: ssh.run_command(f'ps -p {pid} -o pid=', timeout=10),
                        max_retries=SSH_MAX_RETRIES,
                        base_delay=SSH_BASE_DELAY
                    )
                    if not retry_ok:
                        try:
                            ssh._ensure_connected()
                            rc, output = ssh.run_command(f'ps -p {pid} -o pid=', timeout=10)
                            if rc != 0:
                                ExecutionEngine._collect_results(
                                    execution_id, node_exec_id, ssh, pid, remote_dir, node_name, 'completed'
                                )
                                return
                        except Exception:
                            logger.error(f'节点 {node_name} SSH 完全断开，无法继续轮询')
                            ExecutionNodeModel.update_failed(
                                node_exec_id,
                                f'SSH 连接断开，无法继续监控进程 PID={pid}'
                            )
                            return

    @staticmethod
    def _terminate_and_collect(execution_id, node_exec_id, ssh, pid, timeout, remote_dir, node_name, is_long_running=False):
        """超时终止 + 采集结果

        wrapper 新 trap（记录式，不再自毁转发 SIGTERM）后，超时终止需要
        显式杀脚本：先 SIGTERM wrapper（记录信号），再对脚本进程树 SIGTERM，
        SIGTERM_WAIT 后仍存活则 SIGKILL 兜底（进程组 pgid=wrapper pid）。
        """
        try:
            # SIGTERM 前重建连接
            try:
                ssh._ensure_connected()
            except Exception:
                pass

            # ① SIGTERM wrapper（新 trap 下仅记录信号，触发不了退出）
            ssh.run_command(f'kill -15 {pid}', timeout=10)  # SIGTERM（红线 #43）
            # ② SIGTERM 整个进程组（setsid 下 wrapper pid=pgid，覆盖 script.sh 及其子进程）
            ssh.run_command(f'kill -15 -{pid} 2>/dev/null || true', timeout=10)
            ScriptExecutionModel.append_progress_log(
                execution_id,
                f'节点 {node_name}: 超过超时时间 {timeout}s，发送 SIGTERM（信号15）到 PID={pid} 及进程组'
            )
            time.sleep(SIGTERM_WAIT)

            # ③ 仍存活 → SIGKILL 兜底（FIO 已 flush，脚本级无残留数据需求）
            rc, _ = ssh.run_command(f'ps -p {pid} -o pid= 2>/dev/null', timeout=10)
            if rc == 0:
                ssh.run_command(f'kill -9 -{pid} 2>/dev/null; kill -9 {pid} 2>/dev/null || true', timeout=10)
                ScriptExecutionModel.append_progress_log(
                    execution_id, f'节点 {node_name}: SIGTERM 后进程仍存活，已 SIGKILL 兜底'
                )
                time.sleep(2)

            # 等待 wrapper 写入退出码文件（超时强杀时可能没有，读取兜底 -1）
            ExecutionEngine._wait_for_exit_code_file(ssh, remote_dir, timeout=5)

        except Exception as e:
            logger.warning(f'节点 {node_name} SIGTERM 发送失败: {e}')

        ExecutionEngine._collect_results(
            execution_id, node_exec_id, ssh, pid, remote_dir, node_name, 'timeout',
            is_long_running=is_long_running
        )

    @staticmethod
    def _collect_results(execution_id, node_exec_id, ssh, pid, remote_dir, node_name, status='completed', is_long_running=False):
        """采集执行结果（SFTP 下载 stdout/stderr + 退出码 + 输出解析）"""
        # 重建 SSH 连接（红线 #33）
        try:
            ssh._ensure_connected()
        except Exception as e:
            logger.warning(f'节点 {node_name} SSH 重连失败: {e}')

        stdout_path = os.path.join(SCRIPT_LOGS_DIR, f'{execution_id}_{node_exec_id}_stdout.log')
        stderr_path = os.path.join(SCRIPT_LOGS_DIR, f'{execution_id}_{node_exec_id}_stderr.log')

        os.makedirs(SCRIPT_LOGS_DIR, exist_ok=True)

        # === 等待退出码文件写入（wrapper trap EXIT 写文件可能有延迟） ===
        ExecutionEngine._wait_for_exit_code_file(ssh, remote_dir, timeout=5)

        # === 退出码获取（统一从 exit_code 文件读取，替代 wait PID） ===
        exit_code = ExecutionEngine._read_exit_code_file(ssh, remote_dir)

        # === 日志采集 ===
        stdout_content = ''
        try:
            stdout_content = ExecutionEngine._retry_sftp_collect(
                ssh, f'{remote_dir}/stdout.log', stdout_path
            )
        except Exception as e:
            logger.warning(f'节点 {node_name} stdout 采集失败: {e}')

        try:
            ExecutionEngine._retry_sftp_collect(
                ssh, f'{remote_dir}/stderr.log', stderr_path
            )
        except Exception as e:
            logger.warning(f'节点 {node_name} stderr 采集失败: {e}')

        # 解析输出参数（在 update 之前完成，以便写入节点级 output_values）
        output_values = None
        execution = ScriptExecutionModel.get_by_id(execution_id)
        if execution and stdout_content:
            version_info = ScriptVersionModel.get(execution['script_id'], execution['script_version'])
            if version_info and version_info.get('output_params'):
                output_values = parse_output(stdout_content, version_info['output_params'])
                ScriptExecutionModel.update_output_values(execution_id, output_values)

        # 更新 execution_nodes（含节点级 output_values）
        if status == 'timeout':
            ExecutionNodeModel.update_timeout(node_exec_id, exit_code, stdout_path, stderr_path, output_values=output_values)
        else:
            if exit_code == 0:
                ExecutionNodeModel.update_completed(node_exec_id, exit_code, stdout_path, stderr_path, output_values=output_values)
            else:
                stderr_preview = ''
                try:
                    with open(stderr_path, 'r', encoding='utf-8', errors='replace') as f:
                        stderr_preview = f.read(200)
                except Exception:
                    pass
                ExecutionNodeModel.update_failed(
                    node_exec_id,
                    f'脚本退出码={exit_code}, stderr: {stderr_preview[:100]}',
                    stdout_path=stdout_path, stderr_path=stderr_path
                )
                status = 'failed'

        ScriptExecutionModel.update_exit_code(execution_id, exit_code)

        # 清理远端临时目录（仅作用于 custom_script_ 前缀目录）
        try:
            ssh.run_command(f'rm -rf {remote_dir}', timeout=10)
        except Exception as e:
            logger.warning(f'节点 {node_name} 远端清理失败: {e}（不影响结果保存）')

        ScriptExecutionModel.append_progress_log(
            execution_id,
            f'节点 {node_name}: 日志采集完成，状态={status}'
        )

    @staticmethod
    def _health_check_and_reconnect(ssh, node_name):
        """连接健康检查 + 按需重连（覆盖 VPN 重连窗口 190 秒 — 教训 #40）"""
        try:
            ssh._ensure_connected()
            return
        except Exception:
            pass

        for attempt in range(1, SSH_MAX_RETRIES + 1):
            delay = min(SSH_BASE_DELAY * (2 ** (attempt - 1)), 60)
            logger.warning(f'节点 {node_name} SSH 重连第 {attempt} 次，{delay}s 后尝试')
            time.sleep(delay)
            try:
                ssh.close()
                ssh._full_connect()
                return
            except Exception as e:
                if attempt == SSH_MAX_RETRIES:
                    raise Exception(f'SSH 重连失败（已尝试 {SSH_MAX_RETRIES} 次）: {e}')

    @staticmethod
    def _read_exit_code_file(ssh, remote_dir):
        """SFTP 读取退出码文件（替代 wait {pid}）"""
        exit_code_path = f'{remote_dir}/exit_code'
        try:
            ssh._ensure_connected()
            content = ssh.read_file(exit_code_path)
            if content and content.strip():
                exit_code = int(content.strip())
                if -1 <= exit_code <= 255:
                    return exit_code
        except Exception as e:
            logger.warning(f'读取退出码文件失败: {e}')
        return -1

    @staticmethod
    def _wait_for_exit_code_file(ssh, remote_dir, timeout=5):
        """等待退出码文件被 wrapper 写入（SIGTERM 后 wrapper 需要 flush 时间）"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                ssh._ensure_connected()
                content = ssh.read_file(f'{remote_dir}/exit_code')
                if content and content.strip():
                    return
            except Exception:
                pass
            time.sleep(1)
        logger.warning(f'退出码文件等待超时 ({timeout}s)')

    @staticmethod
    def _retry_with_backoff(operation, max_retries=SSH_MAX_RETRIES, base_delay=SSH_BASE_DELAY):
        """SSH 操作重试（指数退避，覆盖 VPN 重连窗口约 190 秒）"""
        for attempt in range(1, max_retries + 1):
            try:
                operation()
                return True
            except Exception as e:
                if attempt == max_retries:
                    return False
                delay = min(base_delay * (2 ** (attempt - 1)), 60)
                logger.warning(f'SSH 操作失败(第{attempt}次)，{delay}s 后重试: {e}')
                time.sleep(delay)
        return False

    @staticmethod
    def _sftp_read_incremental(ssh, remote_path, offset):
        """SFTP 偏移读取远端文件增量内容（通过远端 dd 命令）"""
        rc, size_output = ssh.run_command(f'stat -c %s {remote_path} 2>/dev/null || echo 0', timeout=10)
        if rc != 0:
            return offset, ''

        try:
            file_size = int(size_output.strip())
        except ValueError:
            return offset, ''

        if file_size == 0:
            return offset, ''

        if file_size < offset:
            offset = 0
        if file_size == offset:
            return offset, ''

        incremental_size = file_size - offset
        read_size = min(incremental_size, INCREMENTAL_LOG_MAX_BYTES)
        if incremental_size > 10 * 1024 * 1024:
            logger.warning(f'增量日志过大 {incremental_size} bytes，仅采集前 {read_size} bytes: {remote_path}')

        rc, content = ssh.run_command(
            f'dd if={remote_path} bs=1 skip={offset} count={read_size} 2>/dev/null',
            timeout=30
        )

        if rc != 0 and not content:
            return offset, ''

        new_offset = offset + len(content.encode('utf-8', errors='replace'))
        return new_offset, content

    @staticmethod
    def _collect_incremental_log(execution_id, node_exec_id, ssh, remote_dir, node_name):
        """增量采集远端 stdout/stderr 日志"""
        ext_meta = ExecutionNodeModel.get_ext_meta(node_exec_id) or {}
        stdout_offset = ext_meta.get('stdout_offset', 0)
        stderr_offset = ext_meta.get('stderr_offset', 0)

        updated_meta = {}

        # === 增量采集 stdout ===
        try:
            ssh._ensure_connected()
            new_offset, content = ExecutionEngine._sftp_read_incremental(
                ssh, f'{remote_dir}/stdout.log', stdout_offset
            )
            if content:
                local_path = os.path.join(SCRIPT_LOGS_DIR, f'{execution_id}_{node_exec_id}_stdout.log')
                os.makedirs(SCRIPT_LOGS_DIR, exist_ok=True)
                with open(local_path, 'a', encoding='utf-8', errors='replace') as f:
                    f.write(content)
                # 首次写入后更新 stdout_path，让前端能实时读取
                ExecutionNodeModel.update_log_paths(node_exec_id, stdout_path=local_path)
            updated_meta['stdout_offset'] = new_offset
        except Exception as e:
            logger.warning(f'节点 {node_name} stdout 增量采集失败: {e}')
            updated_meta['stdout_offset'] = stdout_offset

        # === 增量采集 stderr ===
        try:
            ssh._ensure_connected()
            new_offset, content = ExecutionEngine._sftp_read_incremental(
                ssh, f'{remote_dir}/stderr.log', stderr_offset
            )
            if content:
                local_path = os.path.join(SCRIPT_LOGS_DIR, f'{execution_id}_{node_exec_id}_stderr.log')
                os.makedirs(SCRIPT_LOGS_DIR, exist_ok=True)
                with open(local_path, 'a', encoding='utf-8', errors='replace') as f:
                    f.write(content)
                # 首次写入后更新 stderr_path，让前端能实时读取
                ExecutionNodeModel.update_log_paths(node_exec_id, stderr_path=local_path)
            updated_meta['stderr_offset'] = new_offset
        except Exception as e:
            logger.warning(f'节点 {node_name} stderr 增量采集失败: {e}')
            updated_meta['stderr_offset'] = stderr_offset

        ExecutionNodeModel.update_ext_meta(node_exec_id, updated_meta)

    @staticmethod
    def _retry_sftp_collect(ssh, remote_path, local_path, max_retries=SFTP_MAX_RETRIES):
        """SFTP 采集重试：每次重建 SSH 连接（红线 #33）"""
        last_error = None
        for attempt in range(1, max_retries + 1):
            try:
                ssh._ensure_connected()
                content = ssh.read_file(remote_path)
                if content:
                    with open(local_path, 'w', encoding='utf-8', errors='replace') as f:
                        f.write(content)
                    return content
            except Exception as e:
                last_error = e
                if attempt < max_retries:
                    time.sleep(5)
        raise last_error or Exception('SFTP 采集失败')

    @staticmethod
    def _aggregate_execution_status(execution_id):
        """汇总所有节点状态 → 整体状态"""
        node_execs = ExecutionNodeModel.get_by_execution(execution_id)
        if not node_execs:
            ScriptExecutionModel.update_status(execution_id, 'failed', '没有节点执行记录')
            return

        statuses = [ne['status'] for ne in node_execs]

        # 全部 completed
        if all(s == 'completed' for s in statuses):
            ScriptExecutionModel.update_status(execution_id, 'completed')
        # 全部 failed
        elif all(s == 'failed' for s in statuses):
            ScriptExecutionModel.update_status(execution_id, 'failed', '所有节点执行失败')
        # 全部 timeout
        elif all(s == 'timeout' for s in statuses):
            ScriptExecutionModel.update_status(execution_id, 'timeout', '所有节点执行超时')
        # 混合状态
        elif any(s == 'failed' for s in statuses):
            fail_count = sum(1 for s in statuses if s == 'failed')
            ScriptExecutionModel.update_status(execution_id, 'partial_failed', f'{fail_count}/{len(statuses)} 个节点执行失败')
        elif any(s == 'timeout' for s in statuses):
            timeout_count = sum(1 for s in statuses if s == 'timeout')
            ScriptExecutionModel.update_status(execution_id, 'partial_failed', f'{timeout_count}/{len(statuses)} 个节点执行超时')
        elif any(s == 'collect_failed' for s in statuses):
            ScriptExecutionModel.update_status(execution_id, 'collect_failed', '部分节点日志采集失败')
        else:
            # 其他混合状态
            ScriptExecutionModel.update_status(execution_id, 'partial_failed', '部分节点状态异常')

        ScriptExecutionModel.append_progress_log(
            execution_id,
            f'执行汇总: 节点状态={", ".join(f"{s}={statuses.count(s)}" for s in set(statuses))}'
        )

    @staticmethod
    def cancel_execution(execution_id):
        """取消执行"""
        execution = ScriptExecutionModel.get_by_id(execution_id)
        if not execution:
            return False, '执行不存在'
        if execution['status'] not in ('pending', 'running'):
            return False, f'执行状态为 {execution["status"]}，无法取消'

        # 对每个 running 节点发送 SIGTERM
        node_execs = ExecutionNodeModel.get_by_execution(execution_id)
        for ne in node_execs:
            if ne['status'] == 'running' and ne.get('pid'):
                try:
                    node_info = NodeModel.get_by_id(ne['node_id'])
                    if node_info:
                        ssh = build_ssh_from_node(node_info)
                        try:
                            ssh.run_command(f'kill -15 {ne["pid"]}', timeout=10)  # SIGTERM（红线 #43）
                            time.sleep(SIGTERM_WAIT)
                            remote_dir = f'/tmp/custom_script_{execution_id}'
                            ext_meta = ExecutionNodeModel.get_ext_meta(ne['id'])
                            is_long = bool(ext_meta and ext_meta.get('is_long_running'))
                            ExecutionEngine._collect_results(
                                execution_id, ne['id'], ssh, ne['pid'], remote_dir,
                                node_info.get('name', node_info['host']), 'cancelled',
                                is_long_running=is_long
                            )
                        finally:
                            ssh.close()
                except Exception as e:
                    logger.warning(f'取消执行节点 {ne["node_id"]} 失败: {e}')
                    ExecutionNodeModel.update_cancelled(ne['id'])

            elif ne['status'] == 'pending':
                ExecutionNodeModel.update_cancelled(ne['id'])

        ScriptExecutionModel.update_status(execution_id, 'cancelled')
        ScriptExecutionModel.append_progress_log(
            execution_id, '用户取消执行，发送 SIGTERM（信号15）'
        )
        return True, None

    @staticmethod
    def force_stop_execution(execution_id):
        """强制停止执行：杀掉远端进程并删除所有远端文件（脚本目录 + FIO 二进制），不采集数据"""
        execution = ScriptExecutionModel.get_by_id(execution_id)
        if not execution:
            return False, '执行不存在'
        allowed = ('pending', 'running')
        if execution['status'] not in allowed:
            return False, f'执行状态为 {execution["status"]}，无法强制停止'

        ScriptExecutionModel.update_status(execution_id, 'force_stopping')

        node_execs = ExecutionNodeModel.get_by_execution(execution_id)
        for ne in node_execs:
            if ne['status'] in ('running', 'pending'):
                try:
                    node_info = NodeModel.get_by_id(ne['node_id'])
                    if not node_info:
                        continue
                    ssh = build_ssh_from_node(node_info)
                    try:
                        if ne['status'] == 'running' and ne.get('pid'):
                            ssh.run_command(f'kill -15 {ne["pid"]} || true', timeout=10)
                            time.sleep(3)
                            ssh.run_command(f'kill -9 {ne["pid"]} || true', timeout=10)

                        remote_dir = f'/tmp/custom_script_{execution_id}'
                        ssh.run_command(f'rm -rf {remote_dir}', timeout=15)
                        ssh.run_command(f'rm -f {FIO_REMOTE_PATH}', timeout=10)
                        logger.info(f'强制停止: 节点 {node_info.get("name", node_info["host"])} 已清理远端文件')
                    finally:
                        ssh.close()
                except Exception as e:
                    logger.warning(f'强制停止节点 {ne["node_id"]} 失败: {e}')

            ExecutionNodeModel.update_cancelled(ne['id'])

        ScriptExecutionModel.update_status(execution_id, 'force_stopped')
        ScriptExecutionModel.append_progress_log(
            execution_id, '用户强制停止执行，远端资源已清理'
        )
        return True, None

    @staticmethod
    def check_fio_conflicts(node_ids):
        """检查节点是否有 running 的 FIO 任务"""
        conflicts = []
        for nid in node_ids:
            node = NodeModel.get_by_id(nid)
            if not node:
                continue
            # 查询 sub_tasks 是否有 running 状态的记录
            try:
                from models.database import get_db_connection
                conn = get_db_connection()
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, task_id, status FROM sub_tasks WHERE node_id = ? AND status IN ('running', 'pending') LIMIT 5",
                    (nid,)
                )
                running_tasks = cursor.fetchall()
                conn.close()
                if running_tasks:
                    for rt in running_tasks:
                        conflicts.append({
                            'node_id': nid,
                            'node_name': node.get('name', ''),
                            'task_info': f'FIO子任务ID={rt["id"]}, 状态={rt["status"]}'
                        })
            except Exception:
                pass
        return conflicts

    @staticmethod
    def check_script_conflicts(node_ids):
        """检查节点是否有 running 的自定义脚本"""
        conflicts = []
        for nid in node_ids:
            if ExecutionNodeModel.has_running_by_node(nid):
                node = NodeModel.get_by_id(nid)
                conflicts.append({
                    'node_id': nid,
                    'node_name': node.get('name', '') if node else '',
                    'task_info': '该节点有正在运行的自定义脚本'
                })
        return conflicts
