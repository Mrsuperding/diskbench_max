# -*- coding: utf-8 -*-
"""任务节点管理路由（增删改查）"""
from flask import jsonify, request
from models import TaskModel, NodeModel, TaskNodeModel, ScenarioModel
from models.task_scenario import TaskScenarioModel
from services.analytics.scenario_expander import expand_scenario
from . import tasks_bp


@tasks_bp.route('/api/tasks/<int:task_id>/nodes', endpoint='api_task_nodes_list')
def api_task_nodes_list(task_id):
    try:
        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404

        nodes = TaskModel.get_registered_nodes(task_id)
        all_nodes = NodeModel.get_all()

        return jsonify({
            'success': True,
            'nodes': nodes,
            'available_nodes': [{'id': n['id'], 'name': n.get('name', ''), 'host': n.get('host', '')} for n in all_nodes],
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/nodes', methods=['POST'], endpoint='api_task_nodes_add')
def api_task_nodes_add(task_id):
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': '请求体为空'}), 400

    node_id = data.get('node_id')
    devices = data.get('devices', '')

    if not node_id:
        return jsonify({'success': False, 'message': 'node_id 为必填'}), 400
    if not devices or not devices.strip():
        return jsonify({'success': False, 'message': '设备路径为必填'}), 400

    try:
        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404
        if task['status'] in ('running', 'checking'):
            return jsonify({'success': False, 'message': '任务运行中，不可修改节点'}), 409

        existing = TaskNodeModel.exists(task_id, int(node_id))
        if existing:
            return jsonify({'success': False, 'message': '该节点已添加到任务中'}), 409

        TaskModel.add_node(task_id, int(node_id), devices.strip())

        # 延迟展开策略：检查是否已有执行行
        # 无执行行 → 延迟到任务启动时由 orchestrator 统一展开
        exec_rows = TaskNodeModel.get_exec_rows_by_task_id(task_id)
        if not exec_rows:
            return jsonify({'success': True, 'message': '节点已添加', 'expanded_count': 0})

        # 有执行行 → 任务已运行过，需立即展开新节点的执行行
        task_scenario_list = TaskScenarioModel.get_by_task_id(task_id)
        scenario_ids = [ts['scenario_id'] for ts in task_scenario_list]
        if not scenario_ids:
            task = TaskModel.get_by_id(task_id)
            sid = task.get('scenario_id', 0) if task else 0
            if sid:
                scenario_ids = [sid]

        # 预加载所有场景到内存
        scenario_cache = {}
        for sid in scenario_ids:
            if sid not in scenario_cache:
                scenario_cache[sid] = ScenarioModel.get_by_id(sid)

        device_list = [d.strip() for d in devices.strip().split(',') if d.strip()]
        rows = []
        for sid in scenario_ids:
            scenario_obj = scenario_cache.get(sid)
            if not scenario_obj:
                continue
            combos = expand_scenario(scenario_obj)
            for device in device_list:
                for combo in combos:
                    rows.append({
                        'task_id': task_id,
                        'scenario_id': sid,
                        'node_id': int(node_id),
                        'device': device,
                        'exec_order': combo['exec_order'],
                        'runtime': scenario_obj.get('runtime', 60) or 60,
                        'fio_bs': combo['bs'],
                        'fio_rw': combo['rw'],
                        'fio_iodepth': combo['iodepth'],
                        'numjobs': scenario_obj.get('numjobs', 1) or 1,
                        'rwmixread': scenario_obj.get('rwmixread', 70) or 70,
                        'size': scenario_obj.get('size', ''),
                        'offset': scenario_obj.get('offset', ''),
                        'direct': scenario_obj.get('direct', 1),
                        'time_based': scenario_obj.get('time_based', 1),
                        'extra_opts': scenario_obj.get('extra_opts', ''),
                        'start_delay': scenario_obj.get('ramp_time', 0) or 0,
                    })

        TaskNodeModel.bulk_create(rows)
        expanded_count = len(rows)

        return jsonify({'success': True, 'message': '节点已添加', 'expanded_count': expanded_count})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/nodes/<int:task_node_id>',
                methods=['PATCH'], endpoint='api_task_nodes_update')
def api_task_nodes_update(task_id, task_node_id):
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': '请求体为空'}), 400

    devices = data.get('devices', '').strip()
    if not devices:
        return jsonify({'success': False, 'message': '设备路径不能为空'}), 400

    try:
        # 检查任务状态——运行中不允许修改
        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404
        if task['status'] in ('running', 'checking'):
            return jsonify({'success': False, 'message': '任务运行中，不可修改设备'}), 409

        row = TaskNodeModel.get_by_id(task_node_id, task_id)
        if not row:
            return jsonify({'success': False, 'message': '任务节点不存在'}), 404

        old_devices_str = row.get('devices', '')
        old_device_list = [d.strip() for d in old_devices_str.split(',') if d.strip()]
        new_device_list = [d.strip() for d in devices.split(',') if d.strip()]

        # 更新注册行的 devices 字段
        TaskNodeModel.update_devices(task_node_id, devices)

        node_id = row['node_id']

        # 延迟展开策略：pending 状态且无已运行执行行 → 只更新注册行，不重建执行行
        # 执行行将在任务启动时由 orchestrator 统一展开
        exec_rows = TaskNodeModel.get_exec_rows_by_task_id(task_id)
        node_exec_rows = [st for st in exec_rows if st['node_id'] == node_id]

        if not node_exec_rows:
            # 无执行行 → 延迟展开模式，只更新注册行即可
            return jsonify({'success': True, 'message': '设备已更新'})

        # 有执行行 → 任务已运行过，需同步重建（保留数据迁移逻辑）
        # 从执行行中提取实际设备（通过 device_id 解析后的 device_path）
        exec_device_set = set()
        for st in node_exec_rows:
            dev = st.get('device', '') or st.get('devices', '') or ''
            if dev:
                exec_device_set.add(dev)
        devices_changed = exec_device_set != set(new_device_list)

        if devices_changed:
            # 收集场景组合：从现有执行行提取
            scenario_combos = []
            seen = set()
            for st in node_exec_rows:
                key = (st.get('scenario_id'), st.get('fio_bs'), st.get('fio_rw'), st.get('fio_iodepth'))
                if key not in seen:
                    seen.add(key)
                    scenario_combos.append({
                        'scenario_id': st.get('scenario_id'),
                        'fio_bs': st['fio_bs'],
                        'fio_rw': st['fio_rw'],
                        'fio_iodepth': st.get('fio_iodepth'),
                        'runtime': st.get('runtime', 0) or 0,
                        'exec_order': st.get('exec_order', 0) or 0,
                        'numjobs': st.get('numjobs', 1) or 1,
                        'rwmixread': st.get('rwmixread', 70) or 70,
                        'size': st.get('size', ''),
                        'offset': st.get('offset', ''),
                        'direct': st.get('direct', 1),
                        'time_based': st.get('time_based', 1),
                        'extra_opts': st.get('extra_opts', ''),
                        'start_delay': st.get('start_delay', 0) or 0,
                    })

            # 批量删除旧执行行 + 批量创建新执行行（替代逐行操作）
            from models.database import get_db_connection as _get_conn
            _conn = _get_conn()
            try:
                # 批量删除 latency_samples + task_nodes
                for st in node_exec_rows:
                    _conn.execute('DELETE FROM latency_samples WHERE sub_task_id IN '
                                  '(SELECT old_sub_task_id FROM task_nodes WHERE id=%s)', (st['id'],))
                    _conn.execute('DELETE FROM latency_samples WHERE task_node_id=%s', (st['id'],))
                _conn.executemany('DELETE FROM task_nodes WHERE id=%s',
                                  [(st['id'],) for st in node_exec_rows])

                # 批量创建新执行行
                new_rows = []
                for device in new_device_list:
                    for combo in scenario_combos:
                        new_rows.append({
                            'task_id': task_id,
                            'scenario_id': combo['scenario_id'],
                            'node_id': node_id,
                            'device': device,
                            'exec_order': combo['exec_order'],
                            'runtime': int(combo['runtime']),
                            'fio_bs': combo['fio_bs'],
                            'fio_rw': combo['fio_rw'],
                            'fio_iodepth': combo['fio_iodepth'],
                            'numjobs': combo['numjobs'],
                            'rwmixread': combo['rwmixread'],
                            'size': combo['size'],
                            'offset': combo['offset'],
                            'direct': combo['direct'],
                            'time_based': combo['time_based'],
                            'extra_opts': combo['extra_opts'],
                            'start_delay': combo['start_delay'],
                        })
                if new_rows:
                    # 使用 bulk_create 批量插入（单连接单事务）
                    _conn.close()
                    TaskNodeModel.bulk_create(new_rows)
                else:
                    _conn.commit()
            except Exception:
                _conn.rollback()
                raise
            finally:
                try:
                    _conn.close()
                except Exception:
                    pass

        return jsonify({'success': True, 'message': '设备已更新'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/nodes/<int:task_node_id>',
                methods=['DELETE'], endpoint='api_task_nodes_delete')
def api_task_nodes_delete(task_id, task_node_id):
    try:
        row = TaskNodeModel.get_by_id(task_node_id, task_id)
        if not row:
            return jsonify({'success': False, 'message': '任务节点不存在'}), 404

        status = TaskModel.get_status_by_id(task_id)
        if status and status in ('running', 'checking'):
            return jsonify({'success': False, 'message': '任务运行中，不可删除节点'}), 409

        node_id = row['node_id']
        # 删除注册行（scenario_id=0 的行）
        TaskNodeModel.delete(task_node_id)

        # 同步删除该节点的展开执行行（scenario_id!=0 的行）
        # 执行行由 orchestrator 在任务启动时创建，删除节点时需一并清理
        TaskNodeModel.abandon_by_task_id_and_node_id(task_id, node_id, exclude_id=task_node_id)

        return jsonify({'success': True, 'message': '节点已删除'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
