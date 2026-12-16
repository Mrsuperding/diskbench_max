# -*- coding: utf-8 -*-
"""
自定义脚本路由 — 脚本管理 API + 执行 API + 页面路由
"""
import os
import json
import threading
import functools
from datetime import datetime
from flask import Blueprint, render_template, request, jsonify, send_file

from models import NodeModel
from models.custom_script import CustomScriptModel
from models.script_execution import ScriptExecutionModel
from models.execution_node import ExecutionNodeModel
from models.script_version import ScriptVersionModel
from services.custom_script.script_manager import ScriptManager
from services.custom_script.execution_engine import ExecutionEngine
from config import SCRIPT_LOGS_DIR

custom_scripts_bp = Blueprint('custom_scripts', __name__)


def catch_errors(f):
    """统一异常捕获装饰器：捕获未处理异常并返回 JSON 错误响应"""
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        try:
            return f(*args, **kwargs)
        except Exception as e:
            return _json_response(False, error=str(e))
    return wrapper


def _json_response(success, data=None, error=None):
    """统一响应格式"""
    resp = {'success': success}
    if data is not None:
        resp['data'] = data
    if error is not None:
        resp['error'] = error
    return jsonify(resp)


# ============================================================
# 脚本管理 API
# ============================================================

@custom_scripts_bp.route('/api/custom-scripts', methods=['GET'])
def api_list_scripts():
    """脚本列表（分页，支持按空间过滤）"""
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    workspace_id = request.args.get('workspace_id', type=int)
    keyword = request.args.get('keyword', '').strip()
    result = ScriptManager.list_scripts(page=page, per_page=per_page, workspace_id=workspace_id, keyword=keyword if keyword else None)
    return _json_response(True, data=result)


@custom_scripts_bp.route('/api/custom-scripts', methods=['POST'])
def api_create_script():
    """创建脚本（支持 JSON 粘贴内容和 form-data 上传）"""
    content_type = request.content_type or ''

    if 'application/json' in content_type:
        data = request.get_json() or {}
        name = data.get('name', '')
        description = data.get('description', '')
        script_content = data.get('content', '')
        input_params = data.get('input_params', [])
        output_params = data.get('output_params', [])
        workspace_id = data.get('workspace_id')
        if isinstance(script_content, str):
            file_content = script_content.encode('utf-8')
        else:
            file_content = script_content
    else:
        name = request.form.get('name', '')
        description = request.form.get('description', '')
        workspace_id = request.form.get('workspace_id', type=int)
        script_content = request.form.get('content', '')
        if script_content:
            file_content = script_content.encode('utf-8')
        else:
            file = request.files.get('file')
            if file and file.filename:
                file_content = file.read()
            else:
                return _json_response(False, error='请输入脚本内容')
        input_params_str = request.form.get('input_params', '[]')
        output_params_str = request.form.get('output_params', '[]')
        try:
            input_params = json.loads(input_params_str) if input_params_str else []
        except json.JSONDecodeError:
            return _json_response(False, error='输入参数定义格式错误')
        try:
            output_params = json.loads(output_params_str) if output_params_str else []
        except json.JSONDecodeError:
            return _json_response(False, error='输出参数定义格式错误')

    if not file_content:
        return _json_response(False, error='请输入脚本内容')

    script_id, result = ScriptManager.create_script(
        name, description, file_content, input_params, output_params, workspace_id=workspace_id
    )
    if script_id is None:
        return _json_response(False, error=result)

    return _json_response(True, data={'id': script_id, 'version': result})


@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>', methods=['GET'])
def api_get_script(script_id):
    """脚本详情（自动附带最新版本脚本内容）"""
    script = ScriptManager.get_script(script_id)
    if not script:
        return _json_response(False, error='脚本不存在')
    # 自动读取最新版本脚本内容
    if script.get('latest_version') and script['latest_version'].get('id'):
        content = ScriptVersionModel.get_content(script['latest_version']['id'])
        script['content'] = content or ''
    else:
        script['content'] = ''
    return _json_response(True, data=script)


