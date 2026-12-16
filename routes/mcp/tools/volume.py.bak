# -*- coding: utf-8 -*-
"""节点/卷保障 MCP 工具（ensure_node / ensure_volume）。

第一阶段拆分自 routes/mcp_api.py，零行为变更。
"""
import routes.mcp_api as _api
from routes.mcp_api import mcp_tool


@mcp_tool(
    'ensure_node',
    description=(
        '确保节点已在平台注册且 SSH 可连通（幂等）。'
        '流程：①按 host 查平台节点列表——已注册则测连通性（在线直接返回 node_id；'
        '离线则用给定凭据测试，成功更新为 online）；②未注册则用给定凭据创建节点'
        '并测试连通性（成功返回新 node_id，失败报错）。'
        '【使用场景】拿到新环境 IP+密码后，先 ensure_node 注册，再 run_io_task/'
        'run_script 引用返回的 node_id。避免"节点不存在平台"或"借错环境节点"。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'host': {'type': 'string', 'description': '节点 IP'},
            'username': {'type': 'string', 'default': 'root'},
            'password': {'type': 'string', 'description': 'SSH 密码'},
            'port': {'type': 'integer', 'default': 22},
            'name': {'type': 'string', 'default': '',
                     'description': '节点名称（空=用 host 作为名称）'},
            'jump_host_id': {'type': 'integer', 'default': None,
                             'description': '跳板机 ID（平台与目标节点网络不通时，'
                             '经跳板机中转 SSH；跳板机需先在平台注册）'},
        },
        'required': ['host', 'password'],
    },
)
def tool_ensure_node(args):
    """确保节点已注册且 SSH 可连通（幂等）：已注册测连通，未注册则创建+测试。

    解决"用户给的节点 IP 不在平台注册列表"导致 run_script 报
    "请至少选择一个目标节点"、或借用错误环境节点的问题。
    """
    from models.node import NodeModel
    from services.ssh.utils import build_ssh_from_node

    host = (args.get('host') or '').strip()
    password = args.get('password') or ''
    username = args.get('username') or 'root'
    port = int(args.get('port', 22))
    name = (args.get('name') or '').strip() or host
    jump_host_id = args.get('jump_host_id')
    if jump_host_id is not None:
        jump_host_id = int(jump_host_id)
    if not host:
        raise ValueError('host 不能为空')
    if not password:
        raise ValueError('password 不能为空')

    # ① 查平台是否已注册该 host（可能多条，取第一条）
    existing = NodeModel.get_by_host(host)
    created = False
    if existing:
        node_id = existing['id']
        node = NodeModel.get_by_id(node_id)
        if not node:
            raise ValueError('节点记录异常（host=%s, id=%s）' % (host, node_id))
    else:
        # ② 未注册：创建
        node_id = NodeModel.create(
            name, host, port, 'password', username, password,
            '', '', 0, 'none', '', jump_host_id)
        node = NodeModel.get_by_id(node_id)
        created = True

    # ③ 测连通性（用给定凭据覆盖测试，避免旧凭据失效误判）
    node_for_test = dict(node)
    node_for_test.update({'port': port, 'username': username, 'password': password,
                          'auth_type': 'password', 'jump_host_id': jump_host_id})
    ssh = build_ssh_from_node(node_for_test)
    try:
        ok = ssh.test_connection()
    finally:
        try:
            ssh.close()
        except Exception:
            pass
    if ok:
        NodeModel.update_status(node_id, 'online')
        # 已存在但凭据/端口/跳板机变化时同步更新（保持平台凭据可用）
        if not created and (node.get('port') != port or node.get('username') != username
                            or node.get('password') != password
                            or node.get('jump_host_id') != jump_host_id):
            NodeModel.update(node_id, node.get('name'), host, port, 'password',
                             username, password, node.get('key_file_path') or '',
                             node.get('key_passphrase') or '',
                             int(node.get('need_ssh2nano') or 0),
                             node.get('root_method') or 'none',
                             node.get('root_password') or '', jump_host_id)
        return {
            'node_id': node_id, 'host': host, 'name': name,
            'created': created, 'ssh_ok': True, 'status': 'online',
            'jump_host_id': jump_host_id,
            'hint': '节点已就绪（%s）。后续 run_io_task/run_script 的 nodes/node_ids '
                    '直接引用此 node_id。' % ('新注册' if created else '已存在，凭据已校验'),
        }
    else:
        NodeModel.update_status(node_id, 'offline')
        if created:
            # 新建即失败：回滚删除，不留脏数据
            NodeModel.delete(node_id)
            raise ValueError('SSH 连接失败（%s@%s:%s%s），节点未注册（已回滚）。'
                             '请检查 IP/端口/密码/跳板机。'
                             % (username, host, port,
                                ' via jump_host_id=%s' % jump_host_id if jump_host_id else ''))
        raise ValueError('SSH 连接失败（%s@%s:%s%s）。节点已在平台注册（id=%s）'
                         '但给定凭据无法登录，请核对密码/跳板机。'
                         % (username, host, port,
                            ' via jump_host_id=%s' % jump_host_id if jump_host_id else '',
                            node_id))


