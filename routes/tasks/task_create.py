# -*- coding: utf-8 -*-
"""任务创建路由"""
import json
from collections import OrderedDict
import logging
from datetime import datetime
from flask import render_template, request, redirect, url_for, flash, jsonify
from models import get_db_connection, TaskModel, ScenarioModel, NodeModel, TaskNodeModel, EnvironmentModel, TestHostConfigModel, TestCaseModel, NodeDeviceModel
from models.task_scenario import TaskScenarioModel
from services import TaskEngine
from services.analytics.scenario_expander import expand_scenario, is_matrix_scenario, has_comma_residual
from . import tasks_bp

logger = logging.getLogger(__name__)


def _validate_fio_params(bs, rw, iodepth):
    """
    校验FIO核心参数的合法性，防止空值或非法值静默入库。

    Args:
        bs: 块大小，必须为非空字符串（如 "4k"），支持逗号分隔多值（如 "4k,8k"）
        rw: 读写模式，必须为非空字符串（如 "randread"），支持逗号分隔多值
        iodepth: IO深度，必须为正整数（>=1），支持逗号分隔多值（如 "1,128"）

    Raises:
        ValueError: 参数不合法时抛出，包含具体缺失字段信息

    Examples:
        >>> _validate_fio_params('4k', 'randread', 1)       # 通过
        >>> _validate_fio_params('4k,8k', 'randread', '1,128')  # 通过（多值）
        >>> _validate_fio_params('', 'randread', 1)         # raise ValueError('块大小(bs)参数缺失')
        >>> _validate_fio_params('4k', 'randread', 0)       # raise ValueError('IO深度(iodepth)参数缺失或为0')
    """
    if not bs or not str(bs).strip():
        raise ValueError('块大小(bs)参数缺失，请检查场景配置')
    if not rw or not str(rw).strip():
        raise ValueError('读写模式(rw)参数缺失，请检查场景配置')
    # 支持逗号分隔的多值 iodepth（如 "1,128"），逐个校验
    iod_str = str(iodepth) if iodepth else ''
    iod_parts = [s.strip() for s in iod_str.split(',') if s.strip()]
    if not iod_parts:
        raise ValueError('IO深度(iodepth)参数缺失或为0，请检查场景配置')
    for part in iod_parts:
        try:
            iod_val = int(part)
        except (ValueError, TypeError):
            raise ValueError(f'IO深度(iodepth)参数非法: "{part}"')
        if iod_val <= 0:
            raise ValueError(f'IO深度(iodepth)参数必须>0: "{part}"')


def _validate_fio_params_or_flash(bs, rw, iodepth):
    """
    POST 表单路径专用的参数校验包装。

    校验失败时 flash 错误消息并返回 None，
    而非抛出异常（因为 POST 表单路径使用 flash + redirect 模式）。

    Returns:
        True: 校验通过
        None: 校验失败（已 flash 错误消息）
    """
    try:
        _validate_fio_params(bs, rw, iodepth)
        return True
    except ValueError as e:
        flash(str(e), 'warning')
        return None


@tasks_bp.route('/tasks/create', endpoint='task_create_page')
def task_create_page():
    """发起测试页面"""
    scenarios = ScenarioModel.get_all()
    nodes = NodeModel.get_all()
    default_task_name = datetime.now().strftime('%Y%m%d_%H%M%S')
    default_scenario_id = scenarios[0]['id'] if scenarios else None

    clone_task_id = request.args.get('clone_task_id', type=int)
    clone_data = None
    clone_task_nodes = []
    clone_sub_tasks = []
    if clone_task_id:
        clone_task = TaskModel.get_by_id(clone_task_id)
        if clone_task:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute('SELECT node_id, devices FROM task_nodes WHERE task_id = %s AND scenario_id = 0', (clone_task_id,))
            task_node_rows = cursor.fetchall()
            node_devices = {row['node_id']: row['devices'] for row in task_node_rows}
            clone_task_nodes = [{'node_id': row['node_id'], 'devices': row['devices']} for row in task_node_rows]
            clone_sub_tasks = TaskNodeModel.get_by_task_id_lite(clone_task_id)
            cursor.execute('SELECT * FROM environments WHERE task_id = %s', (clone_task_id,))
            env_row = cursor.fetchone()
            env = dict(env_row) if env_row else {}
            conn.close()

            clone_data = {
                'name': clone_task['name'] + '_retry',
                'scenario_id': clone_task['scenario_id'],
                'node_devices': node_devices,
                'version': env.get('version', ''),
                'notes': env.get('notes', ''),
                'cluster_info': env.get('cluster_info', ''),
                'pool_config': env.get('pool_config', ''),
            }
            default_task_name = datetime.now().strftime('%Y%m%d_%H%M%S')
            default_scenario_id = clone_data['scenario_id']

    return render_template(
        'task_create.html',
        scenarios=scenarios,
        nodes=nodes,
        default_task_name=default_task_name,
        default_scenario_id=default_scenario_id,
        clone_data=clone_data,
        clone_task_id=clone_task_id,
        clone_task_nodes=clone_task_nodes,
        clone_sub_tasks=clone_sub_tasks or []
    )


