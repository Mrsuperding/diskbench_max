# -*- coding: utf-8 -*-
"""性能测试 MCP Server（组合根 / facade）

定位：把"存储操控（脚本执行）+ IO 引擎（任务）+ 结果判定"封装成 AI Agent
可直接调用的 MCP tools，按测试计划自动执行完整性能专项。

第一阶段拆分（P0 职责分离 + P1 统一注册，零行为变更）：
  - 传输层（SSE / streamable-http / JSON-RPC 分发）→ routes/mcp/transport.py
  - 工具实现（定义+实现统一注册）→ routes/mcp/tools/{io,scripts,review,
    qos,env,volume,pipeline}.py
  - 本模块保留：常量、共享状态、统一注册器（mcp_tool）、跨工具共享的
    helper（_create_io_task/_parse_dt_result 等），并作为全部符号的
    re-export 根——外部与测试仍按 `routes.mcp_api.X` 引用/patch，
    工具模块经 `import routes.mcp_api as _api` 调用时解析，patch 语义不变。

部署：跑在 fio-backend 容器内（直接复用平台的 models/services，无认证）。
端点：
  GET  /mcp/sse                        SSE 流（MCP HTTP+SSE transport）
  POST /mcp/message?session_id=<id>     JSON-RPC message endpoint
  POST /mcp/rpc                         Streamable HTTP（MCP 2025-03-26+）

工具分组（经 mcp_tool 统一注册，详见 routes/mcp/tools/）：
  - IO 任务：run_io_task / run_background_io / get_task_status / get_task_perf /
    check_latency_threshold / pause_task / resume_task / stop_task / run_scenario
  - 脚本执行（存储操控/故障注入/开关）：list_scripts / run_script /
    query_execution + 审核门禁（get_failed_params / run_script_with_review /
    choose_review_decision）
  - QoS：associate_qos / disassociate_qos（REST /dsware/service/v1/qos/...，
    经平台节点执行 curl）
  - 环境/资源保障：list_nodes / ensure_node / ensure_volume
  - 编排：create_pipeline
"""
import json
import re
import threading
import time

from models.database import get_db_connection
from models.task import TaskModel
from models.task_node import TaskNodeModel
from models.custom_script import CustomScriptModel
from models.script_execution import ScriptExecutionModel
from models.script_version import ScriptVersionModel

PROTOCOL_VERSION = '2024-11-05'
SERVER_NAME = 'fio-perf-mcp'
SERVER_VERSION = '1.0.0'

# streamable-http 客户端（如 DSH dsh-mcp-client）协商时可回显的版本
_SUPPORTED_PROTOCOL_VERSIONS = ('2024-11-05', '2025-03-26', '2025-06-18', '2026-07-28')

MAX_SSE_QUEUE = 1000

# SSE 会话：session_id -> Queue（出站事件；由 transport 使用）
_MCP_SESSIONS = {}
_MCP_LOCK = threading.Lock()


# ============================================================
# 统一工具注册器（P1：定义与实现单一维护点）
# ============================================================
# MCP_TOOLS 按 @mcp_tool 注册顺序累积（即 tools 模块的域分组导入顺序），
# 与原静态清单内容一致（顺序为域分组序，MCP 协议不依赖顺序）。
MCP_TOOLS = []
_TOOL_IMPLS = {}


def mcp_tool(name, description=None, inputSchema=None):
    """注册 MCP 工具：实现 + 定义（name/description/inputSchema）合一。

    兼容旧签名 mcp_tool(name)（仅注册实现，不产生定义条目）——
    供尚未迁移到统一注册的过渡代码使用。
    """
    def deco(fn):
        _TOOL_IMPLS[name] = fn
        if description is not None:
            MCP_TOOLS.append({
                'name': name,
                'description': description,
                'inputSchema': inputSchema or {'type': 'object', 'properties': {}},
            })
        return fn
    return deco


# ============================================================
# 审核门禁共享状态（tools/review.py 经 _api 调用时解析）
# ============================================================
# 待审核会话：token -> {execution_id, script_id, node_ids, input_values,
#                      failed_params, ok_params, created_at}
_REVIEW_SESSIONS = {}
_REVIEW_LOCK = threading.Lock()
_REVIEW_TTL = 3600


