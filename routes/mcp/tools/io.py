# -*- coding: utf-8 -*-
"""IO 任务类 MCP 工具（第一阶段 P0/P1 拆分自 routes/mcp_api.py，零行为变更）。

工具定义与实现经 mcp_tool(name, description, inputSchema) 统一注册（P1：
消除 MCP_TOOLS 静态清单与 _TOOL_IMPLS 的双重维护）。
跨模块符号（helper/models）经 _api 调用时解析，保持
patch('routes.mcp_api.X') 接缝语义。
"""
import routes.mcp_api as _api
from routes.mcp_api import mcp_tool


# ============================================================
# 任务创建工具
# ============================================================

def _ensure_devices_for_nodes(args):
    """nodes[].devices 缺省时按测试类型自动建卷（用户需求 2026-12-14）。

    规则（测试类型由节点数+设备数推断，对齐平台惯例）：
    - 单卷性能测试（1 个节点、无 devices）→ 建 1 个卷
    - 单节点性能测试（1 个节点、无 devices、scenario 单节点系或 per_device=true）
      → 建 5 个卷
    - 存储池性能测试（≥2 个节点、无 devices）→ 每节点建 5 个卷
    - 部分节点有 devices、部分没有 → 只对缺 devices 的节点建 5 卷
      （混合场景视为多卷/存储池语义）

    需要顶层 poolid（无 devices 且无 poolid 时报错引导）。
    已提供 devices 的节点原样保留（不建卷）。

    Returns:
        (nodes, auto_created) —— auto_created 为建卷信息列表
        （node_id/vol_name/device），调用方附加到工具返回结果里。
    """
    import routes.mcp.tools.volume as volume_mod

    raw_nodes = args.get('nodes') or []
    poolid = str(args.get('poolid') or '').strip()
    volsize = str(args.get('volsize') or '1024000')
    scenario_names = args.get('scenario_names') or []
    per_device = bool(args.get('per_device', False))
    SINGLE_NODE_SCENARIOS = ('单节点_写', '单节点_读', '单节点_读写')

    need_auto = any(not (nd.get('devices') or []) for nd in raw_nodes)
    if not need_auto:
        return raw_nodes, []

    if not poolid:
        raise ValueError(
            '节点未提供 devices 且未提供 poolid——无法自动建卷。'
            '请在 run_io_task 顶层传 poolid（自动建卷：单卷测1卷/单节点测5卷/'
            '存储池每节点5卷，volsize 默认 1TB），或为节点提供 devices 列表')

    # 推断每节点建卷数
    n_nodes = len(raw_nodes)
    single_volume_scenario = any(
        s in ('全量单卷性能写', '全量单卷性能读', '全量单卷性能读写')
        for s in scenario_names)
    single_node_scenario = any(s in SINGLE_NODE_SCENARIOS for s in scenario_names)
    if single_volume_scenario and n_nodes == 1 and not per_device:
        vol_count = 1
    elif single_node_scenario or n_nodes >= 2 or per_device:
        vol_count = 5
    else:
        # 单节点无场景提示：默认按单卷处理（1 卷），调用方可用 per_device=true
        # 或单节点场景名走 5 卷
        vol_count = 1

    nodes = []
    auto_created = []
    for nd in raw_nodes:
        devs = nd.get('devices') or []
        if devs:
            nodes.append({'node_id': nd['node_id'], 'devices': devs})
            continue
        node_id = nd['node_id']
        # 混合场景（部分节点已有 devices）按存储池语义 5 卷
        count = 5 if (n_nodes >= 2 and any(d.get('devices') for d in raw_nodes)) else vol_count
        vol_res = volume_mod.tool_ensure_volume({
            'poolid': poolid, 'node_id': node_id,
            'count': count, 'volsize': volsize,
        })
        devices = vol_res.get('devices') or []
        if not devices:
            raise ValueError('节点 %s 自动建卷返回空设备列表' % node_id)
        for v in vol_res.get('volumes') or []:
            auto_created.append({'node_id': node_id,
                                 'vol_name': v['vol_name'], 'device': v['device']})
        nodes.append({'node_id': node_id, 'devices': devices})
    return nodes, auto_created


