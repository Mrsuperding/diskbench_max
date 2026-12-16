# -*- coding: utf-8 -*-
"""任务详情和列表路由"""
import math
from flask import render_template, redirect, url_for, flash, request, jsonify
from models import TaskModel, ResultModel, EnvironmentModel, TaskNodeModel, BaselineModel, LatencySampleModel
from services.analytics.scenario_expander import RW_LABELS, build_io_model_key, sort_io_model_keys, has_comma_residual
from . import tasks_bp


@tasks_bp.route('/tasks', endpoint='task_list_page')
def task_list_page():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    search = request.args.get('search', '').strip()
    status_filter = request.args.get('status', '').strip()

    tasks, total, total_pages = TaskModel.get_paged_list(page, per_page, search, status_filter)

    return render_template('task_list.html',
        tasks=tasks,
        page=page,
        per_page=per_page,
        total=total,
        total_pages=total_pages,
        search=search,
        status_filter=status_filter)


@tasks_bp.route('/api/tasks', endpoint='api_task_list')
def api_task_list():
    """任务列表 JSON API"""
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    search = request.args.get('search', '').strip()
    status_filter = request.args.get('status', '').strip()
    workspace_id = request.args.get('workspace_id', type=int)

    tasks, total, total_pages = TaskModel.get_paged_list(page, per_page, search, status_filter, workspace_id)

    return jsonify({
        'success': True,
        'tasks': tasks,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages,
    })


