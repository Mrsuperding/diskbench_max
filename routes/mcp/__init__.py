# -*- coding: utf-8 -*-
"""MCP Server 包（第一阶段拆分：P0 职责分离 + P1 统一注册）

模块布局：
  transport.py   — SSE / streamable-http 端点 + JSON-RPC 分发（协议层）
  tools/         — 工具实现（按业务域分组，定义+实现经 mcp_tool 统一注册）
    io.py        — IO 任务（run_io_task/run_background_io/状态/性能/门禁/控制/run_scenario）
    scripts.py   — 平台脚本执行（list_scripts/run_script/query_execution）
    review.py    — 参数下发人工审核门禁（get_failed_params/run_script_with_review/
                   choose_review_decision）
    qos.py       — QoS 关联（associate/disassociate）
    env.py       — 环境查询（list_nodes）
    volume.py    — 节点/卷保障（ensure_node/ensure_volume）
    pipeline.py  — 流水线构建（create_pipeline）

【导入契约】永远 import routes.mcp_api（组合根），不要直接 import
routes.mcp.tools.*——工具模块通过 `import routes.mcp_api as _api` 做调用时
符号解析（保持 unittest.mock.patch('routes.mcp_api.X') 的接缝语义），
先导工具模块会形成部分初始化环。
"""