@mcp_tool(
    'run_io_task',
    description=(
        '创建 FIO IO 性能测试任务（默认仅创建不启动，auto_start=false）。'
        '两种模式：'
        '① scenario_names 场景模式（【默认首选】单卷/单节点/存储池性能测试'
        '必须用此模式，对齐任务2099结构）：引用平台场景库既有场景'
        '（如 ["全量单卷性能写","全量单卷性能读","全量单卷性能读写"]，'
        '含 7k/11k/117k/1025k 特征块大小、1D+128D 双队列、场景级 precondition '
        '预写语义）；② 矩阵模式（仅用于自定义测试，如初始化写 bs:["1m"] '
        'rw:["write"]、观察卷单模型等）：bs 列表 × rw 列表 × 队列深度手工展开。'
        '【语义防护】矩阵模式 + task_name 含"单卷/单节点/存储池性能"字样时，'
        '自动切换为平台标准场景模式并在返回中说明（auto_switched 字段）。'
        '【设备自动保障（用户未提供 devices 时自动建卷）】'
        '单卷性能测试（单节点单设备）→ 自动创建 1 个卷；'
        '单节点性能测试（单节点多设备）→ 自动创建 5 个卷；'
        '存储池性能测试（多计算节点）→ 每个计算节点自动创建 5 个卷。'
        '自动建卷需提供 poolid（存储池 ID）与 volsize（默认 1TB）；'
        '用户已提供 devices 则直接使用，不建卷。'
        '【编排决策规则】测试有先后依赖（初始化写→正式测试、创卷→压测）'
        '→ 必须走 create_pipeline 编排，本工具保持 auto_start=false 交给流水线调度；'
        '仅独立单步测试才传 auto_start=true。'
        '返回 task_id（用于 get_task_status/get_task_perf/create_pipeline 节点引用）。'
        '示例（场景模式单卷全量）：scenario_names:["全量单卷性能写",'
        '"全量单卷性能读","全量单卷性能读写"], per_model_seconds:60, '
        'init_write:true；示例（矩阵）：bs:[4k,128k], rw:[read,write], iodepth:128'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'nodes': {
                'type': 'array',
                'description': '目标节点+设备列表。devices 可省略（配合 poolid 自动建卷：'
                               '单卷测1卷/单节点测5卷/存储池每节点5卷）',
                'items': {
                    'type': 'object',
                    'properties': {
                        'node_id': {'type': 'integer'},
                        'devices': {'type': 'array', 'items': {'type': 'string'},
                                    'description': '设备列表（已有分区时填，如 ["/dev/sdb"]）。'
                                    '省略时自动建卷，须同时提供顶层 poolid'},
                    },
                    'required': ['node_id'],
                },
            },
            'poolid': {'type': 'string', 'default': '',
                       'description': '存储池 ID——nodes[].devices 省略时自动建卷用（必填）'},
            'volsize': {'type': 'string', 'default': '1024000',
                        'description': '自动建卷大小 MB（默认 1024000=1TB）'},
            'scenario_names': {'type': 'array', 'items': {'type': 'string'},
                               'description': '场景模式：平台场景库名称列表'
                               '（单卷全量: ["全量单卷性能写","全量单卷性能读","全量单卷性能读写"]；'
                               '单节点/存储池: ["单节点_写","单节点_读","单节点_读写"]）。'
                               '提供时忽略 bs/rw/iodepth 矩阵参数'},
            'per_device': {'type': 'boolean', 'default': False,
                           'description': '场景模式展开策略：true=每设备独立执行行'
                           '（多卷性能，对齐任务1698）；false=多设备合并一行'
                           '（单卷模式，对齐任务2099）'},
            'bs': {'type': 'array', 'items': {'type': 'string'},
                   'description': '矩阵模式：块大小列表，如 ["4k","128k"]'},
            'rw': {'type': 'array', 'items': {'type': 'string'},
                   'description': '矩阵模式：读写模式列表：read/write/randread/randwrite/randrw'},
            'iodepth': {'type': 'integer', 'default': 1},
            'numjobs': {'type': 'integer', 'default': 1},
            'rwmixread': {'type': 'integer', 'default': 70, 'description': 'randrw 读比例%'},
            'per_model_seconds': {'type': 'integer', 'default': 120, 'description': '每个 IO 模型运行秒数（场景模式 0=用场景默认）'},
            'task_name': {'type': 'string', 'default': ''},
            'init_write': {'type': 'boolean', 'default': False,
                           'description': '矩阵模式：先做顺序覆盖写（1M write）。'
                           '场景模式下忽略（预写走场景级 precondition）'},
            'init_seconds': {'type': 'integer', 'default': 3600,
                             'description': '初始化写时长（秒），按卷容量/带宽估算'},
            'auto_start': {'type': 'boolean', 'default': False,
                           'description': '是否立即启动任务。默认 False（仅创建，不启动）。'
                           '【重要】要连流水线时必须 False，由流水线调度启动；'
                           '否则任务会立即运行，流水线串行边失效（所有任务同时跑）。'
                           '仅独立执行（不进流水线）时才设 True。'},
        },
        'required': ['nodes'],
    },
)
def tool_run_io_task(args):
    nodes, auto_created_volumes = _ensure_devices_for_nodes(args)
    args = dict(args)
    args['nodes'] = nodes
    secs = args.get('per_model_seconds', 120)
    name = args.get('task_name', '')
    init_write = bool(args.get('init_write', False))
    init_bs = args.get('init_bs', '1M')
    init_seconds = args.get('init_seconds', 3600)
    # auto_start 默认 False：仅创建不启动，由流水线调度（修复"所有任务同时运行"）。
    # 真值归一化：部分 MCP 客户端把 boolean 序列化成字符串（"false"/"true"/"False"
    # 甚至 JSON 字符串），bool("false")=True 会误启动——先解析字符串再取真值。
    def _as_bool(val):
        if isinstance(val, str):
            return val.strip().lower() in ('true', '1', 'yes')
        return bool(val)
    auto_start = _as_bool(args.get('auto_start', False))

    # 场景模式：引用平台场景库既有场景（如"全量单卷性能写/读/读写"，
    # 对齐任务 2099 的结构），bs/rw 矩阵参数忽略
    scenario_names = args.get('scenario_names') or []
    if scenario_names:
        per_device = _as_bool(args.get('per_device', False))
        # 单卷场景防护：单卷场景语义是"每卷独立测试"，若调用方传入多设备
        # 且 per_device=False（会被合并成一个 FIO job 打多设备，语义变成
        # "多卷聚合"而非单卷），自动只取第一个设备，避免语义错配。
        # 单卷场景名单（与平台场景库命名约定一致）。
        SINGLE_VOLUME_SCENARIOS = ('全量单卷性能写', '全量单卷性能读', '全量单卷性能读写')
        is_single_volume = any(s in SINGLE_VOLUME_SCENARIOS for s in scenario_names)
        auto_corrected = []
        if is_single_volume and not per_device:
            corrected_nodes = []
            for nd in nodes:
                if len(nd.get('devices', [])) > 1:
                    first_dev = nd['devices'][0]
                    auto_corrected.append(
                        'node %s: %s → 仅 %s（单卷场景多设备+per_device=false '
                        '会合并成多卷聚合，已自动只测第一个设备；'
                        '如需每卷独立请传 per_device=true）'
                        % (nd['node_id'], ','.join(nd['devices']), first_dev))
                    corrected_nodes.append({'node_id': nd['node_id'],
                                            'devices': [first_dev]})
                else:
                    corrected_nodes.append(nd)
            nodes = corrected_nodes
        task_id, n_models = _api._create_scenario_task(
            nodes, scenario_names, secs, name,
            init_write=init_write, init_bs=init_bs, init_seconds=init_seconds,
            per_device=per_device,
            auto_start=auto_start)
        result = {
            'task_id': task_id,
            'mode': 'scenario',
            'auto_start': auto_start,
            'scenarios': scenario_names,
            'per_device': per_device,
            'models': n_models,
            'estimated_seconds': n_models * secs + 600,
            'hint': '场景模式（平台场景库引用）。预写走场景级 precondition'
                    '（如"单节点_写"自动预写），init_write 参数在场景模式下'
                    '不产生额外执行行。per_device=true 每设备独立执行行'
                    '（单节点/存储池多卷，对齐1698）；false 合并一行'
                    '（单卷，对齐2099）。用 get_task_status 轮询；完成后用 '
                    'get_task_perf 取结果、check_latency_threshold 做门禁判定。',
        }
        if auto_corrected:
            result['auto_corrected'] = auto_corrected
        if auto_created_volumes:
            result['auto_created_volumes'] = auto_created_volumes
            result['devices'] = [d for nd in nodes for d in nd['devices']]
            result['hint'] += (' 已自动建卷 %d 个（清理用脚本270，poolid=%s，'
                               'keyword=fio_per）。' % (len(auto_created_volumes), args.get('poolid')))
        return result

    # 矩阵模式（advanced）
    # 【语义防护】调用方要求"单卷/单节点/存储池性能测试"但未用 scenario_names
    # 场景模式时，自动切换到平台标准场景（含 7k/11k/117k/1025k 特征块大小、
    # 1D+128D 双队列、场景级 precondition 预写语义）。矩阵模式手工 bs/rw
    # 无法覆盖这些标准语义（历史事故：调用方上下文压缩后丢失场景模式经验，
    # 用 4k/64k/1m 矩阵冒充单卷/单节点测试，块大小与队列深度均偏离标准）。
    # 触发条件：task_name 含关键词，或 bs/rw 矩阵明显是"全量读写模型展开"
    # （rw 覆盖 read/write/randread/randwrite 4 种以上）。
    rw = [_api._fio_rw_modes(r) for r in args['rw']]
    _name_kw = (name or '')
    _matrix_full_rw = len(rw) >= 4 and set(rw) >= {'read', 'write', 'randread', 'randwrite'}
    _auto_switch = None
    if ('单卷' in _name_kw) and ('性能' in _name_kw or '测试' in _name_kw):
        _auto_switch = ['全量单卷性能写', '全量单卷性能读', '全量单卷性能读写']
    elif ('单节点' in _name_kw or '存储池' in _name_kw) and ('性能' in _name_kw or '测试' in _name_kw):
        _auto_switch = ['单节点_写', '单节点_读', '单节点_读写']
    elif _matrix_full_rw and ('单卷' in _name_kw or '单节点' in _name_kw or '存储池' in _name_kw):
        _auto_switch = ['单节点_写', '单节点_读', '单节点_读写']
    if _auto_switch:
        # 单卷场景自动只测第一个设备（对齐上方场景模式防护逻辑）
        per_device = _as_bool(args.get('per_device', False))
        SINGLE_VOLUME_SCENARIOS = ('全量单卷性能写', '全量单卷性能读', '全量单卷性能读写')
        is_single_volume = any(s in SINGLE_VOLUME_SCENARIOS for s in _auto_switch)
        if is_single_volume and not per_device:
            corrected_nodes = []
            for nd in nodes:
                if len(nd.get('devices', [])) > 1:
                    corrected_nodes.append({'node_id': nd['node_id'],
                                            'devices': [nd['devices'][0]]})
                else:
                    corrected_nodes.append(nd)
            nodes = corrected_nodes
        task_id, n_models = _api._create_scenario_task(
            nodes, _auto_switch, secs, name,
            init_write=init_write, init_bs=init_bs, init_seconds=init_seconds,
            per_device=per_device,
            auto_start=auto_start)
        result = {
            'task_id': task_id,
            'mode': 'scenario',
            'auto_start': auto_start,
            'scenarios': _auto_switch,
            'per_device': per_device,
            'models': n_models,
            'estimated_seconds': n_models * secs + 600,
            'auto_switched': (
                '调用方用矩阵模式创建"单卷/单节点/存储池性能测试"，已自动切换为'
                '平台标准场景模式（%s）。矩阵模式手工 bs/rw 无法覆盖标准测试集'
                '（7k/11k/117k/1025k 特征块大小、1D+128D 双队列、场景级 precondition'
                ' 预写语义）。如确需自定义矩阵，请改 task_name 避免含"单卷/单节点/'
                '存储池性能"字样，或直接使用 scenario_names 显式声明场景。'
                % '、'.join(_auto_switch)),
            'hint': '场景模式（平台场景库引用，由矩阵模式自动纠正）。预写走场景级'
                    ' precondition（如"单节点_写"自动预写）。用 get_task_status 轮询；'
                    '完成后用 get_task_perf 取结果、check_latency_threshold 做门禁判定。',
        }
        if auto_created_volumes:
            result['auto_created_volumes'] = auto_created_volumes
            result['devices'] = [d for nd in nodes for d in nd['devices']]
            result['hint'] += (' 已自动建卷 %d 个（清理用脚本270，poolid=%s，'
                               'keyword=fio_per）。' % (len(auto_created_volumes), args.get('poolid')))
        return result

    bs = args['bs']
    iodepth = args.get('iodepth', 1)
    numjobs = args.get('numjobs', 1)
    rwmixread = args.get('rwmixread', 70)
    task_id = _api._create_io_task(nodes, bs, rw, iodepth, numjobs, rwmixread,
                                   secs, name, init_write=init_write, init_bs=init_bs,
                                   init_seconds=init_seconds, auto_start=auto_start)
    n_models = len(bs) * len(rw) * len(nodes)  # 同节点多设备合并为一个子任务
    matrix_result = {
        'task_id': task_id,
        'mode': 'matrix',
        'auto_start': auto_start,
        'models': n_models,
        'estimated_seconds': n_models * secs + (init_seconds if init_write else 120),
        'hint': '用 get_task_status 轮询（completed/partial_failed/failed 为终态）；'
                '完成后用 get_task_perf 取结果、check_latency_threshold 做门禁判定。',
    }
    if auto_created_volumes:
        matrix_result['auto_created_volumes'] = auto_created_volumes
        matrix_result['devices'] = [d for nd in nodes for d in nd['devices']]
        matrix_result['hint'] += (' 已自动建卷 %d 个（清理用脚本270，poolid=%s，'
                                  'keyword=fio_per）。' % (len(auto_created_volumes), args.get('poolid')))
    return matrix_result