@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>', methods=['PUT'])
def api_update_script(script_id):
    """更新脚本（支持 JSON 粘贴和 form-data）"""
    content_type = request.content_type or ''

    if 'application/json' in content_type:
        data = request.get_json() or {}
        file_content = data.get('content')
        if isinstance(file_content, str):
            file_content = file_content.encode('utf-8')
        description = data.get('description')
        name = data.get('name')
        input_params = data.get('input_params')
        output_params = data.get('output_params')
        workspace_id = data.get('workspace_id')
    else:
        file = request.files.get('file')
        script_content = request.form.get('content', '')
        if script_content:
            file_content = script_content.encode('utf-8')
        elif file and file.filename:
            file_content = file.read()
        else:
            file_content = None
        description = request.form.get('description')
        name = request.form.get('name')
        workspace_id_str = request.form.get('workspace_id')
        workspace_id = int(workspace_id_str) if workspace_id_str else None
        input_params_str = request.form.get('input_params')
        output_params_str = request.form.get('output_params')
        try:
            input_params = json.loads(input_params_str) if input_params_str else None
        except json.JSONDecodeError:
            return _json_response(False, error='输入参数定义格式错误')
        try:
            output_params = json.loads(output_params_str) if output_params_str else None
        except json.JSONDecodeError:
            return _json_response(False, error='输出参数定义格式错误')

    result_id, result = ScriptManager.update_script(
        script_id, file_content=file_content, description=description,
        input_params=input_params, output_params=output_params, workspace_id=workspace_id, name=name
    )
    if result_id is None:
        return _json_response(False, error=result)

    return _json_response(True, data={'script_id': result_id, 'version': result})


@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>', methods=['DELETE'])
def api_delete_script(script_id):
    """删除脚本"""
    ok, err = ScriptManager.delete_script(script_id)
    if not ok:
        return _json_response(False, error=err)
    return _json_response(True, data={'deleted': True})


@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>/clone', methods=['POST'])
def api_clone_script(script_id):
    """克隆脚本（含所有版本和文件）"""
    new_script_id, result = ScriptManager.clone_script(script_id)
    if new_script_id is None:
        return _json_response(False, error=result)
    return _json_response(True, data={'script_id': new_script_id, 'version': result})


@custom_scripts_bp.route('/api/custom-scripts/batch_delete', methods=['POST'])
def api_batch_delete_scripts():
    """批量删除脚本"""
    data = request.get_json() or {}
    ids = data.get('ids', [])
    if not ids:
        return _json_response(False, error='未选择脚本')
    deleted = 0
    skipped = 0
    errors = []
    for sid in ids:
        ok, err = ScriptManager.delete_script(sid)
        if ok:
            deleted += 1
        else:
            skipped += 1
            errors.append(f'ID={sid}: {err}')
    return _json_response(True, data={'deleted': deleted, 'skipped': skipped, 'errors': errors})


@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>/versions', methods=['GET'])
def api_list_versions(script_id):
    """版本列表"""
    versions = ScriptManager.list_versions(script_id)
    return _json_response(True, data={'versions': versions})


@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>/versions/<int:ver>', methods=['GET'])
def api_get_version(script_id, ver):
    """版本详情（含脚本内容预览）"""
    version = ScriptManager.get_version(script_id, ver)
    if not version:
        return _json_response(False, error='版本不存在')
    # 读取脚本内容
    content = ScriptVersionModel.get_content(version['id'])
    version['content_preview'] = content[:5000] if content else ''
    return _json_response(True, data=version)


# ============================================================
# 脚本执行 API
# ============================================================

@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>/execute', methods=['POST'])
def api_execute_script(script_id):
    """提交执行"""
    data = request.get_json() or {}
    name = data.get('name', '')
    node_ids = data.get('node_ids', [])
    target_ips = data.get('target_ips', [])
    script_version = data.get('script_version')
    input_values = data.get('input_values', {})
    timeout = data.get('timeout', 300)
    execution_mode = data.get('execution_mode', 'parallel')
    auto_start = data.get('auto_start', True)
    upload_fio = data.get('upload_fio', False)
    node_configs = data.get('node_configs')

    if not script_version:
        latest = ScriptVersionModel.get_latest(script_id)
        if latest:
            script_version = latest['version']
        else:
            return _json_response(False, error='脚本没有任何版本')

    # target_ips → 查找对应 node_id
    if target_ips and not node_ids:
        all_nodes = NodeModel.get_all()
        ip_set = set(target_ips)
        node_ids = [n['id'] for n in all_nodes if n['host'] in ip_set]
        if not node_ids:
            return _json_response(False, error='未找到匹配的目标节点')

    execution_id, err = ExecutionEngine.submit_execution(
        name, script_id, script_version, node_ids, input_values, timeout, execution_mode,
        auto_start=auto_start, upload_fio=upload_fio, node_configs=node_configs
    )
    if execution_id is None:
        return _json_response(False, error=err)

    return _json_response(True, data={'execution_id': execution_id})


@catch_errors
@custom_scripts_bp.route('/api/script-executions/batch_delete', methods=['POST'])
def api_batch_delete_executions():
    """批量删除执行记录"""
    data = request.get_json() or {}
    ids = data.get('ids', [])
    if not ids or not isinstance(ids, list):
        return _json_response(False, error='未选择执行记录')
    result = ScriptExecutionModel.batch_delete(ids)
    return _json_response(True, data=result)


