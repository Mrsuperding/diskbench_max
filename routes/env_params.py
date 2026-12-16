# -*- coding: utf-8 -*-
"""
环境参数匹配路由层

12 个 API 端点，通过 env_params_bp Blueprint 注册在 /api/env-params 前缀下。
统一响应格式：成功 {"success": True, ...}，错误 {"success": False, "error": "..."}
"""
import json
import logging

from flask import Blueprint, jsonify, request, render_template

from models.env_param import EnvParamModel
from services.env_param_service import EnvParamService

_logger = logging.getLogger(__name__)

env_params_bp = Blueprint('env_params', __name__)


@env_params_bp.route('/env-params')
def env_params_page():
    """环境参数表管理页面"""
    return render_template('env_params.html')


@env_params_bp.route('/api/env-params/import', methods=['POST'])
def api_import_excel():
    """Excel 文件导入"""
    file = request.files.get('file')
    operator = request.form.get('operator', 'unknown')
    if not file:
        return jsonify({'success': False, 'error': '请选择要上传的文件'}), 400
    try:
        result = EnvParamService.import_excel(file, operator)
        return jsonify({'success': True, 'result': result})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        _logger.exception('import_excel failed')
        return jsonify({'success': False, 'error': '导入失败', 'detail': str(e)}), 500


@env_params_bp.route('/api/env-params/types', methods=['GET'])
def api_get_types():
    """环境类型列表查询"""
    keyword = request.args.get('keyword')
    types = EnvParamModel.get_all_types(keyword)
    return jsonify({'success': True, 'types': types})


@env_params_bp.route('/api/env-params/types', methods=['POST'])
def api_create_type():
    """新增环境类型"""
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'error': '环境类型名称不能为空'}), 400
    if EnvParamModel.get_type_by_name(name):
        return jsonify({'success': False, 'error': '环境类型名称已存在'}), 400
    match_rule_description = data.get('match_rule_description', '')
    rule_json, rule_desc = EnvParamService._infer_matching_rules(name)
    if match_rule_description:
        rule_desc = match_rule_description
    type_id = EnvParamModel.create_type(name, rule_json, 'auto', rule_desc)
    return jsonify({'success': True, 'type': {'id': type_id, 'name': name}})


@env_params_bp.route('/api/env-params/types/<int:type_id>/items', methods=['GET'])
def api_get_items(type_id):
    """参数项查询"""
    category = request.args.get('category')
    env_type = EnvParamModel.get_type_by_id(type_id)
    if not env_type:
        return jsonify({'success': False, 'error': '环境类型不存在'}), 404
    items = EnvParamModel.get_items_by_type(type_id, category)
    categories = {}
    for it in items:
        cat = it.get('category', '')
        if cat not in categories:
            categories[cat] = {'category': cat, 'items': []}
        categories[cat]['items'].append(it)
    return jsonify({
        'success': True,
        'env_type': {'id': env_type['id'], 'name': env_type['name']},
        'categories': list(categories.values()),
    })


@env_params_bp.route('/api/env-params/compare', methods=['POST'])
def api_compare():
    """跨环境对比"""
    data = request.get_json(silent=True) or {}
    type_ids = data.get('type_ids', [])
    if not type_ids or len(type_ids) < 2:
        return jsonify({'success': False, 'error': '请至少选择 2 个环境类型进行对比'}), 400
    comparison = EnvParamService.compare_env_types(type_ids)
    return jsonify({'success': True, 'comparison': comparison})


