# -*- coding: utf-8 -*-
"""参数下发人工审核门禁（review workflow）MCP 工具（第一阶段拆分，零行为变更）。

状态（_REVIEW_SESSIONS/_REVIEW_LOCK/_REVIEW_TTL）与解析 helper
（_parse_dt_result/_parse_dt_error_summary）留在 routes/mcp_api.py
（测试 patch 接缝），本模块经 _api 调用时解析。
"""
import time

import routes.mcp_api as _api
from routes.mcp_api import mcp_tool


@mcp_tool(
    'get_failed_params',
    description=(
        '解析 dt 参数修改类脚本执行日志，提取修改成功/失败的参数清单。'
        '用于环境基线下发后的结果判定：失败的参数（含错误码/系统繁忙重试失败）'
        '返回给发布者决策——是否跳过失败项继续下一步（dt 参数下发是逐参数提交，'
        '部分失败不影响其他参数已生效的修改）。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'execution_id': {'type': 'integer', 'description': '脚本执行 ID'},
            'node_id': {'type': 'integer', 'description': '执行节点 ID（默认取第一个有日志的节点）'},
        },
        'required': ['execution_id'],
    },
)
def tool_get_failed_params(args):
    execution_id = args['execution_id']
    ex = _api.ScriptExecutionModel.get_by_id(execution_id)
    if not ex:
        raise ValueError('执行 %s 不存在' % execution_id)
    node_id = args.get('node_id')
    ok, failed = _api._parse_dt_result(execution_id, node_id)
    if ok is None and failed is None:
        return {'execution_id': execution_id,
                'message': '日志中无 [修改] 记录（不是 dt 参数修改类执行）'}
    errors = _api._parse_dt_error_summary(execution_id, node_id)
    return {
        'execution_id': execution_id,
        'status': ex['status'],
        'ok_count': len(ok or []),
        'failed_count': len(failed or []),
        'ok_params': [{'name': n, 'value': v} for n, v in (ok or [])],
        'failed_params': [{'name': n, 'value': v} for n, v in (failed or [])],
        'error_summary': errors,
        'note': 'dt 下发是逐参数提交，失败项不影响已成功项。'
                '发布者可决定：跳过失败项继续（approve_failed）/重试失败项/中止。',
    }


@mcp_tool(
    'run_script_with_review',
    description=(
        '下发 dt 参数修改并带人工审核门禁：执行指定脚本后自动提取失败参数，'
        '若存在失败项则暂停等待发布者决策（approve_failed=跳过失败项继续 / '
        'retry_failed=重试失败项 / abort=中止）。发布者通过 run_script_with_review '
        '的 review_token + choose_review_decision 完成决策。适合环境基线批量参数下发'
        '场景：个别参数因"Invalid parameter"（非池参数）或"系统繁忙"失败时，'
        '由发布者判断是否继续后续测试，而不是整批失败。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'script_id': {'type': 'integer'},
            'input_values': {'type': 'object'},
            'node_ids': {'type': 'array', 'items': {'type': 'integer'}},
            'timeout': {'type': 'integer', 'default': 300},
            'wait_seconds': {'type': 'integer', 'default': 0,
                             'description': '提交后先轮询的秒数（0=立即返回审核状态）'},
        },
        'required': ['script_id'],
    },
)
def tool_run_script_with_review(args):
    import uuid as _uuid
    from services.custom_script.execution_engine import ExecutionEngine
    script_id = args['script_id']
    script = _api.CustomScriptModel.get_by_id(script_id)
    if not script:
        raise ValueError('脚本 %s 不存在（先 list_scripts）' % script_id)
    latest = _api.ScriptVersionModel.get_latest(script_id)
    if not latest:
        raise ValueError('脚本 %s 没有版本' % script_id)
    node_ids = args.get('node_ids') or []
    input_values = args.get('input_values', {})
    timeout = args.get('timeout', 300)

    # 已有同脚本同参数的待审核会话 → 直接返回（幂等）
    with _api._REVIEW_LOCK:
        for tok, sess in list(_api._REVIEW_SESSIONS.items()):
            if (sess['script_id'] == script_id and sess['input_values'] == input_values
                    and time.time() - sess['created_at'] < _api._REVIEW_TTL):
                return {'review_token': tok, 'status': 'waiting_review',
                        'execution_id': sess['execution_id'],
                        'failed_params': sess['failed_params'],
                        'ok_count': sess['ok_count'],
                        'hint': '该脚本已有待审核会话，直接 choose_review_decision 决策'}

    execution_id, err = ExecutionEngine.submit_execution(
        'MCP-REVIEW-%s' % script['name'], script_id, latest['version'],
        node_ids, input_values, timeout, 'parallel', auto_start=True)
    if execution_id is None:
        raise ValueError('执行提交失败: %s' % err)

    # 可选：先等一段时间拿结果
    wait = int(args.get('wait_seconds', 0) or 0)
    if wait > 0:
        deadline = time.time() + wait
        while time.time() < deadline:
            ex = _api.ScriptExecutionModel.get_by_id(execution_id)
            if ex and ex['status'] in ('completed', 'failed', 'timeout', 'cancelled'):
                break
            time.sleep(5)

    ex = _api.ScriptExecutionModel.get_by_id(execution_id)
    status = (ex or {}).get('status')
    if status not in ('completed', 'failed', 'timeout'):
        return {'execution_id': execution_id, 'status': status,
                'hint': '执行未结束，用 query_execution 轮询后再 get_failed_params'}

    ok, failed = _api._parse_dt_result(execution_id)
    if ok is None and failed is None:
        # 非 dt 修改类脚本：无需审核门禁，直接返回结果
        return {'execution_id': execution_id, 'status': status,
                'review_required': False,
                'hint': '该脚本无参数修改记录，无需人工审核，直接进入下一步'}
    ok = ok or []
    failed = failed or []
    if not failed:
        return {'execution_id': execution_id, 'status': status,
                'review_required': False, 'ok_count': len(ok),
                'hint': '全部 %d 个参数修改成功，无需审核，继续下一步' % len(ok)}

    # 有失败项 → 建审核会话
    token = _uuid.uuid4().hex[:16]
    with _api._REVIEW_LOCK:
        # 清理过期
        for tok in list(_api._REVIEW_SESSIONS):
            if time.time() - _api._REVIEW_SESSIONS[tok]['created_at'] > _api._REVIEW_TTL:
                _api._REVIEW_SESSIONS.pop(tok, None)
        _api._REVIEW_SESSIONS[token] = {
            'execution_id': execution_id,
            'script_id': script_id,
            'node_ids': node_ids,
            'input_values': input_values,
            'failed_params': failed,
            'ok_count': len(ok),
            'created_at': time.time(),
            'decided': False,
        }
    errors = _api._parse_dt_error_summary(execution_id)
    return {
        'execution_id': execution_id,
        'status': status,
        'review_required': True,
        'review_token': token,
        'ok_count': len(ok),
        'failed_count': len(failed),
        'failed_params': [{'name': n, 'value': v} for n, v in failed],
        'error_summary': errors,
        'hint': ('检测到 %d 个参数修改失败。发布者请决策（choose_review_decision）：'
                 'approve_failed=跳过失败项继续下一步 / retry_failed=重试失败项 / '
                 'abort=中止。失败详情已列出，dt 为逐参数提交，成功项已生效。'
                 % len(failed)),
    }