@custom_scripts_bp.route('/api/script-executions', methods=['GET'])
def api_list_executions():
    """执行列表（筛选+分页）"""
    script_id = request.args.get('script_id', type=int)
    status = request.args.get('status')
    from_date = request.args.get('from_date')
    to_date = request.args.get('to_date')
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)

    result = ScriptExecutionModel.list_all(
        script_id=script_id, status=status,
        from_date=from_date, to_date=to_date,
        page=page, per_page=per_page
    )
    return _json_response(True, data=result)


@custom_scripts_bp.route('/api/script-executions/<int:execution_id>', methods=['GET'])
def api_get_execution(execution_id):
    """执行详情（含节点信息和输出参数值）"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return _json_response(False, error='执行不存在')

    nodes = ExecutionNodeModel.get_by_execution(execution_id)
    execution['nodes'] = nodes
    return _json_response(True, data=execution)


@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/cancel', methods=['POST'])
def api_cancel_execution(execution_id):
    """取消执行"""
    ok, err = ExecutionEngine.cancel_execution(execution_id)
    if not ok:
        return _json_response(False, error=err)
    return _json_response(True, data={'cancelled': True})


@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/force_stop', methods=['POST'])
def api_force_stop_execution(execution_id):
    """强制停止执行：杀掉远端进程并删除所有远端文件"""
    ok, err = ExecutionEngine.force_stop_execution(execution_id)
    if not ok:
        return _json_response(False, error=err)
    return _json_response(True, data={'force_stopped': True})


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/log/<int:node_id>/<type>', methods=['GET'])
def api_get_log(execution_id, node_id, type):
    """获取日志（type=stdout/stderr）"""
    if type not in ('stdout', 'stderr'):
        return _json_response(False, error='日志类型必须为 stdout 或 stderr')

    node_execs = ExecutionNodeModel.get_by_execution(execution_id)
    target = None
    for ne in node_execs:
        if ne['node_id'] == node_id:
            target = ne
            break

    if not target:
        return _json_response(False, error='该节点没有执行记录')

    log_path = target.get(f'{type}_path')

    # 回退：尝试从增量采集的本地文件读取
    if not log_path or not os.path.isfile(log_path):
        node_exec_id = target['id']
        fallback_path = os.path.join(
            SCRIPT_LOGS_DIR, f'{execution_id}_{node_exec_id}_{type}.log'
        )
        if os.path.isfile(fallback_path):
            log_path = fallback_path

    if not log_path or not os.path.isfile(log_path):
        return _json_response(False, error='日志文件不存在')

    file_size = os.path.getsize(log_path)
    # 超过 10MB 仅返回前 1MB
    max_preview = 1 * 1024 * 1024
    if file_size > 10 * 1024 * 1024:
        with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read(max_preview)
        return _json_response(True, data={
            'content': content,
            'truncated': True,
            'total_size': file_size,
            'preview_size': max_preview
        })

    with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
        content = f.read()
    return _json_response(True, data={'content': content, 'truncated': False})


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/compare', methods=['GET'])
def api_compare_executions(execution_id):
    """执行对比"""
    exec_ids_str = request.args.get('exec_ids', '')
    if not exec_ids_str:
        return _json_response(False, error='请提供 exec_ids 参数')

    try:
        exec_ids = [int(x.strip()) for x in exec_ids_str.split(',') if x.strip()]
    except ValueError:
        return _json_response(False, error='exec_ids 格式错误')

    comparisons = []
    for eid in exec_ids:
        execution = ScriptExecutionModel.get_by_id(eid)
        if execution:
            comparisons.append(execution)

    return _json_response(True, data={'comparisons': comparisons})


@custom_scripts_bp.route('/api/custom-scripts/<int:script_id>/conflicts', methods=['GET'])
def api_check_conflicts(script_id):
    """检查节点 FIO 冲突"""
    node_ids_str = request.args.get('node_ids', '')
    if not node_ids_str:
        return _json_response(True, data={'conflicts': []})

    try:
        node_ids = [int(x.strip()) for x in node_ids_str.split(',') if x.strip()]
    except ValueError:
        return _json_response(False, error='node_ids 格式错误')

    conflicts = ExecutionEngine.check_fio_conflicts(node_ids)
    return _json_response(True, data={'conflicts': conflicts})


# ============================================================
# 辅助函数（重新运行 + 增加节点）
# ============================================================

def _generate_rerun_name(original_name):
    """生成重新运行名称：{原名称}_rerun_{时间戳}，总长度 ≤ 64"""
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    suffix = f'_rerun_{timestamp}'
    max_base_len = 64 - len(suffix)
    base = original_name[:max_base_len] if len(original_name) > max_base_len else original_name
    return base + suffix


def _check_all_conflicts(node_ids):
    """检查节点上的运行中任务冲突（FIO + 自定义脚本）"""
    conflicts = []

    fio_conflicts = ExecutionEngine.check_fio_conflicts(node_ids)
    for c in fio_conflicts:
        c['conflict_type'] = 'fio'
    conflicts.extend(fio_conflicts)

    for nid in node_ids:
        if ExecutionNodeModel.has_running_by_node(nid):
            node = NodeModel.get_by_id(nid)
            conflicts.append({
                'node_id': nid,
                'node_name': node.get('name', '') if node else '',
                'conflict_type': 'custom_script',
                'task_info': '有正在运行的自定义脚本执行'
            })

    return conflicts


def _save_addon_script(execution_id, file_content):
    """保存增加节点的临时脚本文件"""
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    filename = f'{execution_id}_addon_{timestamp}.sh'
    filepath = os.path.join(SCRIPT_LOGS_DIR, filename)
    os.makedirs(SCRIPT_LOGS_DIR, exist_ok=True)
    with open(filepath, 'wb') as f:
        f.write(file_content)
    return filepath


def _build_version_info_from_addon_script(script_path):
    """从增加节点上传的脚本构建 version_info（兼容 _run_on_node 参数格式）"""
    return {
        'file_path': script_path,
        'output_params': [],
    }


def _run_addon_node(execution_id, node_exec_id, node_id, version_info, input_values, timeout, upload_fio=False):
    """单节点增加执行（复用 ExecutionEngine._run_on_node）"""
    node_info = NodeModel.get_by_id(node_id)
    if not node_info:
        ExecutionNodeModel.update_failed(node_exec_id, f'节点信息不存在: ID={node_id}')
        return
    ExecutionEngine._run_on_node(
        execution_id, node_exec_id, node_info, version_info, input_values, timeout, upload_fio
    )



# ============================================================
# 重新运行 + 增加节点 API
# ============================================================

@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/rerun', methods=['POST'])
def api_rerun_execution(execution_id):
    """重新运行：基于原执行配置创建全新执行记录"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return _json_response(False, error='执行不存在')

    script = CustomScriptModel.get_by_id(execution['script_id'])
    if not script:
        return _json_response(False, error='原脚本已被删除，无法重新运行')

    version_info = ScriptVersionModel.get(execution['script_id'], execution['script_version'])
    if not version_info:
        return _json_response(False, error='脚本版本文件缺失，无法重新运行')

    force = False
    if request.is_json:
        force = request.get_json(silent=True).get('force', False)

    node_ids = [ne['node_id'] for ne in ExecutionNodeModel.get_by_execution(execution_id)]

    # 复用原执行的节点级配置覆盖
    node_configs = {}
    for ne in ExecutionNodeModel.get_by_execution(execution_id):
        cfg = {}
        if ne.get('script_id'):
            cfg['script_id'] = ne['script_id']
        if ne.get('input_values'):
            cfg['input_values'] = ne['input_values']
        if ne.get('upload_fio') is not None:
            cfg['upload_fio'] = ne['upload_fio']
        if cfg:
            node_configs[str(ne['node_id'])] = cfg

    if not force:
        conflicts = _check_all_conflicts(node_ids)
        if conflicts:
            return _json_response(True, data={'conflicts': conflicts, 'need_confirm': True})

    new_name = _generate_rerun_name(execution['name'])
    new_exec_id, err = ExecutionEngine.submit_execution(
        new_name, execution['script_id'], execution['script_version'],
        node_ids, execution['input_values'], execution['timeout'],
        execution.get('execution_mode', 'parallel'),
        auto_start=False, upload_fio=execution.get('upload_fio', False),
        node_configs=node_configs if node_configs else None
    )
    if err:
        return _json_response(False, error=err)

    return _json_response(True, data={'execution_id': new_exec_id})