# ============================================================
# 共享 helper（工具模块经 _api.X 调用；保持 patch 接缝）
# ============================================================

def _fio_rw_modes(rw):
    """统一 rw 输入到 FIO 模式名"""
    m = {'read': 'read', 'seqread': 'read', 'seq': 'read',
         'write': 'write', 'seqwrite': 'write',
         'randread': 'randread', 'randwrite': 'randwrite',
         'randrw': 'randrw', 'rw': 'randrw', 'readwrite': 'randrw'}
    return m.get(str(rw).lower(), str(rw))


def _create_io_task(nodes, bs_list, rw_list, iodepth, numjobs, rwmixread,
                    per_model_seconds, task_name, init_write=False, init_bs='1M',
                    init_seconds=3600, auto_start=True):
    """创建 advanced 模式任务（bs × rw 展开）并提交执行。

    与 routes/tasks/task_create.py advanced 分支同构：
    注册行(scenario_id=0,无fio_bs) + 执行行(scenario_id=0+fio_bs)。

    初始化写（init_write）：advanced 模式无 scenario（precondition 只能配置在
    scenario 上），实现为在矩阵前插入一个 init_bs/顺序写模型（默认 1M write，
    init_seconds 秒覆盖写），语义与"顺序覆盖写一遍"等价（时长由调用方按容量估算）。

    auto_start=False 时仅创建不提交（供流水线调度启动）。
    """
    task_name = task_name or ('MCP-IO-%s' % time.strftime('%m%d_%H%M%S'))
    task_id = TaskModel.create(task_name, 0)

    for node in nodes:
        devices = ','.join(node['devices'])
        TaskModel.add_node(task_id, node['node_id'], devices)

    order = 0
    for node in nodes:
        if init_write:
            TaskNodeModel.create(
                task_id, 0, node['node_id'], ','.join(node['devices']),
                exec_order=order,
                runtime=int(init_seconds),
                fio_bs=init_bs,
                fio_rw='write',
                fio_iodepth=128,
                numjobs=1,
                time_based=1,
                direct=1,
            )
            order += 1
        for bs in bs_list:
            for rw in rw_list:
                TaskNodeModel.create(
                    task_id, 0, node['node_id'], ','.join(node['devices']),
                    exec_order=order,
                    runtime=int(per_model_seconds),
                    fio_bs=bs,
                    fio_rw=_fio_rw_modes(rw),
                    fio_iodepth=int(iodepth),
                    numjobs=int(numjobs),
                    rwmixread=int(rwmixread),
                    time_based=1,
                    direct=1,
                )
                order += 1

    from services.task_engine.orchestrator import TaskEngine
    if auto_start:
        TaskEngine().submit(task_id)
    return task_id