@tasks_bp.route('/tasks/create', methods=['POST'], endpoint='task_create')
def task_create():
    """创建并提交任务（支持简单模式和高级模式）"""
    try:
        mode = request.form.get('mode', 'simple')
        task_name = request.form.get('task_name')
        version = request.form.get('version', '')
        notes = request.form.get('notes', '')
        cluster_info = request.form.get('cluster_info', '')
        pool_config = request.form.get('pool_config', '')

        if mode == 'simple':
            scenario_id = request.form.get('scenario_id')
            node_ids = request.form.getlist('node_ids')

            if not node_ids:
                flash('请选择至少一个节点', 'warning')
                return redirect(url_for('tasks.task_create_page'))

            for node_id in node_ids:
                devices = request.form.get(f'devices_{node_id}', '').strip()
                if not devices:
                    flash(f'请为节点填写设备路径', 'warning')
                    return redirect(url_for('tasks.task_create_page'))

            runtime_str = request.form.get('runtime', '0')
            runtime_val = int(runtime_str) if runtime_str else 0
            if runtime_val <= 0:
                scenario = ScenarioModel.get_by_id(int(scenario_id))
                runtime_val = scenario['runtime'] if scenario else 60

            scenario = ScenarioModel.get_by_id(int(scenario_id))

            if scenario and is_matrix_scenario(scenario):
                task_id = TaskModel.create(task_name, int(scenario_id))

                for node_id in node_ids:
                    devices = request.form.get(f'devices_{node_id}', '').strip()
                    TaskModel.add_node(task_id, int(node_id), devices)
            else:
                if not scenario:
                    flash('场景不存在', 'warning')
                    return redirect(url_for('tasks.task_create_page'))

                if has_comma_residual(scenario['bs'], scenario['rw'], scenario['iodepth']):
                    logger.warning("简单模式场景 %s is_matrix=False 但含逗号残留，触发兜底展开", scenario_id)
                    task_id = TaskModel.create(task_name, int(scenario_id))

                    for node_id in node_ids:
                        devices = request.form.get(f'devices_{node_id}', '').strip()
                        TaskModel.add_node(task_id, int(node_id), devices)
                else:
                    if not _validate_fio_params_or_flash(scenario['bs'], scenario['rw'], scenario['iodepth']):
                        return redirect(url_for('tasks.task_create_page'))

                    task_id = TaskModel.create(task_name, int(scenario_id))

                    for node_id in node_ids:
                        devices = request.form.get(f'devices_{node_id}', '').strip()
                        TaskModel.add_node(task_id, int(node_id), devices)

        elif mode == 'advanced':
            sub_tasks_json = request.form.get('sub_tasks_json', '[]')
            sub_tasks_data = json.loads(sub_tasks_json)

            if not sub_tasks_data:
                flash('请添加至少一个子任务', 'warning')
                return redirect(url_for('tasks.task_create_page'))

            expanded_tasks = []
            for st in sub_tasks_data:
                device_str = st.get('device', '')
                device_list = [d.strip() for d in device_str.split(',') if d.strip()]
                if len(device_list) > 1:
                    # 每个设备独立创建子任务
                    for device in device_list:
                        new_st = dict(st)
                        new_st['device'] = device
                        expanded_tasks.append(new_st)
                else:
                    expanded_tasks.append(st)

            task_id = TaskModel.create(task_name, 0)

            # 高级模式：先收集 node_id→devices 映射创建注册行，再创建执行行
            node_devices_map = OrderedDict()
            for st in expanded_tasks:
                nid = int(st.get('node_id', 0))
                if nid not in node_devices_map:
                    node_devices_map[nid] = set()
                dev = st.get('device', '')
                for d in dev.split(','):
                    d = d.strip()
                    if d:
                        node_devices_map[nid].add(d)

            for nid, dev_set in node_devices_map.items():
                TaskModel.add_node(task_id, nid, ','.join(sorted(dev_set)))

            global_exec_order = 0
            for st in expanded_tasks:
                sid = int(st.get('scenario_id', 0))
                if not sid:
                    sub_bs = st.get('fio_bs', '')
                    sub_rw = st.get('fio_rw', '')
                    sub_iodepth = st.get('fio_iodepth', 0)
                    if not (sub_bs and sub_rw and sub_iodepth):
                        raise ValueError('scenario_id=0 时必须指定 fio_bs, fio_rw, fio_iodepth')
                    _validate_fio_params(sub_bs, sub_rw, sub_iodepth)
                    # 展开逗号分隔的 bs/rw/iodepth 为多个子任务
                    bs_list = [b.strip() for b in str(sub_bs).split(',') if b.strip()]
                    rw_list = [r.strip() for r in str(sub_rw).split(',') if r.strip()]
                    iod_list = [str(i).strip() for i in str(sub_iodepth).split(',') if str(i).strip()]
                    for _bs in bs_list:
                        for _rw in rw_list:
                            for _iod in iod_list:
                                TaskNodeModel.create(
                                    task_id, 0,
                                    int(st['node_id']), st['device'],
                                    exec_order=global_exec_order,
                                    runtime=int(st.get('runtime', 0)),
                                    start_delay=int(st.get('start_delay', 0)),
                                    fio_bs=_bs,
                                    fio_rw=_rw,
                                    fio_iodepth=int(_iod),
                                    time_based=int(st.get('time_based', 1)),
                                    size=st.get('size', ''),
                                    direct=int(st.get('direct', 1)),
                                    numjobs=int(st.get('numjobs', 1)),
                                    rwmixread=int(st.get('rwmixread', 70)),
                                    offset=st.get('offset', ''),
                                )
                                global_exec_order += 1
                    continue

                scenario_obj = ScenarioModel.get_by_id(sid)
                if not scenario_obj:
                    raise ValueError(f'场景不存在 (scenario_id={sid})')

                # 检查子任务数据中是否有逗号分隔的场景参数（优先级高于场景本身的参数）
                st_bs = st.get('fio_bs') or st.get('bs', '')
                st_rw = st.get('fio_rw') or st.get('rw', '')
                st_iodepth = st.get('fio_iodepth') or st.get('iodepth', '')

                # 只有当子任务数据中明确指定了逗号分隔的参数时才展开
                if has_comma_residual(st_bs, st_rw, st_iodepth):
                    # 构建临时场景对象，只展开子任务数据中指定的参数
                    temp_scenario = {
                        'bs': st_bs if st_bs else scenario_obj.get('bs', ''),
                        'rw': st_rw if st_rw else scenario_obj.get('rw', ''),
                        'iodepth': st_iodepth if st_iodepth else scenario_obj.get('iodepth', ''),
                        'rwmixread': scenario_obj.get('rwmixread', 70) or 70,
                    }

                    combos = expand_scenario(temp_scenario)
                    for combo in combos:
                        TaskNodeModel.create(
                            task_id, sid,
                            int(st['node_id']), st['device'],
                            exec_order=global_exec_order,
                            runtime=int(st.get('runtime', 0)),
                            start_delay=int(st.get('start_delay', 0)),
                            fio_bs=combo['bs'],
                            fio_rw=combo['rw'],
                            fio_iodepth=combo['iodepth'],
                            time_based=scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0,
                            size=scenario_obj.get('size') or '',
                            direct=scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1,
                            numjobs=scenario_obj.get('numjobs') or 1,
                            rwmixread=scenario_obj.get('rwmixread') or 70,
                            offset=scenario_obj.get('offset') or '',
                        )
                        global_exec_order += 1
                    continue  # 跳过else分支，避免重复创建
                else:
                    # 子任务数据未指定逗号分隔参数
                    # 如果子任务明确指定了 fio_bs/fio_rw/fio_iodepth，直接使用这些值
                    if st_bs or st_rw or st_iodepth:
                        TaskNodeModel.create(
                            task_id, sid,
                            int(st['node_id']), st['device'],
                            exec_order=global_exec_order,
                            runtime=int(st.get('runtime', 0)),
                            start_delay=int(st.get('start_delay', 0)),
                            fio_bs=st_bs or scenario_obj['bs'],
                            fio_rw=st_rw or scenario_obj['rw'],
                            fio_iodepth=int(st_iodepth) if st_iodepth else int(scenario_obj['iodepth']),
                            time_based=scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0,
                            size=scenario_obj.get('size') or '',
                            direct=scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1,
                            numjobs=scenario_obj.get('numjobs') or 1,
                            rwmixread=scenario_obj.get('rwmixread') or 70,
                            offset=scenario_obj.get('offset') or '',
                        )
                        global_exec_order += 1
                    elif has_comma_residual(scenario_obj['bs'], scenario_obj['rw'], scenario_obj['iodepth']):
                        logger.warning("场景 %s is_matrix=False 但含逗号残留，触发兜底展开", sid)
                        combos = expand_scenario(scenario_obj)
                        for combo in combos:
                            TaskNodeModel.create(
                                task_id, sid,
                                int(st['node_id']), st['device'],
                                exec_order=global_exec_order,
                                runtime=int(st.get('runtime', 0)),
                                start_delay=int(st.get('start_delay', 0)),
                                fio_bs=combo['bs'],
                                fio_rw=combo['rw'],
                                fio_iodepth=combo['iodepth'],
                                time_based=scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0,
                                size=scenario_obj.get('size') or '',
                                direct=scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1,
                                numjobs=scenario_obj.get('numjobs') or 1,
                                rwmixread=scenario_obj.get('rwmixread') or 70,
                                offset=scenario_obj.get('offset') or '',
                            )
                            global_exec_order += 1
                    else:
                        _validate_fio_params(scenario_obj['bs'], scenario_obj['rw'], scenario_obj['iodepth'])
                        TaskNodeModel.create(
                            task_id, sid,
                            int(st['node_id']), st['device'],
                            exec_order=global_exec_order,
                            runtime=int(st.get('runtime', 0)),
                            start_delay=int(st.get('start_delay', 0)),
                            fio_bs=scenario_obj['bs'],
                            fio_rw=scenario_obj['rw'],
                            fio_iodepth=scenario_obj['iodepth'],
                            time_based=scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0,
                            size=scenario_obj.get('size') or '',
                            direct=scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1,
                            numjobs=scenario_obj.get('numjobs') or 1,
                            rwmixread=scenario_obj.get('rwmixread') or 70,
                            offset=scenario_obj.get('offset') or '',
                        )
                        global_exec_order += 1

        EnvironmentModel.create(task_id, version, cluster_info, pool_config, notes)

        new_sub_tasks = TaskNodeModel.get_by_task_id_lite(task_id)
        conflicts = []
        same_node_warnings = []

        if new_sub_tasks:
            for nst in new_sub_tasks:
                conflict_rows = TaskNodeModel.get_running_conflicts(
                    nst['node_id'], nst['device'], task_id)
                for rt in conflict_rows:
                    conflicts.append(
                        f"{nst['device']}@{rt['host']} 正在被任务 "
                        f"「{rt['task_name']}」(ID:{rt['task_id']}) 使用"
                    )

                warning_rows = TaskNodeModel.get_same_node_running(
                    nst['node_id'], task_id, exclude_device=nst['device'])
                for rt in warning_rows:
                    remaining = ''
                    if rt.get('started_at') and rt.get('runtime'):
                        try:
                            started = datetime.strptime(
                                str(rt['started_at'])[:19], '%Y-%m-%d %H:%M:%S')
                            elapsed = (datetime.now() - started).total_seconds()
                            remain_sec = max(0, int(rt['runtime']) - elapsed)
                            remaining = f'，预计剩余 {int(remain_sec/60)}分{int(remain_sec%60)}秒'
                        except Exception:
                            pass
                    same_node_warnings.append(
                        f"节点{rt['host']} 的 {rt['device']} 正在运行任务 "
                        f"「{rt['task_name']}」(ID:{rt['task_id']}){remaining}"
                    )

        if conflicts:
            TaskModel.delete(task_id)
            flash(f'设备冲突，任务已拦截：{"; ".join(conflicts)}', 'danger')
            return redirect(url_for('tasks.task_create_page'))

        if same_node_warnings:
            flash(f'注意：{"; ".join(same_node_warnings)}。任务已提交，请关注是否影响测试结果。', 'warning')

        engine = TaskEngine()
        engine.submit(task_id)

        flash('任务已提交，正在后台执行', 'success')
        return redirect(url_for('tasks.task_detail_page', task_id=task_id))

    except Exception as e:
        flash(f'任务创建失败: {str(e)}', 'danger')
        return redirect(url_for('tasks.task_create_page'))


