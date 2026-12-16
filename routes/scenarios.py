# -*- coding: utf-8 -*-
"""场景管理路由"""
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from models import ScenarioModel, TaskModel

scenarios_bp = Blueprint('scenarios', __name__)


@scenarios_bp.route('/scenarios', endpoint='scenarios_page')
def scenarios_page():
    """场景管理页面"""
    scenarios = ScenarioModel.get_all()
    return render_template('scenarios.html', scenarios=scenarios)


@scenarios_bp.route('/api/scenarios', endpoint='api_scenarios_list')
def api_scenarios_list():
    """场景列表 JSON API（支持关键字搜索，SQL LIKE 匹配名称）"""
    keyword = request.args.get('keyword', '').strip()
    scenarios = ScenarioModel.get_all(keyword=keyword if keyword else None)
    return jsonify({'success': True, 'scenarios': scenarios, 'total': len(scenarios)})


@scenarios_bp.route('/scenarios/add', methods=['POST'], endpoint='scenarios_add')
def scenarios_add():
    """添加场景"""
    try:
        name = request.form.get('name')
        description = request.form.get('description', '')
        bs = request.form.get('bs')
        rw_list = request.form.getlist('rw')
        rw = ','.join(rw_list) if rw_list else 'randread'
        iodepth = request.form.get('iodepth', '1')
        numjobs = request.form.get('numjobs', 1)
        runtime_val = int(request.form.get('runtime', 60) or 60)
        runtime_unit = request.form.get('runtime_unit', 's')
        # T6: runtime 单位转换
        if runtime_unit == 'm':
            runtime_val = runtime_val * 60
        elif runtime_unit == 'h':
            runtime_val = runtime_val * 3600
        extra_opts = request.form.get('extra_opts', '')
        test_model = request.form.get('test_model')
        rwmixread = int(request.form.get('rwmixread', 70) or 70)

        # T1: 预写满盘 + 预热
        precondition = int(request.form.get('precondition', 0) or 0)
        precondition_passes = int(request.form.get('precondition_passes', 1) or 1)
        warmup_rounds = int(request.form.get('warmup_rounds', 0) or 0)
        think_time = int(request.form.get('think_time', 0) or 0)

        ScenarioModel.create(
            name, description, bs, rw, iodepth, int(numjobs),
            runtime_val, extra_opts, test_model, rwmixread,
            precondition, '1M', precondition_passes, warmup_rounds, think_time
        )
        flash('场景添加成功', 'success')
    except Exception as e:
        flash(f'场景添加失败: {str(e)}', 'danger')

    return redirect(url_for('scenarios.scenarios_page'))


@scenarios_bp.route('/scenarios/edit', methods=['POST'], endpoint='scenarios_edit')
def scenarios_edit():
    """编辑场景"""
    try:
        scenario_id = request.form.get('scenario_id')
        name = request.form.get('name')
        description = request.form.get('description', '')
        bs = request.form.get('bs')
        rw_list = request.form.getlist('rw')
        rw = ','.join(rw_list) if rw_list else 'randread'
        iodepth = request.form.get('iodepth', '1')
        numjobs = request.form.get('numjobs', 1)
        runtime_val = int(request.form.get('runtime', 60) or 60)
        runtime_unit = request.form.get('runtime_unit', 's')
        # T6: runtime 单位转换
        if runtime_unit == 'm':
            runtime_val = runtime_val * 60
        elif runtime_unit == 'h':
            runtime_val = runtime_val * 3600
        extra_opts = request.form.get('extra_opts', '')
        test_model = request.form.get('test_model')
        rwmixread = int(request.form.get('rwmixread', 70) or 70)

        # T1: 预写满盘 + 预热
        precondition = int(request.form.get('precondition', 0) or 0)
        precondition_passes = int(request.form.get('precondition_passes', 1) or 1)
        warmup_rounds = int(request.form.get('warmup_rounds', 0) or 0)
        think_time = int(request.form.get('think_time', 0) or 0)

        size = request.form.get('size', '')
        offset = request.form.get('offset', '')
        direct = int(request.form.get('direct', 1))
        time_based = int(request.form.get('time_based', 1))
        ramp_time = int(request.form.get('ramp_time', 0) or 0)

        ScenarioModel.update(
            int(scenario_id), name, description, bs, rw, iodepth,
            int(numjobs), runtime_val, extra_opts, test_model, rwmixread,
            precondition, '1M', precondition_passes, warmup_rounds, think_time,
            size=size, offset=offset, direct=direct, time_based=time_based,
            ramp_time=ramp_time
        )
        flash('场景更新成功', 'success')
    except Exception as e:
        flash(f'场景更新失败: {str(e)}', 'danger')

    return redirect(url_for('scenarios.scenarios_page'))