def _create_scenario_task(nodes, scenario_names, per_model_seconds, task_name,
                          init_write=False, init_bs='1M', init_seconds=3600,
                          per_device=False, auto_start=True):
    """场景模式任务：引用平台场景库的既有场景（如"全量单卷性能写/读/读写"）。

    与任务 2099 同构：init 行(scenario_id=0) + 每场景 expand_scenario 展开的
    执行行(带 scenario_id + fio_bs) + task_scenarios 关联。
    场景级配置（precondition 预写/size/offset/rwmixread 等）由 executor 经
    scenario JOIN 读取，保留场景原语义（这是与 advanced 矩阵模式的关键差异）。

    预写：场景模式不插独立 init 行（避免被注册视图误读为重复节点），
    预写走场景级 precondition（executor 对每 scenario_id+device 自动预写）。

    Returns:
        (task_id, models_count)
    """
    from models.scenario import ScenarioModel
    from services.analytics.scenario_expander import expand_scenario

    # 输入归一化：兼容 list / JSON 字符串 / 逗号分隔字符串（部分 MCP 客户端
    # 会把数组参数序列化成字符串传输）
    if isinstance(scenario_names, str):
        s = scenario_names.strip()
        if s.startswith('['):
            try:
                scenario_names = json.loads(s)
            except ValueError:
                scenario_names = [p.strip() for p in s.strip('[]').split(',') if p.strip()]
        else:
            scenario_names = [p.strip() for p in s.split(',') if p.strip()]
    scenario_names = [str(n).strip().strip('"').strip("'")
                      for n in (scenario_names or []) if str(n).strip()]

    task_name = task_name or ('MCP-SCN-%s' % time.strftime('%m%d_%H%M%S'))
    task_id = TaskModel.create(task_name, 0)

    for node in nodes:
        devices = ','.join(node['devices'])
        TaskModel.add_node(task_id, node['node_id'], devices)

    # 场景查重与解析
    resolved = []
    conn = get_db_connection()
    try:
        c = conn.cursor()
        for name in scenario_names:
            c.execute('SELECT id, name, bs, rw, iodepth, numjobs, runtime, '
                      'rwmixread, size, offset, direct, time_based, precondition '
                      'FROM scenarios WHERE name = ?', (name,))
            row = c.fetchone()
            if not row:
                raise ValueError('场景 "%s" 不存在（平台场景库中未找到）' % name)
            resolved.append(dict(row))
    finally:
        conn.close()

    order = 0
    n_models = 0
    # 展开策略（per_device）：
    # True  → 每设备独立一行（对齐任务1698：5卷 = 5×16行/场景/节点，
    #          测"多卷并发下的每卷性能"，单节点/存储池性能用这种）
    # False → 多设备合并一行（对齐任务2099：单卷模式，同一 FIO job 打多个设备）
    per_device = bool(per_device)

    # 预写语义：场景模式不插独立 init 执行行（此前实现给 scenario_id=0 插了
    # 一行 fio_bs=1M 的预写行，被前端"测试节点"注册视图（get_registered_nodes
    # 只按 scenario_id=0 过滤）误显示为重复节点+分区——2102 出现两个相同
    # 8.5.101.6+/dev/sdg 的根因）。场景自带 precondition（如"单节点_写"
    # precondition=1），executor 的 _run_precondition 会对每个
    # scenario_id+device 预写一次，与平台原生三场景任务（2099/1698）行为一致。
    # init_write/init_seconds 在场景模式下仅作文档提示，不产生额外执行行。
    _ = (init_write, init_bs, init_seconds)

    for node in nodes:
        device_str = ','.join(node['devices'])
        for scn in resolved:
            combos = expand_scenario(scn)
            for combo in combos:
                targets = node['devices'] if per_device and len(node['devices']) > 1 else [device_str]
                for dev in targets:
                    TaskNodeModel.create(
                        task_id, scn['id'], node['node_id'], dev,
                        exec_order=order,
                        runtime=int(per_model_seconds or scn.get('runtime') or 60),
                        fio_bs=combo['bs'],
                        fio_rw=combo['rw'],
                        fio_iodepth=int(combo['iodepth']),
                        numjobs=int(scn.get('numjobs') or 1),
                        rwmixread=int(scn.get('rwmixread') or 70),
                        size=scn.get('size') or '',
                        offset=scn.get('offset') or '',
                        direct=int(scn['direct']) if scn.get('direct') is not None else 1,
                        time_based=int(scn['time_based']) if scn.get('time_based') is not None else 1,
                    )
                    order += 1
                    n_models += 1

    # task_scenarios 关联（exec_order 与场景插入顺序一致）
    conn = get_db_connection()
    try:
        for i, scn in enumerate(resolved):
            conn.execute(
                'INSERT IGNORE INTO task_scenarios (task_id, scenario_id, exec_order) '
                'VALUES (?, ?, ?)', (task_id, scn['id'], i))
        conn.commit()
    finally:
        conn.close()

    from services.task_engine.orchestrator import TaskEngine
    if auto_start:
        TaskEngine().submit(task_id)
    return task_id, n_models


def _create_background_task(nodes, bs, rw, iodepth, numjobs, runtime, task_name,
                            auto_start=True):
    return _create_io_task(nodes, [bs], [rw], iodepth, numjobs, 70, runtime, task_name,
                           auto_start=auto_start)