@mcp_tool(
    'run_background_io',
    description=(
        '启动持续背景 IO 任务（贯穿整个测试场景，如基线 50%/60% 压力、'
        '灌池到指定容量）。单模型长时间运行，可 pause/resume。返回 task_id。'
        '【重要】要连流水线时 auto_start 必须为 False（默认），由流水线调度启动，'
        '否则背景 IO 会立即运行污染其他测试。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'nodes': {
                'type': 'array',
                'items': {
                    'type': 'object',
                    'properties': {
                        'node_id': {'type': 'integer'},
                        'devices': {'type': 'array', 'items': {'type': 'string'}},
                    },
                    'required': ['node_id', 'devices'],
                },
            },
            'bs': {'type': 'string', 'default': '32k'},
            'rw': {'type': 'string', 'default': 'randread'},
            'iodepth': {'type': 'integer', 'default': 128},
            'numjobs': {'type': 'integer', 'default': 1},
            'runtime': {'type': 'integer', 'default': 86400, 'description': '总时长（秒）'},
            'task_name': {'type': 'string', 'default': ''},
            'auto_start': {'type': 'boolean', 'default': False,
                           'description': '是否立即启动。默认 False（仅创建）。'
                           '连流水线时必须 False，由流水线调度；独立执行才设 True。'},
        },
        'required': ['nodes'],
    },
)
def tool_run_background_io(args):
    nodes = args['nodes']
    # 真值归一化（同 run_io_task：客户端可能传字符串 boolean）
    _as_bg_bool = (lambda v: v.strip().lower() in ('true', '1', 'yes')
                   if isinstance(v, str) else bool(v))
    auto_start = _as_bg_bool(args.get('auto_start', False))
    task_id = _api._create_background_task(
        nodes, args.get('bs', '32k'), args.get('rw', 'randread'),
        args.get('iodepth', 128), args.get('numjobs', 1),
        args.get('runtime', 86400), args.get('task_name', ''),
        auto_start=auto_start)
    return {
        'task_id': task_id,
        'auto_start': auto_start,
        'hint': ('背景 IO 已启动。可用 pause_task/resume_task/stop_task 控制。'
                 if auto_start else
                 '背景 IO 任务已创建（未启动）。连流水线后由流水线调度启动；'
                 '独立启动可用 run_script 或平台界面。'),
    }


