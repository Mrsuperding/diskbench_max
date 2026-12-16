# -*- coding: utf-8 -*-
"""基线管理路由"""
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from models import get_db_connection, TaskModel, BaselineModel, TaskNodeModel, EnvironmentModel
from services import CompareService

baselines_bp = Blueprint('baselines', __name__)

# ---------- IO 模型聚合辅助函数 ----------

# 与前端 RW_LABELS 保持一致
_RW_LABELS = {
    'read': '100R0W_0%Rand', 'write': '0R100W_0%Rand',
    'randread': '100R0W_100%Rand', 'randwrite': '0R100W_100%Rand',
    'randrw': '70R30W_100%Rand', 'rw': '70R30W_0%Rand',
}


def _io_model_name(bs, rw, iodepth, rwmixread=None):
    """生成 IO 模型名，与前端 ioModelName(st, includePrefix=false) 一致"""
    bs_str = str(bs).replace('k', '').replace('K', '') + 'k' if bs else '?'
    rw_lower = str(rw).lower()
    if rw_lower == 'randrw' and rwmixread is not None:
        mix = int(rwmixread)
        rw_str = f'{mix}R{100 - mix}W_100%Rand'
    else:
        rw_str = _RW_LABELS.get(rw_lower, str(rw))
    depth_str = f'{iodepth}D' if iodepth else ''
    return f'{bs_str}_{rw_str}_{depth_str}' if depth_str else f'{bs_str}_{rw_str}'


def _aggregate_subs(subs):
    """按 IO 模型聚合子任务，返回 [{model, count, iops, bw, lat_avg, lat_99}, ...]"""
    from collections import defaultdict
    groups = defaultdict(lambda: {
        'iops_list': [], 'bw_list': [], 'lat_iops_pairs': [], 'lat_99_list': []
    })

    for st in subs:
        if st.get('status') not in ('completed', 'partial_failed') or st.get('iops') is None:
            continue
        bs = st.get('fio_bs') or st.get('bs') or '?'
        rw = st.get('fio_rw') or st.get('rw') or '?'
        iodepth = st.get('fio_iodepth') or st.get('iodepth') or 1
        rwmixread = st.get('rwmixread')
        model = _io_model_name(bs, rw, iodepth, rwmixread)

        g = groups[model]
        # IOPS
        if st.get('iops') is not None:
            g['iops_list'].append(st['iops'])
        # BW: bw_read+bw_write 优先，fallback 到 bw
        bw_total = None
        if st.get('bw_read') is not None or st.get('bw_write') is not None:
            bw_total = (st.get('bw_read') or 0) + (st.get('bw_write') or 0)
        elif st.get('bw') is not None:
            bw_total = st['bw']
        if bw_total is not None:
            g['bw_list'].append(bw_total)
        # lat_avg: IOPS 加权平均
        if st.get('lat_avg') is not None and st.get('iops') is not None:
            g['lat_iops_pairs'].append((st['lat_avg'], st['iops']))
        # lat_99: max
        if st.get('lat_99') is not None:
            g['lat_99_list'].append(st['lat_99'])

    result = []
    for model, g in groups.items():
        # IOPS 加权 lat_avg
        lat_avg = 0.0
        if g['lat_iops_pairs']:
            total_iops = sum(i for _, i in g['lat_iops_pairs'])
            if total_iops > 0:
                lat_avg = sum(l * i for l, i in g['lat_iops_pairs']) / total_iops

        result.append({
            'model': model,
            'count': len(g['iops_list']),
            'iops': sum(g['iops_list']) if g['iops_list'] else 0,
            'bw': sum(g['bw_list']) if g['bw_list'] else 0,
            'lat_avg': round(lat_avg, 2),
            'lat_99': max(g['lat_99_list']) if g['lat_99_list'] else 0,
        })
    return result


@baselines_bp.route('/baselines', endpoint='baselines_page')
def baselines_page():
    """基线管理页面"""
    baselines = BaselineModel.get_all()
    return render_template('baselines.html', baselines=baselines)


@baselines_bp.route('/api/baselines', endpoint='api_baselines_list')
def api_baselines_list():
    """基线列表 JSON API"""
    baselines = BaselineModel.get_all()
    return jsonify({'success': True, 'baselines': baselines, 'total': len(baselines)})