def _task_nodes_rows(task_id):
    conn = get_db_connection()
    try:
        c = conn.cursor()
        c.execute(
            'SELECT id, node_id, devices, fio_bs, fio_rw, fio_iodepth, status, '
            'started_at, finished_at, iops, bw, lat_avg, lat_99, lat_999, '
            'lat_9999, lat_max, error_msg FROM task_nodes '
            'WHERE task_id = ? AND runtime > 0 ORDER BY exec_order', (task_id,))
        return [dict(r) for r in c.fetchall()]
    finally:
        conn.close()


def _control_result(raw):
    """TaskControlService 返回 dict → 文本摘要"""
    if isinstance(raw, dict):
        return {'success': raw.get('success', False),
                'message': raw.get('message', '')}
    return {'success': True, 'message': str(raw)}


def _parse_dt_result(execution_id, node_id=None):
    """从 dt 参数修改类执行日志解析成功/失败参数。

    日志行形态（脚本 284/环境基线 mode=2）：
      [修改] <参数名> → <值>
      ...（重试/错误码输出）...
      ✅ 修改成功  /  ❌ 修改失败

    Returns:
        (ok_params: [(name, value)], failed_params: [(name, value)])
        解析不到任何 [修改] 行时返回 (None, None)（不是本类脚本的日志）。
    """
    conn = get_db_connection()
    try:
        c = conn.cursor()
        if node_id:
            c.execute('SELECT stdout_path, node_id FROM execution_nodes '
                      'WHERE execution_id = ? AND node_id = ?', (execution_id, node_id))
        else:
            c.execute('SELECT stdout_path, node_id FROM execution_nodes '
                      'WHERE execution_id = ? AND stdout_path IS NOT NULL', (execution_id,))
        rows = [dict(r) for r in c.fetchall()]
    finally:
        conn.close()
    log_text = ''
    for r in rows:
        if r.get('stdout_path'):
            try:
                with open(r['stdout_path'], 'r', encoding='utf-8', errors='replace') as f:
                    log_text += f.read() + '\n'
            except OSError:
                continue
    if '[修改]' not in log_text:
        return None, None
    ok, failed = [], []
    # 按段落切：每个 [修改] 行到下一个 [修改] 行之间的结果行判定成败
    blocks = re.split(r'\[修改\] ', log_text)[1:]
    for block in blocks:
        first_line = block.split('\n', 1)[0]
        m = re.match(r'(\S+)\s*→\s*(\S+)', first_line)
        if not m:
            continue
        name, value = m.group(1), m.group(2)
        # 段落内的结果（重试提示可能出现在 ✅/❌ 之前）
        if '✅ 修改成功' in block:
            ok.append((name, value))
        elif '❌ 修改失败' in block or '❌' in block.split('[修改]')[0]:
            failed.append((name, value))
        elif '重试' in block and '❌ 修改失败' not in block:
            # 中断（超时被杀）时段落既无 ✅ 也无 ❌ → 归为未知/中断，按失败上报
            failed.append((name, value))
        else:
            failed.append((name, value))
    return ok, failed


def _parse_dt_error_summary(execution_id, node_id=None):
    """提取失败参数的错误码摘要（用于发布者决策展示）"""
    conn = get_db_connection()
    try:
        c = conn.cursor()
        if node_id:
            c.execute('SELECT stdout_path FROM execution_nodes '
                      'WHERE execution_id = ? AND node_id = ?', (execution_id, node_id))
        else:
            c.execute('SELECT stdout_path FROM execution_nodes '
                      'WHERE execution_id = ? AND stdout_path IS NOT NULL', (execution_id,))
        rows = [dict(r) for r in c.fetchall()]
    finally:
        conn.close()
    log_text = ''
    for r in rows:
        if r.get('stdout_path'):
            try:
                with open(r['stdout_path'], 'r', encoding='utf-8', errors='replace') as f:
                    log_text += f.read() + '\n'
            except OSError:
                continue
    errors = {}
    for m in re.finditer(r'Error code:(\d+), description: ([^\n]+)', log_text):
        code, desc = m.group(1), m.group(2).strip()
        key = '%s(%s)' % (code, desc[:40])
        errors[key] = errors.get(key, 0) + 1
    if '系统繁忙' in log_text:
        errors['系统繁忙(重试后仍失败)'] = log_text.count('修改失败（重试3次后仍系统繁忙）')
    return errors