# ============================================================
# 任务查询工具
# ============================================================

@mcp_tool(
    'get_task_status',
    description='查询任务状态：总体状态 + 每子任务状态（含 IO 模型标签）。',
    inputSchema={
        'type': 'object',
        'properties': {'task_id': {'type': 'integer'}},
        'required': ['task_id'],
    },
)
def tool_get_task_status(args):
    task_id = args['task_id']
    task = _api.TaskModel.get_by_id(task_id)
    if not task:
        raise ValueError('任务 %s 不存在' % task_id)
    rows = _api._task_nodes_rows(task_id)
    by_status = {}
    for r in rows:
        by_status[r['status']] = by_status.get(r['status'], 0) + 1
    terminal = task['status'] in (
        'completed', 'partial_failed', 'failed', 'cancelled', 'stopped',
        'timeout', 'force_stopped')
    return {
        'task_id': task_id,
        'status': task['status'],
        'terminal': terminal,
        'started_at': task.get('started_at'),
        'finished_at': task.get('finished_at'),
        'subtasks': [{'id': r['id'], 'model': '%s/%s/%sD' % (r['fio_bs'], r['fio_rw'], r['fio_iodepth']),
                      'node': r['node_id'], 'devices': r['devices'],
                      'status': r['status'], 'error': (r.get('error_msg') or '')[:120]}
                     for r in rows[:60]],
        'summary': by_status,
    }


