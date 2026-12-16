# -*- coding: utf-8 -*-
"""平台脚本执行类 MCP 工具（第一阶段 P0/P1 拆分自 routes/mcp_api.py，零行为变更）。

存储操控/故障注入/环境开关的统一入口。
"""
import routes.mcp_api as _api
from routes.mcp_api import mcp_tool


@mcp_tool(
    'list_scripts',
    description=(
        '列出平台全部自定义脚本（存储操控/故障注入/开关/扩减容等，'
        '37+ 个：创卷挂载、删卷、快照、bitmap卷、热迁移、杀osd/idx、'
        '池容量di428、立即删卷di1542、GC/双die开关、dt池参数、vf分流…）。'
        '返回 id/name/description/输入参数定义，用于 run_script。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {'keyword': {'type': 'string', 'default': ''}},
    },
)
def tool_list_scripts(args):
    keyword = args.get('keyword', '')
    page = _api.CustomScriptModel.list_all(page=1, per_page=200, keyword=keyword)
    scripts = page['scripts']
    total = page['total']
    out = []
    for s in scripts:
        latest = _api.ScriptVersionModel.get_latest(s['id'])
        # get_latest 已将 input_params 解析为 list（见 models/script_version.py get_latest）
        params = (latest or {}).get('input_params') or []
        out.append({
            'script_id': s['id'],
            'name': s['name'],
            'description': s.get('description') or '',
            'input_params': params,
        })
    return {'total': total, 'scripts': out[:60]}


@mcp_tool(
    'run_script',
    description=(
        '执行平台自定义脚本（在指定节点上，经平台 SSH 体系）。'
        '这是存储操控/故障注入/环境开关的统一入口：'
        '创卷(242)/删卷(270)/快照(265)/bitmap卷(250)/热迁移(278)/查池容量(246)/'
        '杀osd(267)/杀idx(289)/立即删卷开关(272)/极速热迁移开关(277,191)等。'
        '返回 execution_id（用 query_execution 查结果）。'
        '【重要】auto_start 默认 False（仅创建，不执行）。要连流水线时必须 False，'
        '由流水线调度启动；否则脚本会立即执行，流水线串行边失效（所有任务同时跑）。'
        '仅独立执行（不进流水线）时才设 True。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'script_id': {'type': 'integer'},
            'input_values': {'type': 'object',
                             'description': '脚本输入参数（键值对，见 list_scripts 的参数定义）'},
            'node_ids': {'type': 'array', 'items': {'type': 'integer'},
                         'description': '执行节点 ID 列表（空=脚本默认节点）'},
            'name': {'type': 'string', 'default': ''},
            'timeout': {'type': 'integer', 'default': 300},
            'execution_mode': {'type': 'string', 'default': 'parallel',
                               'enum': ['parallel', 'serial']},
            'auto_start': {'type': 'boolean', 'default': False,
                           'description': '是否立即执行。默认 False（仅创建）。'
                           '连流水线必须 False；仅独立执行时 True'},
        },
        'required': ['script_id'],
    },
)
def tool_run_script(args):
    from services.custom_script.execution_engine import ExecutionEngine
    script_id = args['script_id']
    script = _api.CustomScriptModel.get_by_id(script_id)
    if not script:
        raise ValueError('脚本 %s 不存在（先 list_scripts）' % script_id)
    latest = _api.ScriptVersionModel.get_latest(script_id)
    if not latest:
        raise ValueError('脚本 %s 没有版本' % script_id)
    node_ids = args.get('node_ids') or []
    auto_start = bool(args.get('auto_start', False))
    execution_id, err = ExecutionEngine.submit_execution(
        args.get('name') or ('MCP-%s' % script['name']),
        script_id, latest['version'],
        node_ids,
        args.get('input_values', {}),
        args.get('timeout', 300),
        args.get('execution_mode', 'parallel'),
        auto_start=auto_start)
    if execution_id is None:
        raise ValueError('执行提交失败: %s' % err)
    return {
        'execution_id': execution_id,
        'script': script['name'],
        'auto_start': auto_start,
        'hint': ('用 query_execution 轮询状态并读日志（卷名/容量/进度等从日志提取）。'
                 if auto_start else
                 '脚本执行已创建（未启动）。连流水线后由流水线调度启动；'
                 '独立启动可用平台界面或重新调用本工具并设 auto_start=true。'),
    }


@mcp_tool(
    'query_execution',
    description=(
        '查询脚本执行状态：总体状态 + 每节点状态 + 输出日志（'
        '创卷脚本输出的卷名/挂载点、池容量查询结果、热迁移进度等都从日志读取）。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'execution_id': {'type': 'integer'},
            'log_lines': {'type': 'integer', 'default': 50, 'description': '每节点返回日志行数'},
        },
        'required': ['execution_id'],
    },
)
def tool_query_execution(args):
    execution_id = args['execution_id']
    log_lines = args.get('log_lines', 50)
    ex = _api.ScriptExecutionModel.get_by_id(execution_id)
    if not ex:
        raise ValueError('执行 %s 不存在' % execution_id)
    conn = _api.get_db_connection()
    try:
        c = conn.cursor()
        c.execute('SELECT node_id, status, exit_code, stdout_path, stderr_path, error_msg '
                  'FROM execution_nodes WHERE execution_id = ?', (execution_id,))
        nodes = [dict(r) for r in c.fetchall()]
    finally:
        conn.close()

    def _tail(path, n):
        if not path:
            return '(无日志)'
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
            return ''.join(lines[-n:]).strip()[-4000:]
        except Exception as e:
            return '(日志读取失败: %s)' % e

    terminal = ex['status'] in ('completed', 'failed', 'timeout', 'cancelled',
                               'partial_failed', 'collect_failed', 'force_stopped')
    return {
        'execution_id': execution_id,
        'status': ex['status'],
        'terminal': terminal,
        'exit_code': ex.get('exit_code'),
        'output_values': ex.get('output_values') or {},
        'nodes': [{'node_id': n['node_id'], 'status': n['status'],
                   'exit_code': n.get('exit_code'),
                   'error': (n.get('error_msg') or '')[:200],
                   'log_tail': _tail(n.get('stdout_path'), log_lines)}
                  for n in nodes[:10]],
    }
