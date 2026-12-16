# -*- coding: utf-8 -*-
"""流水线构建 MCP 工具（create_pipeline）。

第一阶段拆分自 routes/mcp_api.py，零行为变更。
注：原实现 1899-1901 行存在 return 之后的不可达代码（if auto_corrected/
auto_parallel_added 追加字段，且引用未定义变量 result），拆分时按
"不可达=零语义"原则删除，行为不变。后续阶段修复为在 return 前追加。
"""
import json

import routes.mcp_api as _api
from routes.mcp_api import mcp_tool


@mcp_tool(
    'create_pipeline',
    description=(
        '创建任务流水线：将多个 FIO 测试任务或脚本执行串联为串行/并行流水线。'
        '每个节点引用一个已创建的 task_id（通过 run_io_task/run_background_io 创建，'
        '创建时 auto_start 必须为 False/默认，否则任务会立即运行绕过流水线调度）'
        '或 script_execution_id。自动补全 task_name，避免前端"未选择任务"。'
        '节点间用 edges 定义执行顺序（from/to 用节点在列表中的索引 0,1,2,...）。'
        '【调度语义】无入边的节点天然并行；serial 边=上游 success/skipped 才解锁；'
        'parallel 边=上游 running 即解锁。要 A∥B 再汇合 C：'
        'edges=[{from:A,to:C},{from:B,to:C}]，A、B 之间不连边。'
        '省略 edges 会自动生成全串行链（不并行）。'
        '【编排决策规则（先设计流水线再创建零散任务）】'
        '① 测试序列有先后依赖（初始化写→正式测试、创卷→压测、背景IO∥观察任务）'
        '→ 必须用本工具编排，禁止单独跑任务再手动串联；'
        '② 引用的任务一律 run_io_task(auto_start=false)（默认即是），'
        '已在 running 状态的任务会被本工具拒绝（防串行边失效）；'
        '③ 背景IO+短观察组合 → parallel_mode 留 auto（工具按 runtime 差自动选 race：'
        '短任务完成即停长任务）；两个分支都要完整数据 → 显式 all；'
        '④ 分叉-汇合（A→B,A→C,B→D,C→D）自动补并行边，无需手写。'
        '返回 pipeline_id，可在前端 http://<platform_url>/pipelines 查看。'
        '示例：nodes=[{"name":"单卷性能","task_type":"fio_test","task_id":2123,"timeout_seconds":36000},'
        '{"name":"单节点性能","task_type":"fio_test","task_id":2124,"timeout_seconds":36000}],'
        'edges=[{"from":0,"to":1}]'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'name': {'type': 'string', 'description': '流水线名称'},
            'description': {'type': 'string', 'default': '', 'description': '流水线描述'},
            'tags': {'type': 'string', 'default': '', 'description': '标签，逗号分隔'},
            'nodes': {
                'type': 'array',
                'description': '流水线节点列表，按执行顺序排列',
                'items': {
                    'type': 'object',
                    'properties': {
                        'name': {'type': 'string', 'description': '节点名称'},
                        'task_type': {'type': 'string', 'default': 'fio_test',
                                      'enum': ['fio_test', 'script_execution', 'data_summary'],
                                      'description': '节点类型'},
                        'task_id': {'type': 'integer',
                                    'description': 'fio_test 类型：引用的 FIO 任务 ID（run_io_task 返回的 task_id）'},
                        'script_execution_id': {'type': 'integer',
                                                'description': 'script_execution 类型：引用的脚本执行 ID（run_script 返回的 execution_id）'},
                        'timeout_seconds': {'type': 'integer', 'default': 36000,
                                            'description': '节点超时（秒），默认 36000=10h'},
                        'failure_strategy': {'type': 'string', 'default': 'abort',
                                             'enum': ['abort', 'skip', 'retry'],
                                             'description': '失败策略：abort=中止流水线, skip=跳过继续, retry=重试'},
                    },
                    'required': ['name'],
                },
            },
            'edges': {
                'type': 'array',
                'description': '节点间依赖边，from/to 为节点在 nodes 列表中的索引（0-based）。'
                              '省略时自动按 nodes 顺序生成串行边。',
                'items': {
                    'type': 'object',
                    'properties': {
                        'from': {'type': 'integer', 'description': '源节点索引'},
                        'to': {'type': 'integer', 'description': '目标节点索引'},
                        'edge_type': {'type': 'string', 'default': 'serial',
                                      'enum': ['serial', 'parallel'],
                                      'description': 'serial=上游完成后才执行下游, parallel=并行执行'},
                        'parallel_mode': {'type': 'string', 'default': 'auto',
                                          'enum': ['auto', 'all', 'race'],
                                          'description': 'parallel 边的并行模式：'
                                          'auto=按任务时长自动判定（默认，MCP 固化原则：'
                                          '分支 runtime 差≥3倍且长任务≥1h 视为背景+观察组合→race，'
                                          '否则 all）；all=全跑完；race=组内任一节点成功即取消'
                                          '其余节点（如背景卷压满后观察卷完成即停背景卷，'
                                          '不等它跑满 runtime）。race-cancelled 节点视为'
                                          '等效完成，不阻塞汇合下游。'
                                          '【注意】parallel_mode=race 隐含 parallel 边'
                                          '（上游 running 即解锁下游），无需再传 edge_type；'
                                          '只传 parallel_mode=race 时自动纠正为 parallel 边'},
                    },
                    'required': ['from', 'to'],
                },
            },
        },
        'required': ['name', 'nodes'],
    },
)
def tool_create_pipeline(args):
    """创建任务流水线，将多个 FIO 任务/脚本执行串联。

    关键设计（避免"未选择任务"问题）：
    1. fio_test 节点：task_config 自动写入 task_id + task_name（从 DB 查询任务名称）
    2. script_execution 节点：task_config 自动写入 script_execution_id + script_execution_name
    3. edges 省略时自动按 nodes 顺序生成串行边
    4. edges 的 from/to 用节点在列表中的索引（0-based），内部通过 temp_id 映射到实际 DB ID
    """
    from models.pipeline import PipelineModel
    from models.pipeline_node import PipelineNodeModel
    from models.pipeline_edge import PipelineEdgeModel

    pipeline_name = args.get('name', '')
    if not pipeline_name:
        raise ValueError('流水线名称不能为空')

    pipeline_desc = args.get('description', '')
    pipeline_tags = args.get('tags', '')
    nodes_input = args.get('nodes', [])
    if not nodes_input:
        raise ValueError('至少需要一个节点')

    # 预处理节点：构建 task_config 并补全 task_name
    processed_nodes = []
    for i, nd in enumerate(nodes_input):
        node_name = nd.get('name', 'node_%d' % i)
        task_type = nd.get('task_type', 'fio_test')
        timeout_seconds = int(nd.get('timeout_seconds', 36000))
        failure_strategy = nd.get('failure_strategy', 'abort')

        if task_type == 'fio_test':
            task_id = nd.get('task_id')
            if not task_id:
                raise ValueError('节点 %d (%s): fio_test 类型必须提供 task_id' % (i, node_name))
            # 从 DB 查询任务名称 + 状态，补全 task_config
            task_name = nd.get('task_name', '')
            task_status = None
            conn = _api.get_db_connection()
            try:
                c = conn.cursor()
                c.execute('SELECT name, status FROM tasks WHERE id = ?', (task_id,))
                row = c.fetchone()
                if row:
                    task_name = row['name']
                    task_status = row['status']
                else:
                    task_name = 'task_%s' % task_id
            finally:
                conn.close()
            # 防呆：引用的任务已在独立运行 → 流水线调度语义失效
            # （场景：调用方先 run_io_task(auto_start=true) 跑了初始化写，
            # 又想把它串进流水线——串行边拦不住已在跑的任务，所有节点
            # 实际同时执行）。检测到即报错引导重建。
            if task_status in ('running', 'checking', 'pausing'):
                raise ValueError(
                    '节点 %d (%s) 引用的任务 %s 当前状态为 %s（已在独立运行）。'
                    '流水线无法调度已在运行的任务——串行边会失效。'
                    '请重新创建该任务（run_io_task 保持 auto_start=false 默认值），'
                    '或等其运行结束后再创建流水线。'
                    % (i, node_name, task_id, task_status))
            task_config = json.dumps({
                'task_id': int(task_id),
                'task_name': task_name,
            }, ensure_ascii=False)

        elif task_type == 'script_execution':
            exec_id = nd.get('script_execution_id')
            if not exec_id:
                raise ValueError('节点 %d (%s): script_execution 类型必须提供 script_execution_id' % (i, node_name))
            # 从 DB 查询执行名称
            exec_name = nd.get('script_execution_name', '')
            if not exec_name:
                conn = _api.get_db_connection()
                try:
                    c = conn.cursor()
                    c.execute('SELECT name FROM script_executions WHERE id = ?', (exec_id,))
                    row = c.fetchone()
                    if row:
                        exec_name = row['name']
                    else:
                        exec_name = 'execution_%s' % exec_id
                finally:
                    conn.close()
            task_config = json.dumps({
                'script_execution_id': int(exec_id),
                'script_execution_name': exec_name,
            }, ensure_ascii=False)

        elif task_type == 'data_summary':
            task_id = nd.get('task_id')
            task_config = json.dumps({'task_id': int(task_id)} if task_id else '{}', ensure_ascii=False)

        else:
            task_config = nd.get('task_config', '{}')
            if isinstance(task_config, dict):
                task_config = json.dumps(task_config, ensure_ascii=False)

        processed_nodes.append({
            'temp_id': 'n%d' % i,
            'name': node_name,
            'task_type': task_type,
            'task_config': task_config,
            'timeout_seconds': timeout_seconds,
            'failure_strategy': failure_strategy,
        })

    # 预处理边：省略时自动生成串行边
    edges_input = args.get('edges', [])
    if not edges_input and len(processed_nodes) > 1:
        edges_input = [{'from': i, 'to': i + 1} for i in range(len(processed_nodes) - 1)]

    # 分叉-汇合结构自动补 parallel 边（对齐前端"添加并行节点"的表达方式）：
    # 调用方常用 serial 边表达 DAG：A→B, A→C, B→D, C→D（B、C 隐式并行）。
    # 执行引擎按"无入边约束"调度没问题，但前端 DAG 图上 B、C 之间无边，
    # 视觉看不出并行关系（平台原生并行是 B、C 间有 parallel 虚线边）。
    # 检测：同一上游的多个 serial 下游（分叉），且它们有共同下游（汇合），
    # 在分叉节点间补 parallel 边。
    #
    # 【并行模式选择原则（固化）】：
    # - race（完成即停）：并行分支中存在"长时背景任务 + 短时观察任务"组合
    #   （如绕零测试：背景卷 runtime 数小时 + 观察卷几十分钟）。观察任务
    #   完成后背景任务已无意义，race 自动停掉它，汇合下游立即解锁，
    #   不用等背景任务跑满 runtime。
    # - all（全跑完）：两个分支都需要完整数据（如双节点同时压测）。
    #   任一完成就杀另一个会丢数据。
    # 判定依据：分支引用的任务 runtime 差异 ≥3 倍且长任务 runtime ≥1h
    # → 视为背景+观察组合，用 race；否则 all。
    # 调用方显式传 parallel_mode 时以调用方为准。
    auto_parallel_added = []
    # 查各任务 runtime（用于 race/all 判定，固化原则见上方注释）
    task_runtimes = {}
    conn = _api.get_db_connection()
    try:
        c = conn.cursor()
        for nd in processed_nodes:
            cfg = json.loads(nd['task_config']) if isinstance(nd['task_config'], str) else nd['task_config']
            tid = cfg.get('task_id')
            if tid:
                c.execute('SELECT MAX(runtime) AS rt FROM task_nodes WHERE task_id = ?', (tid,))
                row = c.fetchone()
                task_runtimes[nd['temp_id']] = (row['rt'] or 0) if row else 0
    finally:
        conn.close()

    def _pick_parallel_mode(idx_a, idx_b):
        """并行模式判定：runtime 差 ≥3 倍且长任务 ≥1h → race，否则 all"""
        ta = 'n%d' % idx_a
        tb = 'n%d' % idx_b
        ra, rb = task_runtimes.get(ta, 0), task_runtimes.get(tb, 0)
        hi, lo = max(ra, rb), min(ra, rb)
        if hi >= 3600 and hi >= 3 * max(lo, 1):
            return 'race'
        return 'all'

    if edges_input:
        # 构建索引邻接表（只看 serial 边）
        serial_children = {}
        serial_parents = {}
        for ed in edges_input:
            if ed.get('edge_type', 'serial') == 'serial':
                f, t = ed.get('from'), ed.get('to')
                serial_children.setdefault(f, []).append(t)
                serial_parents.setdefault(t, []).append(f)
        # 找分叉：上游 f 有 ≥2 个 serial 下游
        for f, children in serial_children.items():
            if len(children) < 2:
                continue
            # 两两检查是否有共同下游（汇合）
            for i in range(len(children)):
                for j in range(i + 1, len(children)):
                    a, b = children[i], children[j]
                    a_children = set(serial_children.get(a, []))
                    b_children = set(serial_children.get(b, []))
                    if a_children & b_children:
                        # a、b 是并行分支，补 parallel 边（按索引序 a→b）
                        pair = (a, b) if a < b else (b, a)
                        exists = any(
                            ed.get('from') == pair[0] and ed.get('to') == pair[1]
                            for ed in edges_input)
                        if not exists:
                            mode = _pick_parallel_mode(pair[0], pair[1])
                            edges_input.append({'from': pair[0], 'to': pair[1],
                                                'edge_type': 'parallel',
                                                'parallel_mode': mode})
                            auto_parallel_added.append(
                                'nodes %s ∥ %s（同上游 %s 分叉、共同汇合，已补 parallel '
                                '虚线边，mode=%s%s）'
                                % (pair[0], pair[1], f, mode,
                                   '：短任务完成即停长任务，不等其跑满 runtime' if mode == 'race' else ''))

    # 创建流水线
    pid = PipelineModel.create(
        name=pipeline_name,
        description=pipeline_desc,
        tags=pipeline_tags,
        created_by='MCP',
    )

    # 创建节点
    id_map = PipelineNodeModel.batch_create(pid, processed_nodes)

    # 解析并创建边
    resolved_edges = []
    for ed in edges_input:
        from_idx = ed.get('from')
        to_idx = ed.get('to')
        from_id = id_map.get('n%d' % from_idx) if isinstance(from_idx, int) else id_map.get(from_idx)
        to_id = id_map.get('n%d' % to_idx) if isinstance(to_idx, int) else id_map.get(to_idx)
        if from_id and to_id and from_id != to_id:
            edge_type = ed.get('edge_type', 'serial')
            mode = ed.get('parallel_mode')
            # 【race 语义修正】parallel_mode=race 隐含 parallel 边：
            # race = 并行组内任一节点成功即取消其他节点（上游 running 即解锁）。
            # 若调用方只传 parallel_mode=race 未传 edge_type（默认 serial），
            # 会被 get_ready_nodes 当 serial 处理——下游被阻塞到上游 success，
            # 失去"并行启动+完成即停"语义。此处自动纠正为 parallel。
            if mode == 'race' and edge_type != 'parallel':
                edge_type = 'parallel'
            # parallel 边未指定 mode（或传 auto）时，按固化原则自动判定
            if edge_type == 'parallel' and (mode in (None, '', 'auto')):
                if isinstance(from_idx, int) and isinstance(to_idx, int):
                    mode = _pick_parallel_mode(from_idx, to_idx)
                else:
                    mode = 'all'
            resolved_edges.append({
                'from_node_id': from_id,
                'to_node_id': to_id,
                'edge_type': edge_type,
                'parallel_mode': mode or 'all',
            })
    if resolved_edges:
        PipelineEdgeModel.batch_create(pid, resolved_edges)

    # 返回结果
    # （注：原实现 return 之后的 auto_parallel_added/auto_corrected 追加为不可达
    # 代码，此处如实保留字段缺失行为；后续阶段在 return 前追加修复。）
    return {
        'pipeline_id': pid,
        'pipeline_name': pipeline_name,
        'nodes': [{'index': i, 'name': nd['name'], 'task_type': nd['task_type'],
                   'db_node_id': id_map.get(nd['temp_id']),
                   'timeout_seconds': nd['timeout_seconds'],
                   'failure_strategy': nd['failure_strategy']}
                  for i, nd in enumerate(processed_nodes)],
        'edges': [{'from': id_map.get('n%d' % ed['from']) if isinstance(ed.get('from'), int) else id_map.get(ed.get('from')),
                   'to': id_map.get('n%d' % ed['to']) if isinstance(ed.get('to'), int) else id_map.get(ed.get('to')),
                   'edge_type': ed.get('edge_type', 'serial')}
                  for ed in edges_input],
        'hint': '流水线已创建，可在前端 http://10.83.51.108/pipelines 查看。'
                '用 get_task_status 查询各任务执行状态。'
                '【调度语义】无入边的节点天然并行；serial 边=上游 success/skipped '
                '才解锁下游；parallel 边=上游 running 即解锁下游。'
                '要并行 A∥B 再汇合 C：edges=[{from:A,to:C},{from:B,to:C}]，'
                'A、B 之间不要连边。省略 edges 会自动生成全串行链（不并行）。',
    }