@mcp_tool(
    'get_task_perf',
    description=(
        '查询任务性能结果：每 IO 模型（bs/rw/iodepth）的 IOPS、BW、'
        'lat_avg、P99/P99.9/P99.99、max 时延汇总（来自 FIO 官方 JSON 汇总，'
        '多节点/多设备取平均值）。任务完成后再查。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {'task_id': {'type': 'integer'}},
        'required': ['task_id'],
    },
)
def tool_get_task_perf(args):
    task_id = args['task_id']
    task = _api.TaskModel.get_by_id(task_id)
    if not task:
        raise ValueError('任务 %s 不存在' % task_id)
    rows = [r for r in _api._task_nodes_rows(task_id) if r['status'] == 'completed']
    if not rows:
        return {'task_id': task_id, 'status': task['status'],
                'message': '暂无已完成子任务'}
    models = {}
    for r in rows:
        key = '%s/%s/%sD' % (r['fio_bs'], r['fio_rw'], r['fio_iodepth'])
        m = models.setdefault(key, {'count': 0, 'iops': 0, 'bw': 0, 'lat_avg': 0,
                                    'lat_p99': 0, 'lat_p999': 0, 'lat_p9999': 0,
                                    'lat_max': 0})
        m['count'] += 1
        for f, k in [('iops', 'iops'), ('bw', 'bw'), ('lat_avg', 'lat_avg'),
                     ('lat_99', 'lat_p99'), ('lat_999', 'lat_p999'),
                     ('lat_9999', 'lat_p9999'), ('lat_max', 'lat_max')]:
            m[k] += (r.get(f) or 0)
    for m in models.values():
        for k in list(m.keys()):
            if k != 'count':
                m[k] = round(m[k] / m['count'], 2)
    return {
        'task_id': task_id,
        'status': task['status'],
        'models': models,
        'note': 'IOPS/BW/lat 为该模型全部节点设备平均值；时延单位 us。',
    }