@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/name', methods=['PATCH'])
def api_update_execution_name(execution_id):
    """修改执行记录名称"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return _json_response(False, error='执行不存在')

    data = request.get_json(silent=True) or {}
    name = data.get('name', '').strip()
    if not name:
        return _json_response(False, error='名称不能为空')
    if len(name) > 128:
        return _json_response(False, error='名称长度不能超过128个字符')

    from services.custom_script.param_validator import NAME_PATTERN
    if not NAME_PATTERN.match(name):
        return _json_response(False, error='名称仅支持中文、英文字母、数字、下划线和连字符')

    old_name = execution['name']
    ScriptExecutionModel.update_name(execution_id, name)
    ScriptExecutionModel.append_progress_log(execution_id, f'执行名称已修改: "{old_name}" → "{name}"')
    return _json_response(True, data={'updated': True})


def _generate_clone_name(original_name):
    """生成克隆名称：{原名称}_clone_{时间戳}，总长≤64"""
    from datetime import datetime
    ts = datetime.now().strftime('%H%M%S')
    suffix = f'_clone_{ts}'
    max_len = 64 - len(suffix)
    if len(original_name) > max_len:
        original_name = original_name[:max_len]
    return original_name + suffix


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/clone', methods=['POST'])
def api_clone_execution(execution_id):
    """克隆执行记录：复制全部配置，创建 pending 新执行（不自动启动）"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return _json_response(False, error='执行不存在')

    script = CustomScriptModel.get_by_id(execution['script_id'])
    if not script:
        return _json_response(False, error='原脚本已被删除，无法克隆')

    version_info = ScriptVersionModel.get(execution['script_id'], execution['script_version'])
    if not version_info:
        return _json_response(False, error='脚本版本文件缺失，无法克隆')

    data = request.get_json(silent=True) or {}
    force = data.get('force', False)

    node_ids = [ne['node_id'] for ne in ExecutionNodeModel.get_by_execution(execution_id)]
    node_configs = {}
    for ne in ExecutionNodeModel.get_by_execution(execution_id):
        cfg = {}
        if ne.get('script_id'):
            cfg['script_id'] = ne['script_id']
        if ne.get('input_values'):
            cfg['input_values'] = ne['input_values']
        if ne.get('upload_fio') is not None:
            cfg['upload_fio'] = ne['upload_fio']
        if cfg:
            node_configs[str(ne['node_id'])] = cfg

    if not force:
        conflicts = _check_all_conflicts(node_ids)
        if conflicts:
            return _json_response(True, data={'conflicts': conflicts, 'need_confirm': True})

    clone_name = _generate_clone_name(execution['name'])
    new_exec_id, err = ExecutionEngine.submit_execution(
        clone_name, execution['script_id'], execution['script_version'],
        node_ids, execution['input_values'], execution['timeout'],
        execution.get('execution_mode', 'parallel'),
        auto_start=False, upload_fio=execution.get('upload_fio', False),
        node_configs=node_configs if node_configs else None
    )
    if err:
        return _json_response(False, error=err)

    ScriptExecutionModel.append_progress_log(new_exec_id, f'从执行 #{execution_id} 克隆')

    for ne in ExecutionNodeModel.get_by_execution(new_exec_id):
        node = NodeModel.get_by_id(ne['node_id'])
        if not node or node.get('ssh_status') not in ('available', 'online', 'unknown'):
            ScriptExecutionModel.append_progress_log(
                new_exec_id,
                f'节点 {ne["node_id"]} 不可用: {node.get("name", ne["node_id"]) if node else "不存在"}'
            )

    return _json_response(True, data={'execution_id': new_exec_id})


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/add-nodes', methods=['POST'])
def api_add_nodes(execution_id):
    """增加节点：在当前执行下追加新节点执行记录"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return _json_response(False, error='执行不存在')

    node_ids_str = request.form.get('node_ids', '[]')
    try:
        node_ids = json.loads(node_ids_str)
    except (json.JSONDecodeError, TypeError):
        return _json_response(False, error='node_ids 格式错误')
    if not node_ids:
        return _json_response(False, error='请至少选择一个目标节点')

    existing_node_ids = {ne['node_id'] for ne in ExecutionNodeModel.get_by_execution(execution_id)}
    duplicate_ids = set(node_ids) & existing_node_ids
    if duplicate_ids:
        return _json_response(False, error=f'节点 {duplicate_ids} 已在当前执行中')

    for nid in node_ids:
        node = NodeModel.get_by_id(nid)
        if not node:
            return _json_response(False, error=f'节点不存在: ID={nid}')
        if node.get('ssh_status') not in ('available', 'online'):
            return _json_response(False, error=f'节点不可用: {node.get("name", nid)}')

    script_id = request.form.get('script_id', type=int)
    if script_id:
        version = ScriptVersionModel.get_latest(script_id)
        if not version or not version.get('file_path'):
            return _json_response(False, error='脚本或脚本版本不存在')
        addon_script_path = version['file_path']
    else:
        script_file = request.files.get('script_file')
        if not script_file:
            return _json_response(False, error='请选择脚本或上传脚本文件')
        file_content = script_file.read()
        if not script_file.filename.endswith('.sh'):
            return _json_response(False, error='仅支持 .sh 文件')
        if len(file_content) > 1024 * 1024:
            return _json_response(False, error='脚本文件大小超过 1MB 限制')
        if not file_content.strip():
            return _json_response(False, error='脚本文件内容不能为空')
        addon_script_path = _save_addon_script(execution_id, file_content)

    execution_mode = request.form.get('execution_mode', 'parallel')

    node_configs_str = request.form.get('node_configs', '{}')
    try:
        node_configs = json.loads(node_configs_str) if node_configs_str else {}
    except (json.JSONDecodeError, TypeError):
        node_configs = {}

    added_nodes = []
    max_sort = ExecutionNodeModel.get_max_sort_order(execution_id)
    for idx, nid in enumerate(node_ids):
        cfg = node_configs.get(str(nid)) or node_configs.get(nid)
        if cfg:
            node_exec_id = ExecutionNodeModel.create(
                execution_id, nid,
                script_id=cfg.get('script_id'),
                input_values=cfg.get('input_values'),
                upload_fio=cfg.get('upload_fio'),
                sort_order=max_sort + (idx + 1) * 10,
            )
        else:
            node_exec_id = ExecutionNodeModel.create(execution_id, nid, sort_order=max_sort + (idx + 1) * 10)
        node = NodeModel.get_by_id(nid)
        added_nodes.append({
            'node_exec_id': node_exec_id,
            'node_id': nid,
            'node_name': node.get('name', '') if node else '',
            'status': 'pending'
        })

    node_names = ', '.join(an['node_name'] for an in added_nodes)
    ScriptExecutionModel.append_progress_log(
        execution_id, f'增加节点: {node_names}（待手动确认启动）'
    )

    return _json_response(True, data={
        'added_nodes': [{'node_id': an['node_id'], 'node_name': an['node_name'], 'status': 'pending', 'sort_order': an.get('sort_order', 0)} for an in added_nodes]
    })


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/start-addon-nodes', methods=['POST'])
def api_start_addon_nodes(execution_id):
    """启动新增的 pending 节点（手动确认后调用）"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return _json_response(False, error='执行不存在')

    data = request.get_json(silent=True) or {}
    force = data.get('force', False)

    pending_nodes = [ne for ne in ExecutionNodeModel.get_by_execution(execution_id) if ne['status'] == 'pending']
    if not pending_nodes:
        return _json_response(False, error='没有待启动的新增节点')

    pending_node_ids = [ne['node_id'] for ne in pending_nodes]
    if not force:
        conflicts = _check_all_conflicts(pending_node_ids)
        if conflicts:
            return _json_response(True, data={'need_confirm': True, 'conflicts': conflicts})

    for ne in pending_nodes:
        node = NodeModel.get_by_id(ne['node_id'])
        if not node or node.get('ssh_status') not in ('available', 'online', 'unknown'):
            return _json_response(False, error=f'节点不可用: {node.get("name", ne["node_id"]) if node else ne["node_id"]}')

    if execution['status'] != 'running':
        ScriptExecutionModel.update_status(execution_id, 'running')

    execution_mode = execution.get('execution_mode', 'parallel')

    def _do_dispatch():
        if execution_mode == 'serial':
            for ne in sorted(pending_nodes, key=lambda x: x.get('sort_order', 0)):
                ExecutionEngine._run_on_node(
                    execution_id, ne['id'], NodeModel.get_by_id(ne['node_id']),
                    _resolve_version_info(execution, ne),
                    _resolve_input_values(execution, ne),
                    execution['timeout'],
                    _resolve_upload_fio(execution, ne)
                )
        else:
            threads = []
            for ne in pending_nodes:
                t = threading.Thread(
                    target=ExecutionEngine._run_on_node,
                    args=(execution_id, ne['id'], NodeModel.get_by_id(ne['node_id']),
                          _resolve_version_info(execution, ne),
                          _resolve_input_values(execution, ne),
                          execution['timeout'],
                          _resolve_upload_fio(execution, ne)),
                    daemon=True
                )
                t.start()
                threads.append(t)
            for t in threads:
                t.join()
        ExecutionEngine._aggregate_execution_status(execution_id)

    t = threading.Thread(target=_do_dispatch, daemon=True)
    t.start()

    ScriptExecutionModel.append_progress_log(execution_id, f'启动新增节点: {len(pending_nodes)} 个')
    return _json_response(True, data={'started': True, 'started_count': len(pending_nodes)})


