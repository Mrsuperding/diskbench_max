# -*- coding: utf-8 -*-
"""任务空间管理路由"""
from flask import Blueprint, jsonify, request
from models import WorkspaceModel

workspaces_bp = Blueprint('workspaces', __name__)


@workspaces_bp.route('/api/workspaces', endpoint='api_workspaces_list')
def api_workspaces_list():
    workspaces = WorkspaceModel.get_all_with_count()
    return jsonify({'success': True, 'workspaces': workspaces, 'total': len(workspaces)})


@workspaces_bp.route('/api/workspaces/<int:workspace_id>', methods=['GET'], endpoint='api_get_workspace')
def api_get_workspace(workspace_id):
    ws = WorkspaceModel.get_by_id(workspace_id)
    if not ws:
        return jsonify({'success': False, 'message': '空间不存在'}), 404
    return jsonify({'success': True, 'workspace': ws})


@workspaces_bp.route('/api/workspaces', methods=['POST'], endpoint='api_create_workspace')
def api_create_workspace():
    try:
        data = request.get_json()
        if not data or not data.get('name'):
            return jsonify({'success': False, 'message': '空间名称不能为空'}), 400

        workspace_id = WorkspaceModel.create(
            data['name'], data.get('description', ''), data.get('color', ''),
        )
        return jsonify({'success': True, 'id': workspace_id})
    except Exception as e:
        if 'UNIQUE' in str(e) or 'Duplicate' in str(e) or (hasattr(e, 'args') and len(e.args) > 0 and e.args[0] == 1062):
            data = request.get_json()
            return jsonify({'success': False, 'message': f'空间名称 "{data.get("name", "")}" 已存在'}), 409
        return jsonify({'success': False, 'message': str(e)}), 500


@workspaces_bp.route('/api/workspaces/<int:workspace_id>', methods=['PUT'], endpoint='api_update_workspace')
def api_update_workspace(workspace_id):
    try:
        data = request.get_json()
        WorkspaceModel.update(
            workspace_id,
            data.get('name', ''), data.get('description', ''), data.get('color', ''),
        )
        return jsonify({'success': True})
    except Exception as e:
        if 'UNIQUE' in str(e) or 'Duplicate' in str(e) or (hasattr(e, 'args') and len(e.args) > 0 and e.args[0] == 1062):
            return jsonify({'success': False, 'message': '空间名称已存在'}), 409
        return jsonify({'success': False, 'message': str(e)}), 500


@workspaces_bp.route('/api/workspaces/<int:workspace_id>', methods=['DELETE'], endpoint='api_delete_workspace')
def api_delete_workspace(workspace_id):
    try:
        WorkspaceModel.delete(workspace_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