@tasks_bp.route('/tasks/<int:task_id>', endpoint='task_detail_page')
def task_detail_page(task_id):
    """任务详情页面"""
    task = TaskModel.get_by_id(task_id)
    if not task:
        flash('任务不存在', 'danger')
        return redirect(url_for('tasks.task_list_page'))

    results = ResultModel.get_by_task_id(task_id)
    environment = EnvironmentModel.get_by_task_id(task_id)
    sub_tasks = TaskNodeModel.get_by_task_id_lite(task_id)

    baseline = None
    if task['scenario_id'] and task['scenario_id'] > 0:
        baseline = BaselineModel.get_by_scenario_id(task['scenario_id'])

    exec_orders = set(st.get('exec_order', 0) for st in sub_tasks) if sub_tasks else set()
    is_serial = len(exec_orders) > 1
    has_summary = task.get('total_iops') is not None and task['total_iops'] > 0

    perf_summary = None
    if task['status'] in ('completed', 'partial_failed') and sub_tasks:
        try:
            all_samples = LatencySampleModel.get_samples_by_task(task_id)

            if all_samples:
                st_groups = {}
                for s in all_samples:
                    stid = s['sub_task_id']
                    if stid not in st_groups:
                        st_groups[stid] = []
                    st_groups[stid].append(s)

                st_summaries = []
                for stid, samples in st_groups.items():
                    iops_values = [s['iops'] for s in samples if s['iops'] and s['iops'] > 0]
                    lat_values = [s['lat_avg'] for s in samples if s['lat_avg'] and s['lat_avg'] > 0]
                    bw_values = [s['bw'] for s in samples if s['bw'] and s['bw'] > 0]

                    if not iops_values:
                        continue

                    iops_mean = sum(iops_values) / len(iops_values)
                    iops_std = math.sqrt(sum((v - iops_mean)**2 for v in iops_values) / len(iops_values)) if len(iops_values) > 1 else 0
                    iops_cv = (iops_std / iops_mean * 100) if iops_mean > 0 else 0

                    lat_min = min(lat_values) if lat_values else 0
                    lat_max_val = max(lat_values) if lat_values else 0
                    lat_mean = sum(lat_values) / len(lat_values) if lat_values else 0

                    max_lat_second = 0
                    max_lat_value = 0
                    for s in samples:
                        if s.get('lat_max') and s['lat_max'] > max_lat_value:
                            max_lat_value = s['lat_max']
                            max_lat_second = s['second']

                    st_info = None
                    for st in sub_tasks:
                        if st['id'] == stid:
                            st_info = st
                            break

                    final_p99 = samples[-1].get('lat_p99', 0) or 0
                    p99_avg_ratio = final_p99 / lat_mean if lat_mean > 0 else 0

                    scenario_name = st_info.get('scenario_name', '') if st_info else ''
                    if st_info and st_info.get('fio_bs'):
                        rw_label = RW_LABELS.get(st_info['fio_rw'], st_info['fio_rw'])
                        iodepth_label = st_info.get('fio_iodepth', 0) or st_info.get('scenario_iodepth', 1)
                        scenario_name += f" [{st_info['fio_bs']} {rw_label} {iodepth_label}D]"

                    st_summaries.append({
                        'sub_task_id': stid,
                        'scenario_name': scenario_name,
                        'device': st_info.get('device', '') if st_info else '',
                        'sample_count': len(samples),
                        'duration': samples[-1]['second'] if samples else 0,
                        'iops_mean': round(iops_mean, 1),
                        'iops_cv': round(iops_cv, 1),
                        'bw_mean': round(sum(bw_values) / len(bw_values), 2) if bw_values else 0,
                        'lat_mean': round(lat_mean, 1),
                        'lat_min': round(lat_min, 1),
                        'lat_max_avg': round(lat_max_val, 1),
                        'lat_max_absolute': round(max_lat_value, 1),
                        'lat_max_second': max_lat_second,
                        'p99': round(final_p99, 1),
                        'p999': round((samples[-1].get('lat_p999', 0) or 0), 1),
                        'p9999': round((samples[-1].get('lat_p9999', 0) or 0), 1),
                        'p99_avg_ratio': round(p99_avg_ratio, 1),
                    })

                if st_summaries:
                    max_cv = max(s['iops_cv'] for s in st_summaries)
                    max_ratio = max(s['p99_avg_ratio'] for s in st_summaries)

                    if max_cv < 5 and max_ratio < 2:
                        overall_grade = 'excellent'
                        overall_text = '性能稳定'
                        overall_icon = '\U0001f7e2'
                    elif max_cv < 15 and max_ratio < 5:
                        overall_grade = 'normal'
                        overall_text = '性能正常'
                        overall_icon = '\U0001f7e1'
                    else:
                        overall_grade = 'attention'
                        overall_text = '需要关注'
                        overall_icon = '\U0001f534'

                    total_duration = max(s['duration'] for s in st_summaries)
                    node_count = len(set(st.get('node_id', 0) for st in sub_tasks))
                    device_count = len(set(st.get('device', '') for st in sub_tasks))

                    scenario_names = list(set(s['scenario_name'] for s in st_summaries if s['scenario_name']))
                    scenario_desc = '、'.join(scenario_names) if scenario_names else '性能'

                    perf_summary = {
                        'node_count': node_count,
                        'device_count': device_count,
                        'total_duration': total_duration,
                        'scenario_desc': scenario_desc,
                        'sub_task_stats': st_summaries,
                        'overall_grade': overall_grade,
                        'overall_text': overall_text,
                        'overall_icon': overall_icon,
                        'max_cv': max_cv,
                        'max_ratio': max_ratio,
                    }
        except Exception as e:
            print(f'[WARN] 性能总结计算失败: {e}')
            perf_summary = None

    aggregated = _compute_aggregation(sub_tasks) if sub_tasks else None

    return render_template(
        'task_detail.html',
        task=task,
        results=results,
        environment=environment,
        baseline=baseline,
        sub_tasks=sub_tasks,
        is_serial=is_serial,
        has_summary=has_summary,
        perf_summary=perf_summary,
        aggregated=aggregated,
    )


def _build_io_model_label(io_model_key):
    bs, rw, iodepth, numjobs = io_model_key
    if not bs or not rw:
        return '未知IO模型'
    rw_label = RW_LABELS.get(rw, rw)
    if rw == 'randrw':
        rw_label = '70R30W_100%Rand'  # 默认值，实际 mix 由调用方覆盖
    return f'{bs}_{rw_label}_{iodepth}D'


