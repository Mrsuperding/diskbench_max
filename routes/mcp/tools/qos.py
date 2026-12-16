# -*- coding: utf-8 -*-
"""QoS 类 MCP 工具（第一阶段拆分自 routes/mcp_api.py，零行为变更）。"""
import routes.mcp_api as _api
from routes.mcp_api import mcp_tool


@mcp_tool(
    'associate_qos',
    description=(
        '关联 QoS 策略到存储池（REST /dsware/service/v1/qos/storagePool/associate，'
        'body {"qosName","poolIds","qosType"}）。经平台节点上执行 curl 到 FSM。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'qos_name': {'type': 'string'},
            'pool_ids': {'type': 'array', 'items': {'type': 'integer'}},
            'qos_type': {'type': 'integer', 'default': 0,
                         'description': '0=持久化 QoS, 1=非持久化'},
            'fsm_host': {'type': 'string', 'description': 'FSM 管理面地址（含端口）'},
            'node_id': {'type': 'integer',
                        'description': '执行 curl 的平台节点 ID（需与 FSM 网络可达）'},
            'auth': {'type': 'string', 'default': '',
                     'description': '可选 Authorization 头（FSM REST 鉴权）'},
        },
        'required': ['qos_name', 'pool_ids', 'fsm_host', 'node_id'],
    },
)
def tool_associate_qos(args):
    pool_ids = args['pool_ids']
    body = {'qosName': args['qos_name'],
            'poolIds': [int(p) for p in pool_ids]}
    if args.get('qos_type') is not None:
        body['qosType'] = int(args['qos_type'])
    execution_id = _api._qos_curl(
        args['node_id'], args['fsm_host'],
        '/dsware/service/v1/qos/storagePool/associate', body,
        args.get('auth', ''))
    return {'execution_id': execution_id,
            'hint': 'query_execution 查看 HTTP 状态码与响应体。'}


@mcp_tool(
    'disassociate_qos',
    description='解除 QoS 策略与存储池的关联（REST .../qos/storagePool/disassociate）。',
    inputSchema={
        'type': 'object',
        'properties': {
            'qos_name': {'type': 'string'},
            'pool_ids': {'type': 'array', 'items': {'type': 'integer'}},
            'fsm_host': {'type': 'string'},
            'node_id': {'type': 'integer'},
            'auth': {'type': 'string', 'default': ''},
        },
        'required': ['qos_name', 'pool_ids', 'fsm_host', 'node_id'],
    },
)
def tool_disassociate_qos(args):
    body = {'qosName': args['qos_name'],
            'poolIds': [int(p) for p in args['pool_ids']]}
    execution_id = _api._qos_curl(
        args['node_id'], args['fsm_host'],
        '/dsware/service/v1/qos/storagePool/disassociate', body,
        args.get('auth', ''))
    return {'execution_id': execution_id,
            'hint': 'query_execution 查看 HTTP 状态码与响应体。'}