@mcp_tool(
    'ensure_volume',
    description=(
        '在存储池创建新卷并挂载到计算节点，返回设备路径。'
        '【核心原则】每次测试任务必须当作全新执行：每次调用都创建新卷，'
        '禁止复用历史任务遗留的卷/盘符/分区（旧卷有数据残留，会污染初始化写'
        '语义和快照基线；盘符也可能已变化）。'
        '内部调用平台脚本「创卷并挂载ec_三副本卷」(di 410 建卷 + di 412 挂载)，'
        '同步等待执行完成并从日志提取 vol_name=device_path 映射。'
        '【使用场景】存储系统测试需要向存储池中的卷下 IO（背景卷/观察卷），'
        '但调用方没有现成分区时，先 ensure_volume 拿到设备路径，'
        '再传给 run_io_task/run_background_io 的 devices。'
        '【注意】脚本需在计算节点（有 /opt/dsware/agent/tool/set_di_cmd_env.sh）执行。'
        '开始新任务前建议先用 cleanup_volumes 清理历史遗留卷。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'poolid': {'type': 'string', 'description': '存储池 ID（必填）'},
            'node_id': {'type': 'integer',
                        'description': '计算节点 ID（挂载目标，需已 ensure_node 注册）'},
            'count': {'type': 'integer', 'default': 1, 'description': '创建卷数量'},
            'volsize': {'type': 'string', 'default': '1024000',
                        'description': '卷大小 MB（默认 1024000 即 1TB）'},
            'timeout': {'type': 'integer', 'default': 600,
                        'description': '建卷挂载超时秒数'},
        },
        'required': ['poolid', 'node_id'],
    },
)
def tool_ensure_volume(args):
    """在存储池建卷并挂载到计算节点，返回设备路径。

    解决"调用方没有分区/盘符"时无法向存储池卷下 IO 的问题：
    内部调用平台脚本「创卷并挂载ec_三副本卷」（di 410 建卷 + di 412 挂载），
    同步轮询执行状态，从 stdout 日志提取 vol_name=device_path 映射。
    """
    import time as _time
    from models.custom_script import CustomScriptModel
    from models.script_version import ScriptVersionModel
    from models.script_execution import ScriptExecutionModel
    from services.custom_script.execution_engine import ExecutionEngine

    poolid = str(args.get('poolid') or '').strip()
    node_id = args.get('node_id')
    count = int(args.get('count', 1))
    volsize = str(args.get('volsize') or '1024000')
    timeout = int(args.get('timeout', 600))
    if not poolid:
        raise ValueError('poolid 不能为空')
    if not node_id:
        raise ValueError('node_id 不能为空（计算节点，卷挂载目标）')

    # 平台脚本「创卷并挂载ec_三副本卷」
    script = CustomScriptModel.get_by_name('创卷并挂载ec_三副本卷')
    if not script:
        raise ValueError('平台脚本「创卷并挂载ec_三副本卷」不存在，无法建卷')
    latest = ScriptVersionModel.get_latest(script['id'])
    if not latest:
        raise ValueError('脚本「创卷并挂载ec_三副本卷」没有版本')

    execution_id, err = ExecutionEngine.submit_execution(
        'MCP-ensure_volume-pool%s' % poolid, script['id'], latest['version'],
        [node_id], {'poolid': poolid, 'count': str(count), 'volsize': volsize},
        timeout, 'parallel', auto_start=True)
    if execution_id is None:
        raise ValueError('建卷执行提交失败: %s' % err)

    # 同步轮询直到终态
    deadline = _time.time() + timeout + 60
    ex = None
    while _time.time() < deadline:
        ex = ScriptExecutionModel.get_by_id(execution_id)
        if ex and ex['status'] in ('completed', 'failed', 'timeout', 'cancelled',
                                   'partial_failed', 'collect_failed', 'force_stopped'):
            break
        _time.sleep(3)
    if not ex:
        raise ValueError('建卷执行 %s 状态查询失败' % execution_id)
    if ex['status'] != 'completed':
        raise ValueError('建卷挂载失败（exec %s, status=%s, err=%s）'
                         % (execution_id, ex['status'], (ex.get('error_msg') or '')[:200]))

    # 从 execution_nodes 的 stdout 日志提取 vol_name=device_path
    conn = _api.get_db_connection()
    try:
        c = conn.cursor()
        c.execute('SELECT node_id, stdout_path FROM execution_nodes WHERE execution_id = ?',
                  (execution_id,))
        rows = [dict(r) for r in c.fetchall()]
    finally:
        conn.close()

    import re
    volumes = []
    for r in rows:
        path = r.get('stdout_path')
        if not path:
            continue
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
        except Exception:
            continue
        # 脚本输出格式: [SUCCESS] vol_name -> /dev/sdX（兼容 = 格式）
        for m in re.finditer(r'^\s*\[SUCCESS\]\s+(\S+)\s*->\s+(/\S+)\s*$', content, re.M):
            volumes.append({'vol_name': m.group(1), 'device': m.group(2)})
        if not volumes:
            for m in re.finditer(r'^\s*(fio_per_\S+)=(/\S+)\s*$', content, re.M):
                volumes.append({'vol_name': m.group(1), 'device': m.group(2)})

    if not volumes:
        raise ValueError('建卷执行完成但未从日志提取到 vol_name=device_path（exec %s），'
                         '请用 query_execution 查看日志' % execution_id)
    return {
        'execution_id': execution_id,
        'poolid': poolid,
        'node_id': node_id,
        'volumes': volumes,
        'devices': [v['device'] for v in volumes],
        'hint': '卷已创建并挂载。run_io_task/run_background_io 的 devices 直接使用 '
                'devices 列表；清理用 cleanup_volumes。',
    }