@mcp_tool(
    'check_latency_threshold',
    description=(
        '性能门禁判定：检查任务每秒采样的 P99 与最大时延是否超过阈值'
        '（默认 100ms，超时即 FAIL）。返回 PASS/FAIL + 超标明细'
        '（哪个 IO 模型、哪一秒、P99/max 值）。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'task_id': {'type': 'integer'},
            'threshold_us': {'type': 'integer', 'default': 100000,
                             'description': '阈值（微秒），默认 100000=100ms'},
            'check_p99': {'type': 'boolean', 'default': True},
            'check_max': {'type': 'boolean', 'default': True},
        },
        'required': ['task_id'],
    },
)
def tool_check_latency_threshold(args):
    task_id = args['task_id']
    threshold = args.get('threshold_us', 100000)
    check_p99 = args.get('check_p99', True)
    check_max = args.get('check_max', True)
    conn = _api.get_db_connection()
    try:
        c = conn.cursor()
        if check_p99 and check_max:
            c.execute(
                'SELECT tn.id, tn.fio_bs, tn.fio_rw, tn.fio_iodepth, ls.second, '
                'ls.lat_p99, ls.lat_max FROM latency_samples ls '
                'JOIN task_nodes tn ON tn.id = ls.task_node_id '
                'WHERE ls.task_id = ? AND (ls.lat_p99 > ? OR ls.lat_max > ?) '
                'ORDER BY ls.task_node_id, ls.second LIMIT 200',
                (task_id, threshold, threshold))
        elif check_p99:
            c.execute(
                'SELECT tn.id, tn.fio_bs, tn.fio_rw, tn.fio_iodepth, ls.second, '
                'ls.lat_p99, ls.lat_max FROM latency_samples ls '
                'JOIN task_nodes tn ON tn.id = ls.task_node_id '
                'WHERE ls.task_id = ? AND ls.lat_p99 > ? '
                'ORDER BY ls.task_node_id, ls.second LIMIT 200',
                (task_id, threshold))
        else:
            c.execute(
                'SELECT tn.id, tn.fio_bs, tn.fio_rw, tn.fio_iodepth, ls.second, '
                'ls.lat_p99, ls.lat_max FROM latency_samples ls '
                'JOIN task_nodes tn ON tn.id = ls.task_node_id '
                'WHERE ls.task_id = ? AND ls.lat_max > ? '
                'ORDER BY ls.task_node_id, ls.second LIMIT 200',
                (task_id, threshold))
        violations = [dict(r) for r in c.fetchall()]
    finally:
        conn.close()
    status = 'FAIL' if violations else 'PASS'
    return {
        'task_id': task_id,
        'status': status,
        'threshold_us': threshold,
        'violation_count': len(violations),
        'violations': [
            {'subtask': v['id'], 'model': '%s/%s/%sD' % (v['fio_bs'], v['fio_rw'], v['fio_iodepth']),
             'second': v['second'], 'p99_us': v['lat_p99'], 'max_us': v['lat_max']}
            for v in violations[:100]
        ],
        'note': 'P99 或最大时延超过阈值即 FAIL（阈值口径：超标=失败）。',
    }


