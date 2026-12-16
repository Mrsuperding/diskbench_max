# -*- coding: utf-8 -*-
"""
Diskbench 风格的测试主机配置 + 测试用例 API

参照 Diskbench 的 TestHostConfig + TestCase 两层正交配置模型：
- TestHostConfig: 定义"哪些主机参与测试"（配主机+设备）
- TestCase: 定义"测什么"（配IO参数+基线阈值）
- 任务创建时先选主机配置，再选用例，运行时自动正交组合
"""
from flask import Blueprint, request, jsonify
from models import TestHostConfigModel, TestCaseModel

diskbench_bp = Blueprint('diskbench', __name__)


# ========== 测试主机配置 API ==========

@diskbench_bp.route('/api/test_host_configs', endpoint='api_list_host_configs')
def api_list_host_configs():
    configs = TestHostConfigModel.get_all()
    return jsonify({'success': True, 'configs': configs})


@diskbench_bp.route('/api/test_host_configs', methods=['POST'], endpoint='api_create_host_config')
def api_create_host_config():
    try:
        data = request.get_json(silent=True) or {}
        if not data or not data.get('name') or not data.get('node_id'):
            return jsonify({'success': False, 'message': '名称和节点为必填'}), 400
        config_id = TestHostConfigModel.create(
            data['name'], data.get('description', ''),
            int(data['node_id']), data.get('devices', ''),
            int(data.get('is_pressure', 0))
        )
        return jsonify({'success': True, 'id': config_id})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@diskbench_bp.route('/api/test_host_configs/<int:config_id>', methods=['PUT'], endpoint='api_update_host_config')
def api_update_host_config(config_id):
    try:
        data = request.get_json(silent=True) or {}
        if not data:
            return jsonify({'success': False, 'message': '请求体为空'}), 400
        TestHostConfigModel.update(config_id, **data)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@diskbench_bp.route('/api/test_host_configs/<int:config_id>', methods=['DELETE'], endpoint='api_delete_host_config')
def api_delete_host_config(config_id):
    try:
        TestHostConfigModel.delete(config_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


# ========== 测试用例 API ==========

@diskbench_bp.route('/api/test_cases', endpoint='api_list_test_cases')
def api_list_test_cases():
    cases = TestCaseModel.get_all()
    return jsonify({'success': True, 'cases': cases})


@diskbench_bp.route('/api/test_cases', methods=['POST'], endpoint='api_create_test_case')
def api_create_test_case():
    try:
        data = request.get_json(silent=True) or {}
        if not data or not data.get('name') or not data.get('bs') or not data.get('rw'):
            return jsonify({'success': False, 'message': '名称、块大小和读写模式为必填'}), 400
        case_id = TestCaseModel.create(
            data['name'], data.get('description', ''),
            data['bs'], data['rw'], int(data.get('iodepth', 1)),
            int(data.get('numjobs', 1)), int(data.get('runtime', 60)),
            int(data.get('rwmixread', 70)), data.get('extra_opts', ''),
            int(data.get('exec_order', 0)),
            data.get('baseline_iops'), data.get('baseline_bw'), data.get('baseline_lat')
        )
        return jsonify({'success': True, 'id': case_id})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@diskbench_bp.route('/api/test_cases/<int:case_id>', methods=['PUT'], endpoint='api_update_test_case')
def api_update_test_case(case_id):
    try:
        data = request.get_json(silent=True) or {}
        if not data:
            return jsonify({'success': False, 'message': '请求体为空'}), 400
        TestCaseModel.update(case_id, **data)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@diskbench_bp.route('/api/test_cases/<int:case_id>', methods=['DELETE'], endpoint='api_delete_test_case')
def api_delete_test_case(case_id):
    try:
        TestCaseModel.delete(case_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@diskbench_bp.route('/api/test_cases/<int:case_id>/judge', methods=['POST'], endpoint='api_judge_test_case')
def api_judge_test_case(case_id):
    """用例级别 pass/fail 判定"""
    try:
        data = request.get_json()
        verdict, msg = TestCaseModel.judge_result(
            case_id,
            float(data.get('iops', 0)),
            float(data.get('bw', 0)),
            float(data.get('lat', 0))
        )
        return jsonify({'success': True, 'verdict': verdict, 'message': msg})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
