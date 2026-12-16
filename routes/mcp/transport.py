# -*- coding: utf-8 -*-
"""MCP HTTP 传输层：SSE（2024-11-05）+ Streamable HTTP（2025-03-26+）+ JSON-RPC 分发。

从 routes/mcp_api.py 拆出（第一阶段 P0），零行为变更：
  - 端点、路由、状态码、响应体与原实现逐行一致
  - 经 _api（routes.mcp_api）做调用时符号解析，保持
    unittest.mock.patch('routes.mcp_api.X') 接缝不变
"""
import json
import queue
import uuid

from flask import Blueprint, Response, request, jsonify

import routes.mcp_api as _api

mcp_bp = Blueprint('mcp', __name__, url_prefix='/mcp')


def _sse_event(event, data):
    return 'event: %s\ndata: %s\n\n' % (event, json.dumps(data, ensure_ascii=False))


# ============================================================
# JSON-RPC 分发
# ============================================================

def _handle_jsonrpc(msg):
    """处理一条 JSON-RPC 请求，返回响应 dict（通知返回 None）"""
    method = msg.get('method')
    msg_id = msg.get('id')

    if method == 'initialize':
        # 协议版本协商（MCP 规范）：支持客户端请求的版本则回显同版本，
        # 否则回应服务器默认版本
        requested = (msg.get('params') or {}).get('protocolVersion')
        negotiated = (requested if requested in _api._SUPPORTED_PROTOCOL_VERSIONS
                      else _api.PROTOCOL_VERSION)
        return {
            'jsonrpc': '2.0', 'id': msg_id,
            'result': {
                'protocolVersion': negotiated,
                'capabilities': {'tools': {'listChanged': False}},
                'serverInfo': {'name': _api.SERVER_NAME, 'version': _api.SERVER_VERSION},
            },
        }
    if method == 'notifications/initialized':
        return None  # 通知不回包
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': msg_id,
                'result': {'tools': _api.MCP_TOOLS}}
    if method == 'tools/call':
        params = msg.get('params') or {}
        name = params.get('name')
        arguments = params.get('arguments') or {}
        impl = _api._TOOL_IMPLS.get(name)
        if impl is None:
            return {
                'jsonrpc': '2.0', 'id': msg_id,
                'result': {'content': [{'type': 'text',
                                        'text': 'unknown tool: %s' % name}],
                           'isError': True},
            }
        try:
            out = impl(arguments)
            text = json.dumps(out, ensure_ascii=False, indent=1, default=str)
            return {
                'jsonrpc': '2.0', 'id': msg_id,
                'result': {'content': [{'type': 'text', 'text': text}],
                           'isError': False},
            }
        except Exception as e:
            return {
                'jsonrpc': '2.0', 'id': msg_id,
                'result': {'content': [{'type': 'text',
                                        'text': '%s: %s' % (type(e).__name__, e)}],
                           'isError': True},
            }
    # 未知方法（含 notifications/*）—— 有 id 才回错误
    if msg_id is not None:
        return {'jsonrpc': '2.0', 'id': msg_id,
                'error': {'code': -32601, 'message': 'Method not found: %s' % method}}
    return None


# ============================================================
# HTTP 端点（SSE + message，MCP 2024-11-05 HTTP+SSE transport）
# ============================================================

@mcp_bp.route('/sse')
def mcp_sse():
    session_id = str(uuid.uuid4())[:16]
    q = queue.Queue(maxsize=_api.MAX_SSE_QUEUE)
    with _api._MCP_LOCK:
        _api._MCP_SESSIONS[session_id] = q

    def generate():
        try:
            # 首个事件：告知 message endpoint
            yield _sse_event('endpoint', '/mcp/message?session_id=%s' % session_id)
            while True:
                try:
                    item = q.get(timeout=25)
                except queue.Empty:
                    yield ': keepalive\n\n'
                    continue
                if item is None:
                    break
                yield item
        finally:
            with _api._MCP_LOCK:
                _api._MCP_SESSIONS.pop(session_id, None)

    resp = Response(generate(), mimetype='text/event-stream')
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['X-Accel-Buffering'] = 'no'
    return resp


@mcp_bp.route('/message', methods=['POST'])
def mcp_message():
    session_id = request.args.get('session_id', '')
    with _api._MCP_LOCK:
        q = _api._MCP_SESSIONS.get(session_id)
    if q is None:
        return jsonify({'jsonrpc': '2.0', 'id': None,
                        'error': {'code': -32000,
                                  'message': 'unknown session (先 GET /mcp/sse)'}}), 404
    try:
        msg = request.get_json(force=True)
    except Exception:
        return jsonify({'jsonrpc': '2.0', 'id': None,
                        'error': {'code': -32700, 'message': 'parse error'}}), 400
    response = _handle_jsonrpc(msg)
    if response is not None:
        q.put('event: message\ndata: %s\n\n'
              % json.dumps(response, ensure_ascii=False))
    # POST 本身按 MCP 2024-11-05 spec 返回 202
    return '', 202


# ============================================================
# Streamable HTTP transport（MCP 2025-03-26+）
# DSH 的 dsh-mcp-client 只支持 stdio / streamable-http 两种 transport，
# 供 AI 平台（DeepSeek Harness 等）接入。
# 单端点 POST：JSON-RPC 请求体（单条或批量），响应 application/json；
# 通知（无 id）返回 202；GET（服务端主动流）/DELETE（会话终止）为可选能力 → 405。
# ============================================================

@mcp_bp.route('/rpc', methods=['POST'])
def mcp_rpc():
    """Streamable HTTP transport 端点"""
    try:
        msg = request.get_json(force=True)
    except Exception:
        return jsonify({'jsonrpc': '2.0', 'id': None,
                        'error': {'code': -32700, 'message': 'parse error'}}), 400
    # 批量请求：逐条处理（全部为通知时返回空数组 200）
    if isinstance(msg, list):
        responses = [r for r in (_handle_jsonrpc(m) for m in msg) if r is not None]
        return jsonify(responses), 200
    response = _handle_jsonrpc(msg)
    if response is None:
        # 通知已被接受 → 202 无响应体
        return '', 202
    return jsonify(response), 200


@mcp_bp.route('/rpc', methods=['GET', 'DELETE'])
def mcp_rpc_unsupported():
    """GET（服务端主动流）/ DELETE（会话终止）未启用 → 405（规范允许）"""
    return '', 405