# ============================================================
# 任务控制工具
# ============================================================

@mcp_tool(
    'pause_task',
    description='暂停任务（SIGTERM FIO + 采集已有数据，子任务断点保留，可 resume 续跑）。',
    inputSchema={
        'type': 'object',
        'properties': {'task_id': {'type': 'integer'}},
        'required': ['task_id'],
    },
)
def tool_pause_task(args):
    from services.task_engine.orchestrator import TaskEngine
    raw = TaskEngine().pause(args['task_id'])
    return _api._control_result(raw)


@mcp_tool(
    'resume_task',
    description='恢复已暂停的任务（保留已完成子任务数据，只跑未完成部分）。',
    inputSchema={
        'type': 'object',
        'properties': {'task_id': {'type': 'integer'}},
        'required': ['task_id'],
    },
)
def tool_resume_task(args):
    from services.task_rerun_service import TaskRerunService
    raw = TaskRerunService.resume(args['task_id'])
    return _api._control_result(raw)


@mcp_tool(
    'stop_task',
    description='停止任务并采集已产生的数据（终态：stopped/cancelled）。',
    inputSchema={
        'type': 'object',
        'properties': {'task_id': {'type': 'integer'}},
        'required': ['task_id'],
    },
)
def tool_stop_task(args):
    from services.task_engine.orchestrator import TaskEngine
    raw = TaskEngine().stop_task(args['task_id'])
    return _api._control_result(raw)