@scenarios_bp.route('/api/scenarios/<int:scenario_id>', methods=['DELETE'], endpoint='api_delete_scenario')
def api_delete_scenario(scenario_id):
    """删除场景 API"""
    try:
        if not ScenarioModel.get_by_id(scenario_id):
            return jsonify({'success': False, 'message': 'scenario not found'})
        ScenarioModel.delete(scenario_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@scenarios_bp.route('/api/scenarios/batch_delete', methods=['POST'], endpoint='api_batch_delete_scenarios')
def api_batch_delete_scenarios():
    """批量删除场景 API"""
    try:
        data = request.get_json()
        scenario_ids = data.get('ids', [])
        if not scenario_ids:
            return jsonify({'success': False, 'message': '未选择场景'})

        in_use = TaskModel.get_scenario_ids_in(scenario_ids)

        if in_use:
            return jsonify({'success': False, 'message': f'场景 {in_use} 已被任务引用，无法删除'})

        for sid in scenario_ids:
            ScenarioModel.delete(sid)

        return jsonify({'success': True, 'deleted': len(scenario_ids)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@scenarios_bp.route('/api/scenarios/add', methods=['POST'], endpoint='api_add_scenario')
def api_add_scenario():
    """JSON API：添加场景"""
    try:
        data = request.get_json()
        if not data or not data.get('name') or not data.get('bs'):
            return jsonify({'success': False, 'message': '场景名称和块大小为必填'}), 400

        rw_list = data.get('rw', ['randread'])
        if isinstance(rw_list, str): rw_list = [rw_list]
        rw = ','.join(rw_list)
        runtime_val = int(data.get('runtime', 60))
        if data.get('runtime_unit') == 'm': runtime_val *= 60
        elif data.get('runtime_unit') == 'h': runtime_val *= 3600

        scenario_id = ScenarioModel.create(
            data['name'], data.get('description', ''), data['bs'], rw,
            data.get('iodepth', '1'), int(data.get('numjobs', 1)),
            runtime_val, data.get('extra_opts', ''), data.get('test_model', ''),
            int(data.get('rwmixread', 70)),
            int(data.get('precondition', 0)), '1M',
            int(data.get('precondition_passes', 1)), int(data.get('warmup_rounds', 0)),
            int(data.get('think_time', 0)),
            size=data.get('size', ''), offset=data.get('offset', ''),
            direct=int(data.get('direct', 1)), time_based=int(data.get('time_based', 1)),
            ramp_time=int(data.get('ramp_time', 0)),
            data_consistency_check=int(data.get('data_consistency_check', 0))
        )
        return jsonify({'success': True, 'id': scenario_id})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@scenarios_bp.route('/api/scenarios/edit', methods=['POST'], endpoint='api_edit_scenario')
def api_edit_scenario():
    """JSON API：编辑场景"""
    try:
        data = request.get_json()
        if not data or not data.get('scenario_id'):
            return jsonify({'success': False, 'message': '缺少 scenario_id'}), 400

        rw_list = data.get('rw', ['randread'])
        if isinstance(rw_list, str): rw_list = [rw_list]
        rw = ','.join(rw_list)
        runtime_val = int(data.get('runtime', 60))
        if data.get('runtime_unit') == 'm': runtime_val *= 60
        elif data.get('runtime_unit') == 'h': runtime_val *= 3600

        sid = int(data['scenario_id'])
        if not ScenarioModel.get_by_id(sid):
            return jsonify({'success': False, 'message': 'scenario not found'}), 404
        ScenarioModel.update(
            sid, data.get('name', ''), data.get('description', ''),
            data.get('bs', '4k'), rw, data.get('iodepth', '1'),
            int(data.get('numjobs', 1)), runtime_val, data.get('extra_opts', ''),
            data.get('test_model', ''), int(data.get('rwmixread', 70)),
            int(data.get('precondition', 0)), '1M',
            int(data.get('precondition_passes', 1)), int(data.get('warmup_rounds', 0)),
            int(data.get('think_time', 0)),
            size=data.get('size', ''), offset=data.get('offset', ''),
            direct=int(data.get('direct', 1)), time_based=int(data.get('time_based', 1)),
            ramp_time=int(data.get('ramp_time', 0)),
            data_consistency_check=int(data.get('data_consistency_check', 0))
        )
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