@env_params_bp.route('/api/env-params/items/<int:item_id>', methods=['PUT'])
def api_update_item(item_id):
    """参数值修正"""
    data = request.get_json(silent=True) or {}
    param_value = data.get('param_value')
    if param_value is None or str(param_value).strip() == '':
        return jsonify({'success': False, 'error': '参数值不能为空'}), 400
    operator = (data.get('operator') or '').strip()
    if not operator:
        return jsonify({'success': False, 'error': '缺少操作人信息'}), 400
    item = EnvParamModel.get_item_by_id(item_id)
    if not item:
        return jsonify({'success': False, 'error': '参数项不存在'}), 404
    condition_expr = data.get('condition_expr')
    default_value = data.get('default_value')
    result = EnvParamModel.update_item(item_id, str(param_value).strip(),
                                      condition_expr, default_value)
    EnvParamModel.add_change_record(
        item['env_type_id'], None, item['param_name'],
        'manual_edit', result['old_value'], result['new_value'], operator)
    return jsonify({
        'success': True,
        'item': {'id': item_id, 'param_value': param_value},
        'change_record': result,
    })


@env_params_bp.route('/api/env-params/search', methods=['GET'])
def api_search():
    """参数搜索"""
    keyword = (request.args.get('keyword') or '').strip()
    if not keyword:
        return jsonify({'success': False, 'error': '请输入搜索关键字'}), 400
    results = EnvParamModel.search_items(keyword)
    return jsonify({'success': True, 'results': results})


@env_params_bp.route('/api/env-params/match', methods=['POST'])
def api_match():
    """节点环境匹配"""
    data = request.get_json(silent=True) or {}
    node_ip = (data.get('node_ip') or '').strip()
    if not node_ip:
        return jsonify({'success': False, 'error': '请输入节点 IP'}), 400
    try:
        result = EnvParamService.match_environment(node_ip)
        return jsonify({'success': True, **result})
    except Exception as e:
        _logger.exception('match_environment failed')
        return jsonify({'success': False, 'error': '匹配查询失败', 'detail': str(e)}), 500


@env_params_bp.route('/api/env-params/task/<int:task_id>', methods=['GET'])
def api_get_task_association(task_id):
    """任务关联查询"""
    association = EnvParamModel.get_task_association(task_id)
    if not association:
        return jsonify({'success': True, 'association': None, 'message': '未关联环境参数表'})
    return jsonify({'success': True, 'association': association})


@env_params_bp.route('/api/env-params/task/<int:task_id>/associate', methods=['POST'])
def api_associate_task(task_id):
    """任务关联持久化"""
    data = request.get_json(silent=True) or {}
    env_type_id = data.get('env_type_id')
    match_accuracy = data.get('match_accuracy')
    if not env_type_id:
        return jsonify({'success': True, 'association': None, 'message': '任务未关联环境类型'})
    try:
        association = EnvParamModel.associate_with_task(task_id, env_type_id, match_accuracy)
        return jsonify({'success': True, 'association': association})
    except Exception as e:
        _logger.exception('associate_with_task failed')
        return jsonify({'success': False, 'error': '关联失败', 'detail': str(e)}), 500


@env_params_bp.route('/api/env-params/types/<int:type_id>/rules', methods=['PUT'])
def api_update_rules(type_id):
    """匹配规则更新"""
    data = request.get_json(silent=True) or {}
    match_rule_json = data.get('match_rule_json')
    rule_description = data.get('rule_description', '')
    operator = (data.get('operator') or '').strip()
    env_type = EnvParamModel.get_type_by_id(type_id)
    if not env_type:
        return jsonify({'success': False, 'error': '环境类型不存在'}), 404
    rule_json_str = json.dumps(match_rule_json, ensure_ascii=False) if match_rule_json else None
    EnvParamModel.update_type_rules(type_id, rule_json_str, rule_description)
    EnvParamModel.add_change_record(
        type_id, env_type['name'], None, 'rule_update',
        env_type.get('rule_description'), rule_description, operator)
    return jsonify({
        'success': True,
        'type': {'id': type_id, 'rule_source': 'manual', 'rule_description': rule_description},
    })


@env_params_bp.route('/api/env-params/changes', methods=['GET'])
def api_get_changes():
    """变更历史查询"""
    env_type_id = request.args.get('env_type_id', type=int)
    page = request.args.get('page', 1, type=int)
    page_size = request.args.get('page_size', 50, type=int)
    result = EnvParamModel.get_change_history(env_type_id, page, page_size)
    return jsonify({'success': True, **result})