def _compute_aggregation(sub_tasks):
    """
    计算按节点聚合和全节点聚合数据

    聚合规则（来自 FIO 官方语义）：
      - IOPS/BW: 求和（多设备并行时吞吐叠加）
      - lat_avg: IOPS 加权平均（高 IOPS 设备的时延权重更大）
      - P99/P999/P9999/lat_max: 取最差方向（max），因为 SLA 由最慢设备决定
      - iops_read/iops_write/bw_read/bw_write: 同 iops/bw 求和
      - read_lat/write_lat: 同 lat_avg IOPS 加权平均
    """
    node_map = {}
    for st in sub_tasks:
        if st['status'] not in ('completed', 'partial_failed'):
            continue
        nid = st.get('node_id', 0)
        nname = st.get('node_name', '') or str(nid)
        if nid not in node_map:
            node_map[nid] = {'node_id': nid, 'node_name': nname, 'sub_tasks': []}
        node_map[nid]['sub_tasks'].append(st)

    if not node_map:
        return None

    def _aggregate_group(st_list, label):
        """对一组子任务做聚合"""
        total_iops = sum(st.get('iops', 0) or 0 for st in st_list)
        total_iops_read = sum(st.get('iops_read', 0) or 0 for st in st_list)
        total_iops_write = sum(st.get('iops_write', 0) or 0 for st in st_list)
        total_bw = sum(st.get('bw', 0) or 0 for st in st_list)
        total_bw_read = sum(st.get('bw_read', 0) or 0 for st in st_list)
        total_bw_write = sum(st.get('bw_write', 0) or 0 for st in st_list)

        lat_vals = [(st.get('lat_avg', 0) or 0, st.get('iops', 0) or 0) for st in st_list]
        weighted_lat = sum(l * i for l, i in lat_vals) / total_iops if total_iops > 0 else 0

        read_lat_vals = [(st.get('read_lat', 0) or 0, st.get('iops_read', 0) or 0) for st in st_list if st.get('read_lat')]
        weighted_read_lat = sum(l * i for l, i in read_lat_vals) / total_iops_read if total_iops_read > 0 else 0

        write_lat_vals = [(st.get('write_lat', 0) or 0, st.get('iops_write', 0) or 0) for st in st_list if st.get('write_lat')]
        weighted_write_lat = sum(l * i for l, i in write_lat_vals) / total_iops_write if total_iops_write > 0 else 0

        max_p99 = max(st.get('lat_99', 0) or 0 for st in st_list)
        max_p999 = max(st.get('lat_999', 0) or 0 for st in st_list)
        max_p9999 = max(st.get('lat_9999', 0) or 0 for st in st_list)
        max_lat = max(st.get('lat_max', 0) or 0 for st in st_list)

        devices = list(set(st.get('device', '') for st in st_list))
        scenarios = list(set(
            (st.get('fio_bs', ''), st.get('fio_rw', ''), st.get('fio_iodepth', 0))
            for st in st_list if st.get('fio_bs')
        ))

        return {
            'label': label,
            'subtask_count': len(st_list),
            'devices': ', '.join(sorted(devices)),
            'iops': round(total_iops, 1),
            'iops_read': round(total_iops_read, 1),
            'iops_write': round(total_iops_write, 1),
            'bw': round(total_bw, 2),
            'bw_read': round(total_bw_read, 2),
            'bw_write': round(total_bw_write, 2),
            'lat_avg': round(weighted_lat, 1),
            'read_lat': round(weighted_read_lat, 1) if weighted_read_lat else None,
            'write_lat': round(weighted_write_lat, 1) if weighted_write_lat else None,
            'lat_99': round(max_p99, 1),
            'lat_999': round(max_p999, 1),
            'lat_9999': round(max_p9999, 1),
            'lat_max': round(max_lat, 1),
            'scenario_count': len(scenarios),
        }

    by_node = []
    for nid in sorted(node_map.keys()):
        info = node_map[nid]
        by_node.append(_aggregate_group(info['sub_tasks'], info['node_name']))

    all_completed = [st for st in sub_tasks if st['status'] in ('completed', 'partial_failed')]
    total_agg = _aggregate_group(all_completed, '全部节点') if all_completed else None

    io_model_map = {}
    for st in all_completed:
        # 使用与执行器相同的分组键：包含场景ID
        key = (st.get('scenario_id', 0), st.get('fio_bs', ''), st.get('fio_rw', ''),
               str(st.get('fio_iodepth', 0) or 0), st.get('scenario_numjobs', 1) or 1)
        if key not in io_model_map:
            io_model_map[key] = []
        io_model_map[key].append(st)

    by_io_model = []
    for key in sorted(io_model_map.keys()):
        scenario_id, bs, rw, iodepth, numjobs = key
        # 获取场景名称用于显示
        scenario_name = f'场景{scenario_id}'
        for st in io_model_map[key]:
            if st.get('scenario_name'):
                scenario_name = st['scenario_name']
                break

        # Bug 2 修复：rw 用 RW_LABELS 转换为标准标签
        rw_label = RW_LABELS.get(rw, rw)
        if rw == 'randrw':
            mix = 70
            for st in io_model_map[key]:
                mix = int(st.get('rwmixread', 70) or 70)
                break
            rw_label = f'{mix}R{100-mix}W_100%Rand'

        label = f'{bs}_{rw_label}_{iodepth}D' if bs and rw else '未知IO模型'
        agg = _aggregate_group(io_model_map[key], label)
        agg['device_count'] = len(set(st.get('device', '') for st in io_model_map[key]))
        agg['node_count'] = len(set(st.get('node_id', 0) for st in io_model_map[key]))

        # 修改标签格式：2VM_3VOL_4k_100R0W_100%Rand_1D + 场景信息
        # 需要计算实际的VM和VOL数量
        device_list = []
        for st in io_model_map[key]:
            # 处理逗号分隔的设备，拆分为独立设备的列表
            devices = [d.strip() for d in st.get('device', '').split(',') if d.strip()]
            device_list.extend(devices)

        unique_devices = list(set(device_list))  # 去重后的独立设备列表
        vol_count = len(unique_devices)  # VOL数量

        # 计算VM数量（不同的节点）
        unique_nodes = set(st.get('node_id', 0) for st in io_model_map[key])
        vm_count = len(unique_nodes)  # VM数量

        base_label = label  # 已包含 rw_label 转换
        new_label = f'{vm_count}VM_{vol_count}VOL_{base_label}'

        # 添加场景信息到标签中，便于区分不同场景的相同IO模型
        final_label = f'{scenario_name}_{new_label}'

        agg['label'] = final_label
        agg['base_label'] = base_label
        agg['scenario_name'] = scenario_name
        agg['scenario_id'] = scenario_id
        agg['vm_count'] = vm_count
        agg['vol_count'] = vol_count
        agg['sub_task_breakdown'] = f"{len(io_model_map[key])}个子任务（{vol_count}个VOL，{vm_count}个VM）"
        by_io_model.append(agg)

    comma_residual_detected = False
    comma_residual_details = []
    for st in sub_tasks:
        if has_comma_residual(st.get('fio_bs', ''), st.get('fio_rw', ''), st.get('fio_iodepth', '')):
            comma_residual_detected = True
            bs_val = st.get('fio_bs', '')
            rw_val = st.get('fio_rw', '')
            iodepth_val = st.get('fio_iodepth', '')
            residual_parts = []
            if bs_val and ',' in str(bs_val):
                residual_parts.append(f"fio_bs='{bs_val}'")
            if rw_val and ',' in str(rw_val):
                residual_parts.append(f"fio_rw='{rw_val}'")
            if iodepth_val and ',' in str(iodepth_val):
                residual_parts.append(f"fio_iodepth='{iodepth_val}'")
            comma_residual_details.append(f"ST{st['id']}: {', '.join(residual_parts)}")

    device_set = set(st.get('device', '') for st in sub_tasks if st.get('device'))
    sub_task_explanation = f"{len(io_model_map)}个IO模型 × {len(device_set)}个设备 = {len(sub_tasks)}个子任务"

    return {
        'by_node': by_node,
        'by_io_model': by_io_model,
        'total': total_agg,
        'node_count': len(node_map),
        'io_model_count': len(io_model_map),
        'comma_residual_detected': comma_residual_detected,
        'comma_residual_details': comma_residual_details,
        'sub_task_explanation': sub_task_explanation,
    }