def _create_task_core(mode, task_name, version, notes, cluster_info, pool_config,
                      scenario_id=None, runtime=0, node_devices=None,
                      sub_tasks_data=None, workspace_id=None, auto_start=True):
    """任务创建核心逻辑，供表单提交和 JSON API 共用。
    
    Args:
        mode: 'simple' 或 'advanced'
        task_name: 任务名称
        version/notes/cluster_info/pool_config: 环境信息
        scenario_id: 场景ID（simple 模式）
        runtime: 运行时长（simple 模式，0=使用场景默认）
        node_devices: {node_id: devices_str}（simple 模式）
        sub_tasks_data: [{scenario_id, node_id, device, ...}]（advanced 模式）
    
    Returns:
        (task_id, conflicts, warnings) 或抛异常
    """
    if mode == 'simple':
        runtime_val = int(runtime) if runtime else 0
        sid = int(scenario_id) if scenario_id else 0

        if not node_devices:
            task_id = TaskModel.create(task_name, sid)
        else:
            for nid, devs in node_devices.items():
                if not devs or not devs.strip():
                    raise ValueError(f'请为节点 {nid} 填写设备路径')

            if runtime_val <= 0 and sid:
                scenario_obj = ScenarioModel.get_by_id(sid)
                runtime_val = scenario_obj['runtime'] if scenario_obj else 60

            scenario_obj = ScenarioModel.get_by_id(sid) if sid else None

            if scenario_obj and is_matrix_scenario(scenario_obj):
                task_id = TaskModel.create(task_name, sid)

                for nid, devices in node_devices.items():
                    TaskModel.add_node(task_id, int(nid), devices)
            else:
                if not scenario_obj:
                    raise ValueError('场景不存在')

                if has_comma_residual(scenario_obj['bs'], scenario_obj['rw'], scenario_obj['iodepth']):
                    logger.warning("场景 %s is_matrix=False 但含逗号残留，触发兜底展开", sid)
                    task_id = TaskModel.create(task_name, sid)

                    for nid, devices in node_devices.items():
                        TaskModel.add_node(task_id, int(nid), devices)
                else:
                    _validate_fio_params(scenario_obj['bs'], scenario_obj['rw'], scenario_obj['iodepth'])
                    task_id = TaskModel.create(task_name, sid)

                    for nid, devices in node_devices.items():
                        TaskModel.add_node(task_id, int(nid), devices)

    elif mode == 'advanced':
        task_id = TaskModel.create(task_name, 0)

        if sub_tasks_data:
            expanded_tasks = []
            for st in sub_tasks_data:
                device_str = st.get('device', '')
                device_list = [d.strip() for d in device_str.split(',') if d.strip()]
                if len(device_list) > 1:
                    # 每个设备独立创建子任务
                    for device in device_list:
                        new_st = dict(st)
                        new_st['device'] = device
                        expanded_tasks.append(new_st)
                else:
                    expanded_tasks.append(st)

            # 高级模式：先收集 node_id→devices 映射创建注册行，再创建执行行
            node_devices_map = OrderedDict()
            for st in expanded_tasks:
                nid = int(st.get('node_id', 0))
                if nid not in node_devices_map:
                    node_devices_map[nid] = set()
                dev = st.get('device', '')
                for d in dev.split(','):
                    d = d.strip()
                    if d:
                        node_devices_map[nid].add(d)

            for nid, dev_set in node_devices_map.items():
                TaskModel.add_node(task_id, nid, ','.join(sorted(dev_set)))

            global_exec_order = 0
            for st in expanded_tasks:
                sid = int(st.get('scenario_id', 0))
                if not sid:
                    sub_bs = st.get('fio_bs', '')
                    sub_rw = st.get('fio_rw', '')
                    sub_iodepth = st.get('fio_iodepth', 0)
                    if not (sub_bs and sub_rw and sub_iodepth):
                        raise ValueError('scenario_id=0 时必须指定 fio_bs, fio_rw, fio_iodepth')
                    _validate_fio_params(sub_bs, sub_rw, sub_iodepth)
                    # 展开逗号分隔的 bs/rw/iodepth 为多个子任务
                    bs_list = [b.strip() for b in str(sub_bs).split(',') if b.strip()]
                    rw_list = [r.strip() for r in str(sub_rw).split(',') if r.strip()]
                    iod_list = [str(i).strip() for i in str(sub_iodepth).split(',') if str(i).strip()]
                    for _bs in bs_list:
                        for _rw in rw_list:
                            for _iod in iod_list:
                                TaskNodeModel.create(
                                    task_id, 0,
                                    int(st['node_id']), st['device'],
                                    exec_order=global_exec_order,
                                    runtime=int(st.get('runtime', 0)),
                                    start_delay=int(st.get('start_delay', 0)),
                                    fio_bs=_bs,
                                    fio_rw=_rw,
                                    fio_iodepth=int(_iod),
                                    time_based=int(st.get('time_based', 1)),
                                    size=st.get('size', ''),
                                    direct=int(st.get('direct', 1)),
                                    numjobs=int(st.get('numjobs', 1)),
                                    rwmixread=int(st.get('rwmixread', 70)),
                                    offset=st.get('offset', ''),
                                )
                                global_exec_order += 1
                    continue

                scenario_obj = ScenarioModel.get_by_id(sid)
                if not scenario_obj:
                    raise ValueError(f'场景不存在 (scenario_id={sid})')

                # 检查子任务数据中是否有逗号分隔的场景参数（优先级高于场景本身的参数）
                st_bs = st.get('fio_bs') or st.get('bs', '')
                st_rw = st.get('fio_rw') or st.get('rw', '')
                st_iodepth = st.get('fio_iodepth') or st.get('iodepth', '')

                # 只有当子任务数据中明确指定了逗号分隔的参数时才展开
                if has_comma_residual(st_bs, st_rw, st_iodepth):
                    # 构建临时场景对象，只展开子任务数据中指定的参数
                    temp_scenario = {
                        'bs': st_bs if st_bs else scenario_obj.get('bs', ''),
                        'rw': st_rw if st_rw else scenario_obj.get('rw', ''),
                        'iodepth': st_iodepth if st_iodepth else scenario_obj.get('iodepth', ''),
                        'rwmixread': scenario_obj.get('rwmixread', 70) or 70,
                    }

                    combos = expand_scenario(temp_scenario)
                    for combo in combos:
                        TaskNodeModel.create(
                            task_id, sid,
                            int(st['node_id']), st['device'],
                            exec_order=global_exec_order,
                            runtime=int(st.get('runtime', 0)),
                            start_delay=int(st.get('start_delay', 0)),
                            fio_bs=combo['bs'],
                            fio_rw=combo['rw'],
                            fio_iodepth=combo['iodepth'],
                            time_based=scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0,
                            size=scenario_obj.get('size') or '',
                            direct=scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1,
                            numjobs=scenario_obj.get('numjobs') or 1,
                            rwmixread=scenario_obj.get('rwmixread') or 70,
                            offset=scenario_obj.get('offset') or '',
                        )
                        global_exec_order += 1
                    continue  # 跳过else分支，避免重复创建
                else:
                    sub_bs = st.get('fio_bs', '')
                    sub_rw = st.get('fio_rw', '')
                    sub_iodepth = st.get('fio_iodepth', 0)
                    sub_rwmixread = st.get('rwmixread')
                    sub_numjobs = st.get('numjobs')
                    sub_size = st.get('size')
                    sub_offset = st.get('offset')
                    sub_direct = st.get('direct')
                    sub_time_based = st.get('time_based')
                    sub_start_delay = st.get('start_delay')

                    if sub_bs and sub_rw and sub_iodepth:
                        _validate_fio_params(sub_bs, sub_rw, sub_iodepth)
                        TaskNodeModel.create(
                            task_id, sid,
                            int(st['node_id']), st['device'],
                            exec_order=global_exec_order,
                            runtime=int(st.get('runtime', 0)),
                            start_delay=int(sub_start_delay or 0),
                            fio_bs=sub_bs,
                            fio_rw=sub_rw,
                            fio_iodepth=int(sub_iodepth),
                            time_based=sub_time_based if sub_time_based is not None else (scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0),
                            size=sub_size or scenario_obj.get('size') or '',
                            direct=sub_direct if sub_direct is not None else (scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1),
                            numjobs=sub_numjobs or scenario_obj.get('numjobs') or 1,
                            rwmixread=sub_rwmixread if sub_rwmixread is not None else (scenario_obj.get('rwmixread') or 70),
                            offset=sub_offset or scenario_obj.get('offset') or '',
                        )
                        global_exec_order += 1
                    elif has_comma_residual(scenario_obj['bs'], scenario_obj['rw'], scenario_obj['iodepth']):
                        logger.warning("场景 %s is_matrix=False 但含逗号残留，触发兜底展开", sid)
                        combos = expand_scenario(scenario_obj)
                        for combo in combos:
                            TaskNodeModel.create(
                                task_id, sid,
                                int(st['node_id']), st['device'],
                                exec_order=global_exec_order,
                                runtime=int(st.get('runtime', 0)),
                                start_delay=int(st.get('start_delay', 0)),
                                fio_bs=combo['bs'],
                                fio_rw=combo['rw'],
                                fio_iodepth=combo['iodepth'],
                                time_based=scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0,
                                size=scenario_obj.get('size') or '',
                                direct=scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1,
                                numjobs=scenario_obj.get('numjobs') or 1,
                                rwmixread=scenario_obj.get('rwmixread') or 70,
                                offset=scenario_obj.get('offset') or '',
                            )
                            global_exec_order += 1
                    else:
                        _validate_fio_params(scenario_obj['bs'], scenario_obj['rw'], scenario_obj['iodepth'])
                        TaskNodeModel.create(
                            task_id, sid,
                            int(st['node_id']), st['device'],
                            exec_order=global_exec_order,
                            runtime=int(st.get('runtime', 0)),
                            start_delay=int(st.get('start_delay', 0)),
                            fio_bs=scenario_obj['bs'],
                            fio_rw=scenario_obj['rw'],
                            fio_iodepth=scenario_obj['iodepth'],
                            time_based=scenario_obj.get('time_based') if scenario_obj.get('time_based') is not None else 0,
                            size=scenario_obj.get('size') or '',
                            direct=scenario_obj.get('direct') if scenario_obj.get('direct') is not None else 1,
                            numjobs=scenario_obj.get('numjobs') or 1,
                            rwmixread=scenario_obj.get('rwmixread') or 70,
                            offset=scenario_obj.get('offset') or '',
                        )
                        global_exec_order += 1
    else:
        raise ValueError(f'无效的模式: {mode}')

    EnvironmentModel.create(task_id, version, cluster_info, pool_config, notes)

    if workspace_id:
        conn = get_db_connection()
        try:
            conn.execute('UPDATE tasks SET workspace_id = %s WHERE id = %s', (workspace_id, task_id))
            conn.commit()
        finally:
            conn.close()

    new_sub_tasks = TaskNodeModel.get_exec_rows_by_task_id(task_id)
    conflicts = []
    same_node_warnings = []

    if new_sub_tasks:
        for nst in new_sub_tasks:
            conflict_rows = TaskNodeModel.get_running_conflicts(
                nst['node_id'], nst['device'], task_id)
            for rt in conflict_rows:
                conflicts.append(
                    f"{nst['device']}@{rt['host']} 正在被任务 "
                    f"「{rt['task_name']}」(ID:{rt['task_id']}) 使用"
                )

            warning_rows = TaskNodeModel.get_same_node_running(
                nst['node_id'], task_id, exclude_device=nst['device'])
            for rt in warning_rows:
                same_node_warnings.append(
                    f"节点{rt['host']} 的 {rt['device']} 正在运行任务 "
                    f"「{rt['task_name']}」(ID:{rt['task_id']})"
                )

    if conflicts:
        TaskModel.delete(task_id)
        return None, conflicts, same_node_warnings

    if auto_start:
        engine = TaskEngine()
        engine.submit(task_id)

    # 同步 task_scenarios：从已创建的 sub_tasks 提取 scenario_id
    _sync_task_scenarios(task_id)

    return task_id, conflicts, same_node_warnings


