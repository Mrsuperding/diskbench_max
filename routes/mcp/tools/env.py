# -*- coding: utf-8 -*-
"""环境查询 MCP 工具（第一阶段拆分自 routes/mcp_api.py，零行为变更）。"""
from routes.mcp_api import mcp_tool


@mcp_tool(
    'list_nodes',
    description=(
        '列出平台全部执行节点（node_id/host/name/status），选择 IO/脚本执行目标用。'
        '可选 keyword 按 host/name 过滤。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {'keyword': {'type': 'string', 'default': ''}},
    },
)
def tool_list_nodes(args):
    from models.node import NodeModel
    nodes = NodeModel.get_all()
    # 不截断（曾截断 60 个导致 FSM 等高 ID 节点查不到）
    keyword = (args or {}).get('keyword', '')
    if keyword:
        kw = str(keyword).lower()
        nodes = [n for n in nodes
                 if kw in str(n.get('host') or '').lower()
                 or kw in str(n.get('name') or '').lower()]
    return {'nodes': [{'node_id': n['id'], 'host': n.get('host'),
                       'name': n.get('name'), 'status': n.get('status')}
                      for n in nodes]}