def _qos_curl(node_id, fsm_host, path, body_json, auth):
    """通过平台节点执行 curl 调 FSM REST（QoS 等管理面操作）。

    生成一次性 curl 脚本经平台脚本执行体系在 node_id 上执行，
    避免 MCP 直接持有 SSH 凭证。
    """
    curl_cmd = (
        "curl -s -o /tmp/mcp_qos_out.txt -w '%{{http_code}}' -X POST "
        "'http://{host}{path}' -H 'Content-Type: application/json' {auth} "
        "--data '{body}' ; echo; cat /tmp/mcp_qos_out.txt; rm -f /tmp/mcp_qos_out.txt"
    ).format(host=fsm_host, path=path,
             auth=("-H 'Authorization: %s'" % auth) if auth else '',
             body=json.dumps(body_json, ensure_ascii=False))
    script_content = '#!/bin/bash\n%s\n' % curl_cmd
    # 创建/复用 MCP 专用临时脚本
    script_name = 'mcp_qos_rest'
    script = CustomScriptModel.get_by_name(script_name)
    if script:
        script_id = script['id']
        from services.custom_script.script_manager import ScriptManager
        ScriptManager.update_script(script_id, file_content=script_content.encode('utf-8'),
                                    input_params=[], output_params=[])
    else:
        from services.custom_script.script_manager import ScriptManager
        script_id, err = ScriptManager.create_script(
            script_name, 'MCP 自动创建：QoS REST 调用（勿删）',
            script_content.encode('utf-8'), [], [])
        if script_id is None:
            raise ValueError('QoS 脚本创建失败: %s' % err)
    latest = ScriptVersionModel.get_latest(script_id)
    from services.custom_script.execution_engine import ExecutionEngine
    execution_id, err = ExecutionEngine.submit_execution(
        'MCP-QoS', script_id, latest['version'], [node_id],
        {}, 120, 'parallel', auto_start=True)
    if execution_id is None:
        raise ValueError('QoS 请求执行失败: %s' % err)
    return execution_id


# ============================================================
# 传输层 + 工具模块加载（按域顺序触发统一注册）
# ============================================================
# 【导入契约】必须先完整加载本模块（到此处）再加载 tools 子模块；
# tools 子模块经 `import routes.mcp_api as _api` 在调用时解析符号，
# 反向先导 tools 会形成部分初始化环。
from routes.mcp.transport import (  # noqa: E402
    mcp_bp, _handle_jsonrpc, _sse_event,
    mcp_sse, mcp_message, mcp_rpc, mcp_rpc_unsupported,
)

from routes.mcp.tools.io import (  # noqa: E402
    tool_run_io_task, tool_run_background_io,
    tool_get_task_status, tool_get_task_perf, tool_check_latency_threshold,
    tool_pause_task, tool_resume_task, tool_stop_task, tool_run_scenario,
)
from routes.mcp.tools.scripts import (  # noqa: E402
    tool_list_scripts, tool_run_script, tool_query_execution,
)
from routes.mcp.tools.review import (  # noqa: E402
    tool_get_failed_params, tool_run_script_with_review, tool_choose_review_decision,
)
from routes.mcp.tools.qos import (  # noqa: E402
    tool_associate_qos, tool_disassociate_qos,
)
from routes.mcp.tools.env import (  # noqa: E402
    tool_list_nodes,
)
from routes.mcp.tools.volume import (  # noqa: E402
    tool_ensure_node, tool_ensure_volume, tool_cleanup_volumes,
)
from routes.mcp.tools.pipeline import (  # noqa: E402
    tool_create_pipeline,
)

# 兼容旧注册方式（mcp_tool 单参调用）的哨兵校验：注册器与实现一致
assert len(MCP_TOOLS) == len(_TOOL_IMPLS), (
    'MCP_TOOLS(%d) 与 _TOOL_IMPLS(%d) 数量不一致（存在仅注册实现未给定义的工具）'
    % (len(MCP_TOOLS), len(_TOOL_IMPLS)))