@mcp_tool(
    'cleanup_volumes',
    description=(
        '卸载并删除计算节点上的历史遗留卷（配合 ensure_volume 实现"每次任务全新执行"）。'
        '内部调用平台脚本「卸载并删除计算节点上的目标卷」(script_id=270)，'
        '按 keyword 匹配卷名前缀（如 fio_per）批量卸载删除。'
        '【使用场景】开始新一轮存储测试前，清理上一轮遗留的测试卷，'
        '避免数据残留污染初始化写语义/快照基线，以及盘符漂移。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'poolid': {'type': 'string', 'description': '存储池 ID（必填）'},
            'node_id': {'type': 'integer',
                        'description': '计算节点 ID（卷所在节点，需已注册）'},
            'keyword': {'type': 'string', 'default': 'fio_per',
                        'description': '卷名匹配关键字（默认 fio_per 匹配所有测试卷）'},
            'timeout': {'type': 'integer', 'default': 600,
                        'description': '清理超时秒数'},
        },
        'required': ['poolid', 'node_id'],
    },
)
def tool_cleanup_volumes(args):
    """卸载并删除计算节点上的历史遗留卷。

    配合 ensure_volume 实现"每次任务全新执行"：
    新任务开始前清理上一轮遗留卷，避免数据残留和盘符漂移。
    """
    import time as _time
    from models.custom_script import CustomScriptModel
    from models.script_version import ScriptVersionModel
    from models.script_execution import ScriptExecutionModel
    from services.custom_script.execution_engine import ExecutionEngine

    poolid = str(args.get('poolid') or '').strip()
    node_id = args.get('node_id')
    keyword = str(args.get('keyword') or 'fio_per')
    timeout = int(args.get('timeout', 600))
    if not poolid:
        raise ValueError('poolid 不能为空')
    if not node_id:
        raise ValueError('node_id 不能为空')

    script = CustomScriptModel.get_by_name('卸载并删除计算节点上的目标卷')
    if not script:
        raise ValueError('平台脚本「卸载并删除计算节点上的目标卷」不存在')
    latest = ScriptVersionModel.get_latest(script['id'])
    if not latest:
        raise ValueError('脚本「卸载并删除计算节点上的目标卷」没有版本')

    execution_id, err = ExecutionEngine.submit_execution(
        'MCP-cleanup_volumes-pool%s' % poolid, script['id'], latest['version'],
        [node_id], {'poolid': poolid, 'keyword': keyword},
        timeout, 'parallel', auto_start=True)
    if execution_id is None:
        raise ValueError('清理执行提交失败: %s' % err)

    deadline = _time.time() + timeout + 60
    ex = None
    while _time.time() < deadline:
        ex = ScriptExecutionModel.get_by_id(execution_id)
        if ex and ex['status'] in ('completed', 'failed', 'timeout', 'cancelled',
                                   'partial_failed', 'collect_failed', 'force_stopped'):
            break
        _time.sleep(3)
    if not ex:
        raise ValueError('清理执行 %s 状态查询失败' % execution_id)

    # 读日志尾部作为清理结果摘要
    log_tail = ''
    conn = _api.get_db_connection()
    try:
        c = conn.cursor()
        c.execute('SELECT stdout_path FROM execution_nodes WHERE execution_id = ?',
                  (execution_id,))
        rows = [dict(r) for r in c.fetchall()]
        for r in rows:
            path = r.get('stdout_path')
            if not path:
                continue
            try:
                with open(path, 'r', encoding='utf-8', errors='replace') as f:
                    log_tail = ''.join(f.readlines()[-30:]).strip()[-2000:]
            except Exception:
                continue
    finally:
        conn.close()

    return {
        'execution_id': execution_id,
        'poolid': poolid,
        'node_id': node_id,
        'keyword': keyword,
        'status': ex['status'],
        'log_tail': log_tail,
        'hint': ('历史卷清理完成，可继续 ensure_volume 创建新卷。'
                 if ex['status'] == 'completed'
                 else '清理未完全成功（status=%s），请检查 log_tail。' % ex['status']),
    }