@baselines_bp.route('/tasks/<int:task_id>/set_baseline', endpoint='set_baseline_page')
def set_baseline_page(task_id):
    """设置基线页面"""
    task = TaskModel.get_by_id(task_id)
    if not task:
        flash('任务不存在', 'danger')
        return redirect(url_for('tasks.task_list_page'))

    if task['status'] != 'completed':
        flash('只能将已完成的任务设为基线', 'warning')
        return redirect(url_for('tasks.task_detail_page', task_id=task_id))

    return render_template('set_baseline.html', task=task)


@baselines_bp.route('/tasks/<int:task_id>/set_baseline', methods=['POST'], endpoint='do_set_baseline')
def do_set_baseline(task_id):
    """执行设置基线"""
    try:
        description = request.form.get('description', '')
        category_id = request.form.get('category_id', type=int)
        version_id = request.form.get('version_id', type=int)
        env_id = request.form.get('env_id', type=int)

        if not category_id or not version_id or not env_id:
            flash('请选择分类、版本和环境', 'warning')
            return redirect(url_for('baselines.set_baseline_page', task_id=task_id))

        task = TaskModel.get_by_id(task_id)
        if not task:
            flash('任务不存在', 'danger')
            return redirect(url_for('tasks.task_list_page'))

        BaselineModel.create(task['scenario_id'], task_id, description, category_id, version_id, env_id)
        flash('基线设置成功', 'success')

    except Exception as e:
        flash(f'基线设置失败: {str(e)}', 'danger')

    return redirect(url_for('baselines.baselines_page'))


@baselines_bp.route('/tasks/<int:task_id>/compare', endpoint='compare_with_baseline')
def compare_with_baseline(task_id):
    """自动与当前场景的生效基线对比"""
    task = TaskModel.get_by_id(task_id)
    if not task:
        flash('任务不存在', 'danger')
        return redirect(url_for('tasks.task_list_page'))

    baseline = BaselineModel.get_by_scenario_id(task['scenario_id'])
    if not baseline:
        flash('该场景暂无基线，请先设置基线', 'warning')
        return redirect(url_for('tasks.task_detail_page', task_id=task_id))

    return redirect(url_for('baselines.compare_page', task_id=task_id, baseline_id=baseline['task_id']))


@baselines_bp.route('/tasks/<int:task_id>/compare/<int:baseline_id>', endpoint='compare_page')
def compare_page(task_id, baseline_id):
    """基线对比页面（支持多场景逐场景对比）"""
    task = TaskModel.get_by_id(task_id)
    baseline_task = TaskModel.get_by_id(baseline_id)

    if not task or not baseline_task:
        flash('任务或基线不存在', 'danger')
        return redirect(url_for('tasks.task_list_page'))

    current_subs = TaskNodeModel.get_by_task_id_lite(task_id)
    baseline_subs = TaskNodeModel.get_by_task_id_lite(baseline_id)

    if current_subs and baseline_subs:
        compare_results = []
        compare_service = CompareService()

        for curr in current_subs:
            key = curr['scenario_name']
            baseline_match = None
            for base in baseline_subs:
                if base['scenario_name'] == curr['scenario_name']:
                    baseline_match = base
                    break

            if baseline_match:
                metrics = compare_service.compare_values(baseline_match, curr)
                compare_results.append({
                    'scenario': curr['scenario_name'],
                    'device': curr['device'],
                    'metrics': metrics
                })

        overall = 'PASS'
        pass_count = 0
        warn_count = 0
        fail_count = 0
        for cr in compare_results:
            for m in cr['metrics'].values():
                if m['status'] == 'FAIL':
                    fail_count += 1
                    overall = 'FAIL'
                elif m['status'] == 'WARN':
                    warn_count += 1
                    if overall != 'FAIL':
                        overall = 'WARN'
                else:
                    pass_count += 1

        return render_template(
            'compare.html',
            task=task,
            baseline_task=baseline_task,
            compare_results=compare_results,
            overall=overall,
            pass_count=pass_count,
            warn_count=warn_count,
            fail_count=fail_count
        )

    compare_service = CompareService()
    try:
        compare_result = compare_service.compare(task_id, baseline_id)
    except Exception as e:
        flash(f'对比失败: {str(e)}', 'danger')
        return redirect(url_for('tasks.task_detail_page', task_id=task_id))

    return render_template(
        'compare.html',
        task=task,
        baseline_task=baseline_task,
        compare_result=compare_result
    )