def _sync_task_scenarios(task_id):
    """从 task_nodes 同步 task_scenarios 关联表"""
    try:
        subtasks = TaskNodeModel.get_by_task_id_lite(task_id)
        for st in subtasks:
            sid = st.get("scenario_id", 0)
            if sid:
                TaskScenarioModel.add(task_id, sid)
        if not subtasks:
            task = TaskModel.get_by_id(task_id)
            if task and task.get("scenario_id"):
                TaskScenarioModel.add(task_id, task["scenario_id"])
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"_sync_task_scenarios(task_id={task_id}) failed: {e}", exc_info=True)


def _create_task_diskbench(task_name, version, notes, cluster_info, pool_config,
                            host_config_ids, test_case_ids,
                            workspace_id=None, auto_start=True):
    """Diskbench 模式创建任务：TestHostConfig × TestCase 正交组合

    参照 Diskbench 的两层配置模型：
    - TestHostConfig: 定义"哪些主机参与测试"
    - TestCase: 定义"测什么"（IO参数+基线阈值）
    - 运行时正交组合：每个用例在所有主机上执行

    执行顺序：按 TestCase 的 exec_order 排序，一个用例在所有主机上跑完再跑下一个用例
    """
    if not host_config_ids:
        raise ValueError('请选择至少一个测试主机配置')
    if not test_case_ids:
        raise ValueError('请选择至少一个测试用例')

    host_configs = []
    for hcid in host_config_ids:
        hc = TestHostConfigModel.get_by_id(int(hcid))
        if not hc:
            raise ValueError(f'测试主机配置 ID={hcid} 不存在')
        host_configs.append(hc)

    test_cases = []
    for tcid in test_case_ids:
        tc = TestCaseModel.get_by_id(int(tcid))
        if not tc:
            raise ValueError(f'测试用例 ID={tcid} 不存在')
        test_cases.append(tc)

    test_cases.sort(key=lambda tc: (tc.get('exec_order', 0) or 0, tc['id']))

    task_id = TaskModel.create(task_name, 0)

    exec_order = 0
    # 按 node_id 聚合设备（去重 + 排序，保持节点出现顺序）
    # 每个设备独立创建子任务，便于查看单盘独立性能
    node_devices_map = OrderedDict()
    for hc in host_configs:
        nid = hc['node_id']
        if nid not in node_devices_map:
            node_devices_map[nid] = set()
        for d in hc['devices'].split(','):
            d = d.strip()
            if d:
                node_devices_map[nid].add(d)

    # 先创建注册行（task_nodes scenario_id=0），再创建执行行
    for nid, dev_set in node_devices_map.items():
        TaskModel.add_node(task_id, nid, ','.join(sorted(dev_set)))

    for tc in test_cases:
        for nid, dev_set in node_devices_map.items():
            for device in sorted(dev_set):
                TaskNodeModel.create(
                    task_id=task_id,
                    scenario_id=0,
                    node_id=nid,
                    device=device,
                    exec_order=exec_order,
                    runtime=int(tc.get('runtime', 60) or 60),
                    fio_bs=tc['bs'],
                    fio_rw=tc['rw'],
                    fio_iodepth=int(tc.get('iodepth', 1) or 1),
                    start_delay=0,
                    time_based=int(tc.get('time_based', 0) or 0),
                    size=tc.get('size') or '',
                    direct=int(tc.get('direct', 1) or 1),
                    numjobs=int(tc.get('numjobs', 1) or 1),
                )
                exec_order += 1

    EnvironmentModel.create(task_id, version, cluster_info, pool_config, notes)

    if workspace_id:
        conn = get_db_connection()
        try:
            conn.execute('UPDATE tasks SET workspace_id = %s WHERE id = %s', (workspace_id, task_id))
            conn.commit()
        finally:
            conn.close()

    # 批量插入 task_test_config（单次连接 + executemany）
    conn = get_db_connection()
    try:
        batch_values = [(task_id, int(hcid), int(tcid)) for hcid in host_config_ids for tcid in test_case_ids]
        conn.executemany('''
            INSERT IGNORE INTO task_test_config (task_id, host_config_id, test_case_id, exec_order)
            VALUES (?, ?, ?, 0)
        ''', batch_values)
        conn.commit()
    finally:
        conn.close()

    new_sub_tasks = TaskNodeModel.get_exec_rows_by_task_id(task_id)
    conflicts = []
    same_node_warnings = []

    if new_sub_tasks:
        for nst in new_sub_tasks:
            conflict_rows = TaskNodeModel.get_running_conflicts(
                nst['node_id'], nst['device'], task_id)
            for rt in conflict_rows:
                conflicts.append(
                    f"{nst['device']}@{rt['host']} 正在被任务 "
                    f"「{rt['task_name']}」(ID:{rt['task_id']}) 使用"
                )

    if conflicts:
        TaskModel.delete(task_id)
        return None, conflicts, same_node_warnings

    if auto_start:
        engine = TaskEngine()
        engine.submit(task_id)

    _sync_task_scenarios(task_id)

    return task_id, conflicts, same_node_warnings