def _resolve_version_info(execution, node_exec):
    """解析节点级版本信息"""
    from models.script_version import ScriptVersionModel
    sid = node_exec.get('script_id') or execution['script_id']
    version = ScriptVersionModel.get_latest(sid)
    return version

def _resolve_input_values(execution, node_exec):
    """解析节点级输入参数"""
    import json as _json
    iv = node_exec.get('input_values')
    if iv and isinstance(iv, str):
        try:
            iv = _json.loads(iv)
        except Exception:
            iv = {}
    if not iv:
        iv = execution.get('input_values', {})
    if isinstance(iv, str):
        try:
            iv = _json.loads(iv)
        except Exception:
            iv = {}
    return iv

def _resolve_upload_fio(execution, node_exec):
    """解析节点级 FIO 上传"""
    uf = node_exec.get('upload_fio')
    if uf is not None:
        return bool(uf)
    return execution.get('upload_fio', False)


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/start', methods=['POST'])
def api_start_execution(execution_id):
    """开始执行（仅 pending 状态可用）"""
    data = request.get_json(silent=True) or {}
    force = data.get('force', False)
    execution_mode = data.get('execution_mode')
    upload_fio = data.get('upload_fio')

    if execution_mode is not None or upload_fio is not None:
        from models.script_execution import ScriptExecutionModel
        ScriptExecutionModel.update_pending_config(execution_id, execution_mode=execution_mode, upload_fio=upload_fio)

    if data.get('_update_config_only'):
        return _json_response(True, data={'updated': True})

    ok, result = ExecutionEngine.start_execution(execution_id, force=force)

    if not ok:
        return _json_response(False, error=result)

    if result == 'need_confirm':
        conflicts = ExecutionEngine.check_fio_conflicts(
            [ne['node_id'] for ne in ExecutionNodeModel.get_by_execution(execution_id)]
        ) + ExecutionEngine.check_script_conflicts(
            [ne['node_id'] for ne in ExecutionNodeModel.get_by_execution(execution_id)]
        )
        return _json_response(True, data={'need_confirm': True, 'conflicts': conflicts})

    return _json_response(True, data={'started': True})


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/nodes/reorder', methods=['PUT'])
def api_reorder_nodes(execution_id):
    """串行执行排序：批量更新 pending 节点的 sort_order"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return _json_response(False, error='执行不存在')

    data = request.get_json(silent=True) or {}
    node_exec_ids = data.get('node_exec_ids', [])
    if not node_exec_ids:
        return _json_response(False, error='node_exec_ids 不能为空')

    ok = ExecutionNodeModel.batch_update_sort_order(execution_id, node_exec_ids)
    if not ok:
        return _json_response(False, error='排序失败：节点列表不完整或状态已变更')

    return _json_response(True, data={'reordered': True})


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/nodes/<int:node_exec_id>/config', methods=['PUT'])
def api_update_node_config(execution_id, node_exec_id):
    """更新节点级配置覆盖（仅 pending 状态可用）"""
    ne = ExecutionNodeModel.get_by_id(node_exec_id)
    if not ne:
        return _json_response(False, error='节点执行记录不存在')
    if ne['execution_id'] != execution_id:
        return _json_response(False, error='节点不属于该执行')
    if ne['status'] != 'pending':
        return _json_response(False, error='仅 pending 状态可修改节点配置')

    data = request.get_json(silent=True) or {}
    script_id = data.get('script_id')
    input_values = data.get('input_values')
    upload_fio = data.get('upload_fio')
    new_node_id = data.get('node_id')

    if new_node_id is not None:
        target_node = NodeModel.get_by_id(new_node_id)
        if not target_node:
            return _json_response(False, error='目标节点不存在')
        if target_node.get('ssh_status') not in ('available', 'online', 'unknown'):
            return _json_response(False, error=f'目标节点不可用: {target_node.get("name", new_node_id)}')
        existing = ExecutionNodeModel.get_by_execution(execution_id)
        for en in existing:
            if en['node_id'] == new_node_id and en['id'] != node_exec_id:
                return _json_response(False, error='目标节点已被当前执行使用')

    if script_id is not None:
        script = CustomScriptModel.get_by_id(script_id)
        if not script:
            return _json_response(False, error=f'脚本 ID={script_id} 不存在')

    if input_values is not None and script_id:
        from services.custom_script.param_validator import validate_input_values
        latest = ScriptVersionModel.get_latest(script_id)
        if latest:
            err = validate_input_values(latest.get('input_params', []), input_values)
            if err:
                return _json_response(False, error=f'参数校验失败: {err}')

    from models.execution_node import _SENTINEL
    ok = ExecutionNodeModel.update_node_config(
        node_exec_id,
        script_id=script_id if script_id is not None else _SENTINEL,
        input_values=input_values if input_values is not None else _SENTINEL,
        upload_fio=upload_fio if upload_fio is not None else _SENTINEL,
        node_id=new_node_id if new_node_id is not None else _SENTINEL,
    )
    if not ok:
        return _json_response(False, error='更新失败（节点可能已不在 pending 状态）')

    log_parts = []
    if new_node_id is not None and new_node_id != ne['node_id']:
        old_node = NodeModel.get_by_id(ne['node_id'])
        target_node = NodeModel.get_by_id(new_node_id)
        old_name = old_node.get('name', ne['node_id']) if old_node else str(ne['node_id'])
        new_name = target_node.get('name', new_node_id) if target_node else str(new_node_id)
        log_parts.append(f'目标节点已更换: "{old_name}" → "{new_name}"')
    if script_id is not None:
        log_parts.append(f'script_id={script_id}')
    if upload_fio is not None:
        log_parts.append(f'upload_fio={upload_fio}')

    if log_parts:
        ScriptExecutionModel.append_progress_log(
            execution_id,
            f'节点执行 #{node_exec_id} 配置已更新: {", ".join(log_parts)}'
        )

    return _json_response(True, data={'updated': True})


@custom_scripts_bp.route('/api/fio-binary-info', methods=['GET'])
def api_fio_binary_info():
    """获取 FIO 二进制文件信息"""
    from services.custom_script.fio_upload import check_fio_binaries_available
    from services.fio.config import FIO_REMOTE_PATH
    info = check_fio_binaries_available()
    info['fio_remote_path'] = FIO_REMOTE_PATH
    return _json_response(True, data=info)


@catch_errors
@custom_scripts_bp.route('/api/script-executions/<int:execution_id>/live-log/<int:node_id>/<log_type>', methods=['GET'])
def api_get_live_log(execution_id, node_id, log_type):
    """获取实时日志（含连接状态，用于前端实时展示）"""
    if log_type not in ('stdout', 'stderr'):
        return _json_response(False, error='日志类型必须为 stdout 或 stderr')

    node_execs = ExecutionNodeModel.get_by_execution(execution_id)
    target = None
    for ne in node_execs:
        if ne['node_id'] == node_id:
            target = ne
            break

    if not target:
        return _json_response(False, error='该节点没有执行记录')

    execution = ScriptExecutionModel.get_by_id(execution_id)
    is_running = target['status'] in ('pending', 'running')
    is_long_running = (execution or {}).get('timeout', 0) > 3600

    ext_meta = ExecutionNodeModel.get_ext_meta(target['id']) or {}
    consecutive_failures = ext_meta.get('consecutive_failures', 0)
    ssh_connected = consecutive_failures == 0 if is_running else True

    log_path = target.get(f'{log_type}_path')
    content = ''
    truncated = False

    # 回退：尝试从增量采集的本地文件读取
    if not log_path or not os.path.isfile(log_path):
        node_exec_id = target['id']
        fallback_path = os.path.join(
            SCRIPT_LOGS_DIR, f'{execution_id}_{node_exec_id}_{log_type}.log'
        )
        if os.path.isfile(fallback_path):
            log_path = fallback_path

    if log_path and os.path.isfile(log_path):
        file_size = os.path.getsize(log_path)
        max_preview = 1 * 1024 * 1024
        if file_size > 10 * 1024 * 1024:
            with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read(max_preview)
            truncated = True
        else:
            with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()

    return _json_response(True, data={
        'content': content or ('等待脚本输出...' if is_running and is_long_running else '(无日志)'),
        'truncated': truncated,
        'ssh_connected': ssh_connected,
        'is_running': is_running,
        'is_long_running': is_long_running
    })


# ============================================================
# 页面路由
# ============================================================

@custom_scripts_bp.route('/custom-scripts', endpoint='script_list_page')
def script_list_page():
    """脚本列表页"""
    page = request.args.get('page', 1, type=int)
    result = ScriptManager.list_scripts(page=page)
    return render_template('script_list.html', scripts=result['scripts'], total=result['total'], page=page)


@custom_scripts_bp.route('/custom-scripts/<int:script_id>', endpoint='script_detail_page')
def script_detail_page(script_id):
    """脚本详情页"""
    script = ScriptManager.get_script(script_id)
    if not script:
        return render_template('error.html', error='脚本不存在'), 404
    versions = ScriptManager.list_versions(script_id)
    nodes = NodeModel.get_all()
    return render_template('script_detail.html', script=script, versions=versions, nodes=nodes)


@custom_scripts_bp.route('/script-executions', endpoint='execution_list_page')
def execution_list_page():
    """执行列表页"""
    status = request.args.get('status')
    page = request.args.get('page', 1, type=int)
    result = ScriptExecutionModel.list_all(status=status, page=page)
    return render_template('execution_list.html', executions=result['executions'], total=result['total'], page=page, current_status=status)


@custom_scripts_bp.route('/script-executions/<int:execution_id>', endpoint='execution_detail_page')
def execution_detail_page(execution_id):
    """执行详情页"""
    execution = ScriptExecutionModel.get_by_id(execution_id)
    if not execution:
        return render_template('error.html', error='执行不存在'), 404
    nodes = ExecutionNodeModel.get_by_execution(execution_id)
    script = ScriptManager.get_script(execution['script_id']) if execution.get('script_id') else None
    return render_template('execution_detail.html', execution=execution, nodes=nodes, script=script)
