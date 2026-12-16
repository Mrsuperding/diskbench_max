# -*- coding: utf-8 -*-
"""模板 API 路由"""
from flask import Blueprint, jsonify, request
from models import TemplateModel

templates_bp = Blueprint('templates', __name__)


@templates_bp.route('/api/templates', methods=['GET'], endpoint='api_list_templates')
def api_list_templates():
    """获取所有模板列表"""
    templates = TemplateModel.get_all()
    return jsonify({'success': True, 'templates': templates})


@templates_bp.route('/api/templates', methods=['POST'], endpoint='api_create_template')
def api_create_template():
    """创建模板"""
    try:
        data = request.get_json()
        name = data.get('name', '').strip()
        description = data.get('description', '').strip()
        config_json = data.get('config', data.get('content', '[]'))

        if not name:
            return jsonify({'success': False, 'message': '模板名称不能为空'})
        if not config_json:
            return jsonify({'success': False, 'message': '子任务配置不能为空'})

        template_id = TemplateModel.create(name, description, config_json)
        return jsonify({'success': True, 'id': template_id})
    except Exception as e:
        if 'UNIQUE' in str(e):
            return jsonify({'success': False, 'message': f'模板名称 "{name}" 已存在'})
        return jsonify({'success': False, 'message': str(e)})


@templates_bp.route('/api/templates/<int:template_id>', methods=['GET'], endpoint='api_get_template')
def api_get_template(template_id):
    """获取单个模板详情"""
    tpl = TemplateModel.get_by_id(template_id)
    if not tpl:
        return jsonify({'success': False, 'message': '模板不存在'})
    return jsonify({'success': True, 'template': tpl})


@templates_bp.route('/api/templates/<int:template_id>', methods=['PUT'], endpoint='api_update_template')
def api_update_template(template_id):
    """更新模板"""
    try:
        data = request.get_json()
        name = data.get('name', '').strip()
        description = data.get('description', '').strip()
        config_json = data.get('config', data.get('content', '[]'))
        TemplateModel.update(template_id, name, description, config_json)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@templates_bp.route('/api/templates/<int:template_id>', methods=['DELETE'], endpoint='api_delete_template')
def api_delete_template(template_id):
    """删除模板"""
    try:
        TemplateModel.delete(template_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})