@mcp_tool(
    'choose_review_decision',
    description=(
        '发布者对 run_script_with_review 暂停的执行做决策：'
        'approve_failed=确认跳过失败参数继续下一步（返回剩余操作上下文）；'
        'retry_failed=把失败参数重新提交一轮；abort=放弃修改。'
        '决策后 review_token 失效。'
    ),
    inputSchema={
        'type': 'object',
        'properties': {
            'review_token': {'type': 'string'},
            'decision': {'type': 'string', 'enum': ['approve_failed', 'retry_failed', 'abort']},
        },
        'required': ['review_token', 'decision'],
    },
)
def tool_choose_review_decision(args):
    token = args.get('review_token', '')
    decision = args.get('decision', '')
    with _api._REVIEW_LOCK:
        sess = _api._REVIEW_SESSIONS.get(token)
    if not sess:
        raise ValueError('review_token 无效或已过期/已决策')
    if decision not in ('approve_failed', 'retry_failed', 'abort'):
        raise ValueError('decision 必须是 approve_failed / retry_failed / abort')

    with _api._REVIEW_LOCK:
        _api._REVIEW_SESSIONS.pop(token, None)

    if decision == 'abort':
        return {'decision': 'abort', 'execution_id': sess['execution_id'],
                'message': '发布者选择中止：失败参数未修复，建议人工排查后重新下发'}

    if decision == 'approve_failed':
        return {
            'decision': 'approve_failed',
            'execution_id': sess['execution_id'],
            'skipped_params': [{'name': n, 'value': v} for n, v in sess['failed_params']],
            'applied_ok_count': sess['ok_count'],
            'message': '发布者确认跳过 %d 个失败参数，继续下一步' % len(sess['failed_params']),
            'hint': '调用方可据此继续后续测试流程（如创建性能测试任务）',
        }

    # retry_failed：把失败参数重新拼 params 提交一轮
    retry_params = ','.join('%s:%s' % (n, v) for n, v in sess['failed_params'])
    retry_values = dict(sess['input_values'])
    retry_values['params'] = retry_params
    from services.custom_script.execution_engine import ExecutionEngine
    execution_id, err = ExecutionEngine.submit_execution(
        'MCP-REVIEW-RETRY', sess['script_id'],
        _api.ScriptVersionModel.get_latest(sess['script_id'])['version'],
        sess['node_ids'], retry_values, 900, 'parallel', auto_start=True)
    if execution_id is None:
        return {'decision': 'retry_failed', 'success': False,
                'message': '重试提交失败: %s' % err}
    return {'decision': 'retry_failed', 'success': True,
            'retry_execution_id': execution_id,
            'retry_params': retry_params,
            'message': '失败参数已重新提交（execution %s），用 get_failed_params 查看重试结果' % execution_id}