@baselines_bp.route('/api/baselines/<int:baseline_id>', methods=['DELETE'], endpoint='api_delete_baseline')
def api_delete_baseline(baseline_id):
    """删除基线 API"""
    try:
        BaselineModel.delete(baseline_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@baselines_bp.route('/api/baselines/batch_delete', methods=['POST'], endpoint='api_batch_delete_baselines')
def api_batch_delete_baselines():
    """批量删除基线 API"""
    try:
        data = request.get_json()
        baseline_ids = data.get('ids', [])
        if not baseline_ids:
            return jsonify({'success': False, 'message': '未选择基线'})

        for bid in baseline_ids:
            BaselineModel.delete(bid)

        return jsonify({'success': True, 'deleted': len(baseline_ids)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@baselines_bp.route('/api/baselines/<int:baseline_id>/set_active', methods=['POST'], endpoint='api_set_baseline_active')
def api_set_baseline_active(baseline_id):
    """设置基线激活状态 API"""
    try:
        data = request.get_json()
        scenario_id = data.get('scenario_id')
        BaselineModel.set_active(baseline_id, scenario_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@baselines_bp.route('/api/tasks/<int:task_id>/compare/<int:baseline_id>', endpoint='api_compare_task')
def api_compare_task(task_id, baseline_id):
    """基线对比 JSON API"""
    try:
        task = TaskModel.get_by_id(task_id)
        baseline_task = TaskModel.get_by_id(baseline_id)

        if not task or not baseline_task:
            return jsonify({'success': False, 'message': '任务或基线不存在'}), 404

        current_subs = TaskNodeModel.get_by_task_id_lite(task_id)
        baseline_subs = TaskNodeModel.get_by_task_id_lite(baseline_id)

        compare_service = CompareService()

        if current_subs and baseline_subs:
            # 聚合对比：按 IO 模型聚合后匹配对比
            current_agg = _aggregate_subs(current_subs)
            baseline_agg = _aggregate_subs(baseline_subs)

            # 按 model name 建立索引
            baseline_map = {b['model']: b for b in baseline_agg}

            compare_results = []
            for curr in current_agg:
                base_match = baseline_map.get(curr['model'])
                if base_match:
                    metrics = compare_service.compare_values(base_match, curr)
                    compare_results.append({
                        'scenario': curr['model'],
                        'device': '',
                        'node_name': f'{curr["count"]}个子任务',
                        'metrics': metrics,
                    })

            overall = 'PASS'
            pass_count = 0
            warn_count = 0
            fail_count = 0
            for cr in compare_results:
                for m in cr['metrics'].values():
                    if m['status'] == 'FAIL':
                        fail_count += 1
                        overall = 'FAIL'
                    elif m['status'] == 'WARN':
                        warn_count += 1
                        if overall != 'FAIL':
                            overall = 'WARN'
                    else:
                        pass_count += 1

            return jsonify({
                'success': True,
                'task': {'id': task['id'], 'name': task['name'], 'status': task['status']},
                'baseline_task': {'id': baseline_task['id'], 'name': baseline_task['name']},
                'compare_results': compare_results,
                'overall': overall,
                'pass_count': pass_count,
                'warn_count': warn_count,
                'fail_count': fail_count,
            })

        compare_result = compare_service.compare(task_id, baseline_id)
        return jsonify({
            'success': True,
            'task': {'id': task['id'], 'name': task['name'], 'status': task['status']},
            'baseline_task': {'id': baseline_task['id'], 'name': baseline_task['name']},
            'compare_result': compare_result,
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@baselines_bp.route('/api/tasks/<int:task_id>/compare_subtasks/<int:baseline_id>', endpoint='api_compare_subtasks')
def api_compare_subtasks(task_id, baseline_id):
    """子任务级别对比 API：按 IO 模型 (bs, rw, iodepth, rwmixread) 匹配，
    与聚合对比 _io_model_name 一致，不区分 node_id / device。

    重测判定标准（用户明确要求）：lat_avg 增加 >10% 即为不符合预期（FAIL）。
    用于"一键创建重测任务"功能：FAIL 的子任务需要重测。
    场景去重：按 (bs, rw, iodepth, rwmixread) 去重，确保场景数最少。
    """
    try:
        current_subs = TaskNodeModel.get_by_task_id_lite(task_id)
        baseline_subs = TaskNodeModel.get_by_task_id_lite(baseline_id)

        # 只对比有数据且 completed/partial_failed 的子任务
        def filter_valid(subs):
            return [s for s in subs if s.get('status') in ('completed', 'partial_failed')
                    and s.get('lat_avg') is not None and s.get('iops') is not None
                    and s.get('fio_bs') and s.get('fio_rw') and s.get('fio_iodepth')]

        current_valid = filter_valid(current_subs)
        baseline_valid = filter_valid(baseline_subs)

        # 建立基线索引：key = _io_model_name(bs, rw, iodepth, rwmixread)
        # 与聚合对比一致，不区分 node_id / device
        baseline_map = {}
        for bs_sub in baseline_valid:
            model = _io_model_name(
                bs_sub.get('fio_bs'), bs_sub.get('fio_rw'),
                bs_sub.get('fio_iodepth'), bs_sub.get('rwmixread'))
            if model not in baseline_map:
                baseline_map[model] = bs_sub

        # 4 指标阈值（用于展示，与 compare_service.compare_values 一致）
        thresholds = {
            'iops': {'warn': -0.05, 'fail': -0.10, 'direction': 'lower_is_bad'},
            'bw': {'warn': -0.05, 'fail': -0.10, 'direction': 'lower_is_bad'},
            'lat_avg': {'warn': 0.10, 'fail': 0.20, 'direction': 'higher_is_bad'},
            'lat_99': {'warn': 0.15, 'fail': 0.30, 'direction': 'higher_is_bad'},
        }

        def compare_metric(metric, base_val, curr_val):
            if base_val is None or base_val == 0 or curr_val is None:
                return 0, 'SKIP'
            change = (curr_val - base_val) / base_val
            threshold = thresholds[metric]
            if threshold['direction'] == 'higher_is_bad':
                if change >= threshold['fail']:
                    return round(change * 100, 1), 'FAIL'
                elif change >= threshold['warn']:
                    return round(change * 100, 1), 'WARN'
                else:
                    return round(change * 100, 1), 'PASS'
            else:
                if change <= threshold['fail']:
                    return round(change * 100, 1), 'FAIL'
                elif change <= threshold['warn']:
                    return round(change * 100, 1), 'WARN'
                else:
                    return round(change * 100, 1), 'PASS'

        results = []
        pass_count = 0
        warn_count = 0
        fail_count = 0

        for curr in current_valid:
            key = _io_model_name(
                curr.get('fio_bs'), curr.get('fio_rw'),
                curr.get('fio_iodepth'), curr.get('rwmixread'))
            base = baseline_map.get(key)
            if not base:
                continue

            # 对比 4 个指标（展示用）
            metrics_detail = {}
            for metric in ('iops', 'bw', 'lat_avg', 'lat_99'):
                base_val = base.get(metric) or 0
                curr_val = curr.get(metric) or 0
                change_pct, status = compare_metric(metric, base_val, curr_val)
                metrics_detail[metric] = {
                    'baseline': round(base_val, 2),
                    'current': round(curr_val, 2),
                    'change_pct': change_pct,
                    'status': status,
                }

            # 重测判定：lat_avg 增加 >10% 即为 FAIL（用户明确要求）
            base_lat = base.get('lat_avg') or 0
            curr_lat = curr.get('lat_avg') or 0
            if base_lat > 0:
                lat_change_pct = round((curr_lat - base_lat) / base_lat * 100, 1)
            else:
                lat_change_pct = 0

            if lat_change_pct > 10:
                status = 'FAIL'
                fail_count += 1
            else:
                status = 'PASS'
                pass_count += 1

            results.append({
                'subtask_id': curr.get('id'),
                'node_id': curr.get('node_id'),
                'node_name': curr.get('node_name') or '',
                'device': curr.get('device') or curr.get('device_path') or '',
                'scenario_id': curr.get('scenario_id'),
                'fio_bs': curr.get('fio_bs'),
                'fio_rw': curr.get('fio_rw'),
                'fio_iodepth': curr.get('fio_iodepth'),
                'rwmixread': curr.get('rwmixread'),
                'metrics': metrics_detail,
                'baseline_lat_avg': round(base_lat, 2),
                'current_lat_avg': round(curr_lat, 2),
                'lat_avg_change_pct': lat_change_pct,
                'status': status,
            })

        overall = 'FAIL' if fail_count > 0 else 'PASS'

        return jsonify({
            'success': True,
            'compare_results': results,
            'overall': overall,
            'pass_count': pass_count,
            'warn_count': 0,
            'fail_count': fail_count,
            'total_count': len(results),
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@baselines_bp.route('/api/tasks/<int:task_id>/set_baseline', methods=['POST'], endpoint='api_set_baseline')
def api_set_baseline(task_id):
    """JSON API: 设置任务为基线（通过 baseline_entry_service 录入）

    请求体:
      {
        "category": "分类名",
        "version": "版本名",
        "env_name": "环境名",
        "description": "描述（可选）"
      }

    逻辑:
      - 从任务子任务中提取性能数据（按 IO 模型粒度）
      - 调用 BaselineEntryService.enter_from_task 录入
      - 如果 IO 模型已存在则更新，不存在则插入
    """
    from services.baseline_entry_service import BaselineEntryService

    try:
        data = request.get_json(silent=True) or {}
        category = (data.get('category') or '').strip()
        version = (data.get('version') or '').strip()
        env_name = (data.get('env_name') or '').strip()
        description = (data.get('description') or '').strip()

        if not category:
            return jsonify({'success': False, 'message': '请选择分类'}), 400
        if not version:
            return jsonify({'success': False, 'message': '请选择版本'}), 400
        if not env_name:
            return jsonify({'success': False, 'message': '请选择环境'}), 400

        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404
        if task['status'] not in ('completed', 'partial_failed', 'failed'):
            return jsonify({'success': False, 'message': '只能将已完成、部分失败或失败的任务设为基线'}), 400

        # 从任务子任务中提取性能数据（按 IO 模型粒度）
        entries = BaselineEntryService.extract_entries_from_task(
            task_id, granularity='subtask_detail'
        )
        if not entries:
            return jsonify({'success': False, 'message': '该任务无可用性能数据，无法设为基线'}), 400

        # 使用 BaselineEntryService 录入（自动 upsert: 已存在则更新，不存在则插入）
        operator = f'task_{task_id}_set_baseline'
        result = BaselineEntryService.enter_from_task(
            task_id, category, version, env_name, entries, operator
        )

        return jsonify({
            'success': True,
            'result': result,
            'message': f"基线录入完成: 新增 {result.get('new_entries', 0)} 条, "
                       f"更新 {result.get('updated_entries', 0)} 条"
        })
    except ValueError as e:
        return jsonify({'success': False, 'message': str(e)}), 400
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@baselines_bp.route('/api/tasks/<int:task_id>/environment', endpoint='api_get_environment')
def api_get_environment(task_id):
    """获取任务环境配置"""
    env = EnvironmentModel.get_by_task_id(task_id)
    return jsonify({'success': True, 'environment': env})


@baselines_bp.route('/api/tasks/<int:task_id>/environment', methods=['POST'], endpoint='api_save_environment')
def api_save_environment(task_id):
    """保存/更新任务环境配置"""
    try:
        data = request.get_json()
        version = data.get('version', '')
        cluster_info = data.get('cluster_info', '')
        pool_config = data.get('pool_config', '')
        notes = data.get('notes', '')
        existing = EnvironmentModel.get_by_task_id(task_id)
        if existing:
            EnvironmentModel.update(task_id, version, cluster_info, pool_config, notes)
        else:
            EnvironmentModel.create(task_id, version, cluster_info, pool_config, notes)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