@tasks_bp.route('/api/tasks/create', methods=['POST'], endpoint='api_create_task')
def api_create_task():
    """JSON API：创建并提交任务（供 Vue 前端使用）"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'message': '请求体为空'}), 400

        mode = data.get('mode', 'simple')
        task_name = data.get('task_name', '') or data.get('name', '')
        version = data.get('version', '')
        notes = data.get('notes', '')
        cluster_info = data.get('cluster_info', '')
        pool_config = data.get('pool_config', '')
        workspace_id = data.get('workspace_id')

        if not task_name:
            return jsonify({'success': False, 'message': '请填写任务名称'}), 400

        auto_start = data.get('auto_start', True)

        if mode == 'simple':
            scenario_id = data.get('scenario_id')
            runtime = data.get('runtime', 0)
            node_devices_raw = data.get('node_devices', {})
            node_devices = {str(k): str(v) for k, v in node_devices_raw.items()}

            task_id, conflicts, warnings = _create_task_core(
                mode, task_name, version, notes, cluster_info, pool_config,
                scenario_id=scenario_id, runtime=runtime, node_devices=node_devices,
                workspace_id=workspace_id, auto_start=auto_start,
            )
        elif mode == 'diskbench':
            # Diskbench 模式：TestHostConfig × TestCase 正交组合
            host_config_ids = data.get('host_config_ids', [])
            test_case_ids = data.get('test_case_ids', [])
            task_id, conflicts, warnings = _create_task_diskbench(
                task_name, version, notes, cluster_info, pool_config,
                host_config_ids, test_case_ids,
                workspace_id=workspace_id, auto_start=auto_start,
            )
        elif mode == 'advanced':
            sub_tasks_data = data.get('sub_tasks', [])
            task_id, conflicts, warnings = _create_task_core(
                mode, task_name, version, notes, cluster_info, pool_config,
                sub_tasks_data=sub_tasks_data,
                workspace_id=workspace_id, auto_start=auto_start,
            )
        else:
            return jsonify({'success': False, 'message': f'无效的模式: {mode}'}), 400

        if not task_id:
            return jsonify({'success': False, 'message': '设备冲突：' + '; '.join(conflicts)}), 409

        result = {'success': True, 'task_id': task_id}
        if warnings:
            result['warnings'] = warnings
        return jsonify(result)

    except ValueError as e:
        return jsonify({'success': False, 'message': str(e)}), 400
    except Exception as e:
        return jsonify({'success': False, 'message': f'任务创建失败: {str(e)}'}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/clone_params', methods=['GET'])
def api_clone_params(task_id):
    """获取任务参数用于克隆预填"""
    conn = get_db_connection()
    try:
        task = conn.execute('SELECT * FROM tasks WHERE id = %s', (task_id,)).fetchone()
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404

        sub_tasks = conn.execute('''
            SELECT tn.node_id, COALESCE(nd.device_path, tn.devices) AS device, tn.scenario_id, tn.runtime, tn.exec_order,
                   s.name as scenario_name, n.name as node_name
            FROM task_nodes tn
            LEFT JOIN scenarios s ON s.id = tn.scenario_id
            LEFT JOIN node_devices nd ON tn.device_id = nd.id
            LEFT JOIN nodes n ON n.id = tn.node_id
            WHERE tn.task_id = ? AND tn.scenario_id != 0
            ORDER BY tn.exec_order, tn.id
        ''', (task_id,)).fetchall()

        return jsonify({
            'success': True,
            'task': {
                'name': task['name'] if 'name' in task.keys() else '',
                'runtime': task['runtime'] if 'runtime' in task.keys() else 60,
                'storage_version': task['storage_version'] if 'storage_version' in task.keys() else '',
                'notes': task['notes'] if 'notes' in task.keys() else '',
            },
            'sub_tasks': [dict(st) for st in sub_tasks]
        })
    finally:
        conn.close()


@tasks_bp.route('/api/tasks/<int:task_id>/clone', methods=['POST'], endpoint='api_clone_task')
def api_clone_task(task_id):
    """克隆任务：复制场景、节点、设备配置，可选择性自动启动"""
    data = request.get_json() or {}
    auto_start = data.get('auto_start', True)
    conn = get_db_connection()
    try:
        task = conn.execute('SELECT * FROM tasks WHERE id = %s', (task_id,)).fetchone()
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404

        new_name = data.get('task_name', f'{task["name"]}_clone')
        cursor = conn.execute(
            'INSERT INTO tasks (name, scenario_id, status, created_at, workspace_id) VALUES (?, ?, ?, ?, ?)',
            (new_name, task['scenario_id'], 'pending',
             datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
             data.get('workspace_id', task['workspace_id'] if 'workspace_id' in task.keys() else None)))
        new_task_id = cursor.lastrowid

        # 克隆注册行：scenario_id=0 且 fio_bs 为空（排除执行行）
        # 执行行也有 scenario_id=0 但 fio_bs 非空（矩阵模式），不能复制
        task_nodes = conn.execute(
            'SELECT node_id, devices FROM task_nodes WHERE task_id = ? AND scenario_id = 0 '
            'AND (fio_bs IS NULL OR fio_bs = "")',
            (task_id,)).fetchall()
        for tn in task_nodes:
            conn.execute('INSERT INTO task_nodes (task_id, node_id, devices) VALUES (%s, %s, %s)',
                         (new_task_id, tn['node_id'], tn['devices']))

        # 延迟展开：克隆时只复制注册行（scenario_id=0），不复制执行行
        # 执行行延迟到任务启动时由 orchestrator 从 注册行×场景×设备 展开
        # 同步 task_scenarios：从源任务的关联表复制（不依赖执行行）
        TaskScenarioModel.remove_by_task_id(new_task_id)
        source_scenarios = TaskScenarioModel.get_by_task_id(task_id)
        for ts in source_scenarios:
            TaskScenarioModel.add(new_task_id, ts['scenario_id'])

        conn.commit()

        if auto_start:
            engine = TaskEngine()
            engine.submit(new_task_id)

        return jsonify({
            'success': True,
            'task_id': new_task_id,
            'auto_start': auto_start,
            'message': f'已克隆任务 {new_task_id}' + ('，已自动启动' if auto_start else '，未启动')
        })
    except Exception as e:
        conn.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        conn.close()