# ============================================================
# 预置场景一键执行
# ============================================================

@mcp_tool(
    'run_scenario',
    description=(
        '一键执行预置性能场景（串起 创卷脚本→初始化写→IO矩阵→P99门禁→结果汇总）。'
        '预置场景：io_matrix_1T（单卷全矩阵，先 1M 顺序覆盖写）、'
        'io_matrix_raw（不初始化写）、fault_observe（背景 IO + 故障注入 + 观察恢复）。'
        '返回 task_id（IO 任务）+ 每步执行结果。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'scenario': {'type': 'string',
                         'enum': ['io_matrix_1T', 'io_matrix_raw', 'fault_observe']},
            'nodes': {'type': 'array', 'items': {
                'type': 'object',
                'properties': {
                    'node_id': {'type': 'integer'},
                    'devices': {'type': 'array', 'items': {'type': 'string'}},
                },
                'required': ['node_id', 'devices'],
            }},
            'bs': {'type': 'array', 'items': {'type': 'string'}},
            'rw': {'type': 'array', 'items': {'type': 'string'}},
            'iodepth': {'type': 'integer', 'default': 1},
            'per_model_seconds': {'type': 'integer', 'default': 120},
            'threshold_us': {'type': 'integer', 'default': 100000},
            'task_name': {'type': 'string', 'default': ''},
        },
        'required': ['scenario', 'nodes'],
    },
)
def tool_run_scenario(args):
    scenario = args['scenario']
    nodes = args['nodes']
    steps = []
    bs = args.get('bs', ['4k', '128k'])
    rw = args.get('rw', ['read', 'randread'])
    iodepth = args.get('iodepth', 1)
    secs = args.get('per_model_seconds', 120)
    threshold = args.get('threshold_us', 100000)
    name = args.get('task_name') or ('MCP-SCENARIO-%s' % scenario)

    if scenario == 'fault_observe':
        # 背景 IO 长跑（故障观察模式）：Agent 自行在故障注入前后 pause/观察
        task_id = _api._create_background_task(
            nodes, '32k', 'randread', 128, 1, 1800, name + '-bg')
        steps.append('背景 IO 已启动 task_id=%s（30min），随后可用 run_script 注入故障'
                     '（脚本 267 杀osd / 289 杀idx），用 check_latency_threshold 观察'
                     '恢复（预期 3min 内 P99 回落）' % task_id)
        return {'scenario': scenario, 'task_id': task_id, 'steps': steps}

    init_write = (scenario == 'io_matrix_1T')
    task_id = _api._create_io_task(nodes, bs, rw, iodepth, 1, 70, secs, name,
                                   init_write=init_write, init_bs='1M')
    n_models = len(bs) * len(rw) * len(nodes)  # 同节点多设备合并为一个子任务
    steps.append('任务已创建 task_id=%s（%d 模型 × %ds%s）'
                 % (task_id, n_models, secs,
                    '，含 1M 顺序覆盖写初始化' if init_write else ''))
    steps.append('get_task_status 轮询终态 → get_task_perf 取结果 → '
                 'check_latency_threshold(threshold_us=%s) 门禁判定' % threshold)
    return {'scenario': scenario, 'task_id': task_id, 'steps': steps}
