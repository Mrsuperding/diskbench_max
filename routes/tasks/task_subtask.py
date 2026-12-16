import time
# -*- coding: utf-8 -*-
"""子任务操作路由（重试、复跑）"""
import threading
from flask import jsonify, request
import re
from models import TaskModel, TaskNodeModel, ScenarioModel
from models.task_scenario import TaskScenarioModel
from models.task_node import TaskNodeModel
from models.database import get_db_connection
from services import TaskEngine
from services.analytics.scenario_expander import (
    is_matrix_scenario, expand_scenario, has_comma_residual,
)
from . import tasks_bp


@tasks_bp.route('/api/tasks/<int:task_id>/retry_failed', methods=['POST'], endpoint='api_retry_failed')
def api_retry_failed(task_id):
    try:
        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'error': f'Task {task_id} not found'}), 404

        failed_subs = TaskNodeModel.get_by_task_id_and_statuses(
            task_id, ['failed', 'collect_failed', 'cancelled', 'pending'],
        )

        if not failed_subs:
            return jsonify({'error': 'No failed subtasks to retry'}), 400

        existing_retry = TaskModel.get_by_parent_task_id(task_id, ['pending', 'running'])
        if existing_retry:
            return jsonify({
                'error': f'Retry task {existing_retry["id"]} already in progress'
            }), 409

        retry_name = f'{task["name"]}_retry'
        new_task_id = TaskModel.create(retry_name, task['scenario_id'])
        TaskModel.update_parent_task_id(new_task_id, task_id)

        retried_count = 0
        for i, fs in enumerate(failed_subs):
            fio_bs = fs.get('fio_bs', '')
            fio_rw = fs.get('fio_rw', '')
            fio_iodepth = fs.get('fio_iodepth', '')

            if has_comma_residual(fio_bs, fio_rw, fio_iodepth):
                residual_scenario = {'bs': fio_bs, 'rw': fio_rw, 'iodepth': fio_iodepth}
                combos = expand_scenario(residual_scenario)
                for j, combo in enumerate(combos):
                    TaskNodeModel.create(
                        new_task_id, int(fs['scenario_id']),
                        int(fs['node_id']), fs['device'],
                        exec_order=i + j, runtime=fs.get('runtime', 0) or 0,
                        fio_bs=combo['bs'], fio_rw=combo['rw'], fio_iodepth=combo['iodepth'],
                        numjobs=fs.get('numjobs', 1) or 1,
                        rwmixread=fs.get('rwmixread', 70) or 70,
                        size=fs.get('size', ''),
                        offset=fs.get('offset', ''),
                        direct=fs.get('direct', 1),
                        time_based=fs.get('time_based', 1),
                        extra_opts=fs.get('extra_opts', ''),
                        start_delay=fs.get('start_delay', 0) or 0,
                    )
                retried_count += len(combos)
            else:
                TaskNodeModel.create(
                    new_task_id, int(fs['scenario_id']),
                    int(fs['node_id']), fs['device'],
                    exec_order=i, runtime=fs.get('runtime', 0) or 0,
                    start_delay=fs.get('start_delay', 0) or 0,
                    fio_bs=fio_bs, fio_rw=fio_rw, fio_iodepth=fio_iodepth,
                    numjobs=fs.get('numjobs', 1) or 1,
                    rwmixread=fs.get('rwmixread', 70) or 70,
                    size=fs.get('size', ''),
                    offset=fs.get('offset', ''),
                    direct=fs.get('direct', 1),
                    time_based=fs.get('time_based', 1),
                    extra_opts=fs.get('extra_opts', ''),
                )
                retried_count += 1

        engine = TaskEngine()
        engine.submit(new_task_id)

        return jsonify({
            'success': True,
            'new_task_id': new_task_id,
            'source_task_id': task_id,
            'retried_subtask_count': retried_count,
            'message': f'Created retry task {new_task_id} with {retried_count} subtasks'
        })

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/subtasks/<int:sub_task_id>/rerun',
                methods=['POST'], endpoint='api_rerun_subtask')
def api_rerun_subtask(task_id, sub_task_id):
    try:
        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'})

        if task['status'] in ('running', 'checking', 'pending'):
            return jsonify({'success': False, 'message': '任务正在运行中，无法复跑子任务'})

        sub_tasks = TaskNodeModel.get_by_task_id_lite(task_id)
        target_st = None
        for st in sub_tasks:
            if st['id'] == sub_task_id:
                target_st = st
                break

        if not target_st:
            return jsonify({'success': False, 'message': '子任务不存在'})

        TaskNodeModel.rerun_cleanup(task_id, sub_task_id, target_st['device'])
        TaskNodeModel.update_status(sub_task_id, 'pending')
        conn = get_db_connection()
        try:
            conn.execute("UPDATE tasks SET progress_log = '' WHERE id = %s", (task_id,))
            conn.commit()
        finally:
            conn.close()
        TaskModel.update_status(task_id, 'running')

        def run_rerun():
            engine = TaskEngine()
            engine._rerun_single_subtask(task_id, sub_task_id)

        t = threading.Thread(target=run_rerun, daemon=True)
        t.start()

        return jsonify({'success': True, 'message': '子任务已提交复跑'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@tasks_bp.route('/api/tasks/<int:task_id>/subtasks/batch_rerun',
                methods=['POST'], endpoint='api_batch_rerun_subtasks')
def api_batch_rerun_subtasks(task_id):
    data = request.get_json()
    sub_task_ids = data.get('ids', [])
    if not sub_task_ids:
        return jsonify({'success': False, 'message': '未选择子任务'})

    try:
        all_sub_tasks = TaskNodeModel.get_by_task_id_lite(task_id)
        id_to_device = {st['id']: st.get('device', '') for st in all_sub_tasks}
        for st_id in sub_task_ids:
            device = id_to_device.get(st_id, '')
            TaskNodeModel.rerun_cleanup(task_id, st_id, device)
            TaskNodeModel.update_status(st_id, 'pending')

        conn = get_db_connection()
        try:
            conn.execute("UPDATE tasks SET progress_log = '' WHERE id = %s", (task_id,))
            conn.commit()
        finally:
            conn.close()

        engine = TaskEngine()

        def run_batch():
            for st_id in sub_task_ids:
                try:
                    engine._rerun_single_subtask(task_id, st_id)
                except Exception as e:
                    print(f'[BatchRerun] 子任务 {st_id} 复跑失败: {e}')
        t = threading.Thread(target=run_batch)
        t.daemon = True
        t.start()
        return jsonify({'success': True, 'message': f'已提交 {len(sub_task_ids)} 个子任务复跑'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@tasks_bp.route('/api/tasks/<int:task_id>/start', methods=['POST'], endpoint='api_start_task')
def api_start_task(task_id):
    try:
        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'}), 404

        if task['status'] not in ('pending', 'failed', 'cancelled', 'completed', 'timeout', 'partial_failed'):
            return jsonify({'success': False, 'message': f'任务状态为 {task["status"]}，不可启动'}), 409

        sub_tasks = TaskNodeModel.get_by_task_id_lite(task_id)
        # 过滤掉注册行（scenario_id=0 且无 fio_bs），只保留执行行。
        # 【修复】矩阵模式（advanced）执行行是 scenario_id=0 + fio_bs 非空
        # （_create_io_task 创建），此前只判 scenario_id != 0 会把矩阵执行行
        # 全部滤掉 → 误报"没有子任务，请先在IO用例tab添加场景"。
        # 与 orchestrator._execute 的判定（scenario_id != 0 OR fio_bs 非空）对齐。
        exec_sub_tasks = [st for st in sub_tasks
                          if st.get('scenario_id', 0) != 0 or st.get('fio_bs', '')]
        if not exec_sub_tasks:
            # 无执行行 → 检查是否有注册行 + 已绑定场景（延迟展开模式）
            task_nodes = TaskNodeModel.get_by_task_id(task_id)
            if not task_nodes:
                return jsonify({'success': False, 'message': '任务没有子任务，请先添加测试节点和IO用例'}), 400
            # 有注册行，检查是否有场景
            from models.task_scenario import TaskScenarioModel
            task_scenario_list = TaskScenarioModel.get_by_task_id(task_id)
            if not task_scenario_list:
                task = TaskModel.get_by_id(task_id)
                sid = task.get('scenario_id', 0) if task else 0
                if not sid:
                    return jsonify({'success': False, 'message': '任务没有子任务，请先在IO用例tab添加场景'}), 400
            # 有注册行 + 有场景 → 允许启动，orchestrator 会延迟展开执行行

        TaskModel.update_status(task_id, 'pending')
        for st in exec_sub_tasks:
            if st['status'] in ('failed', 'cancelled', 'collect_failed'):
                TaskNodeModel.update_status(st['id'], 'pending')

        engine = TaskEngine()
        engine.submit(task_id)

        return jsonify({'success': True, 'message': f'任务 {task_id} 已启动'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/subtasks', methods=['POST'], endpoint='api_add_subtask')
def api_add_subtask(task_id):
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': '请求体为空'}), 400

    try:
        status = TaskModel.get_status_by_id(task_id)
        if not status:
            return jsonify({'success': False, 'message': '任务不存在'}), 404

        if status in ('running', 'checking'):
            return jsonify({'success': False, 'message': '任务运行中，不可添加子任务'}), 409

        scenario_id = data.get('scenario_id')
        node_id = data.get('node_id')
        device = data.get('device', '')
        runtime = data.get('runtime', 60)
        exec_order = data.get('exec_order', 0)
        fio_bs = data.get('fio_bs', '')
        fio_rw = data.get('fio_rw', '')
        fio_iodepth = data.get('fio_iodepth', '')

        if not scenario_id or not node_id or not device:
            return jsonify({'success': False, 'message': 'scenario_id、node_id、device 为必填'}), 400

        # 检查该场景是否已添加到任务（防止重复添加）
        # saveScenarioEdit 流程会先删旧 sub_task 再创建新的，此时 task_scenarios 中
        # 仍有该 scenario_id，所以需要 skip_duplicate_check 参数跳过此检查
        skip_dup = data.get('skip_duplicate_check', False)
        if not skip_dup:
            existing = TaskScenarioModel.get_by_task_id(task_id)
            if any(ts['scenario_id'] == int(scenario_id) for ts in existing):
                return jsonify({'success': False, 'message': '该场景已添加，不可重复添加'}), 409

        # 设备路径格式校验：必须以 /dev/ 开头
        _dev_pattern = re.compile(r'^/dev/\w+$')
        _devs = [d.strip() for d in device.split(',') if d.strip()]
        _invalid = [d for d in _devs if not _dev_pattern.match(d)]
        if _invalid:
            return jsonify({'success': False, 'message': f'设备路径格式错误: {", ".join(_invalid)}，应以 /dev/ 开头（如 /dev/sdb、/dev/vda）'}), 400

        scenario_obj = ScenarioModel.get_by_id(int(scenario_id))

        # 从请求数据提取 IO 模型参数
        # 注意：direct/time_based 是 0/1 整数，必须用 is None 区分"用户传了0"和"未传值"
        # 用 if not 会导致 0 被当作 falsy 覆盖为场景默认值（Bug: 取消勾选time_based后回显仍被勾选）
        numjobs = data.get('numjobs') or 0
        rwmixread = data.get('rwmixread') or 0
        size = data.get('size') or ''
        offset = data.get('offset') or ''
        direct = data.get('direct') if data.get('direct') is not None else None
        time_based = data.get('time_based') if data.get('time_based') is not None else None
        extra_opts = data.get('extra_opts') or ''
        start_delay = data.get('start_delay') or 0

        # 从场景对象补充缺失的 IO 模型参数
        if scenario_obj:
            if not fio_bs:
                fio_bs = scenario_obj.get('bs', '')
            if not fio_rw:
                fio_rw = scenario_obj.get('rw', '')
            if not fio_iodepth:
                fio_iodepth = scenario_obj.get('iodepth', 1)
            if not numjobs:
                numjobs = scenario_obj.get('numjobs', 1)
            if not rwmixread:
                rwmixread = scenario_obj.get('rwmixread', 70)
            if not size:
                size = scenario_obj.get('size', '')
            if not offset:
                offset = scenario_obj.get('offset', '')
            if direct is None:
                direct = scenario_obj.get('direct', 1)
            if time_based is None:
                time_based = scenario_obj.get('time_based', 1)
            if not extra_opts:
                extra_opts = scenario_obj.get('extra_opts', '')
            if not start_delay:
                start_delay = scenario_obj.get('ramp_time', 0)

        # Bug 46 fix: 请求已指定参数时，跳过场景矩阵展开（避免双重展开）
        # 前端 saveScenarioEdit 传单值参数时走 comma-residual 或单值路径
        request_has_params = bool(fio_bs or fio_rw or fio_iodepth)
        if scenario_obj and is_matrix_scenario(scenario_obj) and not request_has_params:
            combos = expand_scenario(scenario_obj)
            base_order = exec_order if exec_order else TaskNodeModel.get_max_exec_order(task_id)
            rows = []
            for i, combo in enumerate(combos):
                rows.append({
                    'task_id': task_id, 'scenario_id': int(scenario_id), 'node_id': int(node_id),
                    'device': device, 'exec_order': base_order + i, 'runtime': int(runtime),
                    'fio_bs': combo['bs'], 'fio_rw': combo['rw'], 'fio_iodepth': combo['iodepth'],
                    'numjobs': numjobs, 'rwmixread': rwmixread, 'size': size, 'offset': offset,
                    'direct': direct, 'time_based': time_based, 'extra_opts': extra_opts,
                    'start_delay': start_delay,
                })
            sub_task_ids = TaskNodeModel.bulk_create(rows)
            TaskScenarioModel.add(task_id, int(scenario_id))
            return jsonify({
                'success': True,
                'sub_task_id': sub_task_ids[0] if sub_task_ids else None,
                'sub_task_ids': sub_task_ids,
                'expanded': True,
                'io_model_count': len(combos),
                'message': f'矩阵场景展开为{len(combos)}个子任务',
            })

        if has_comma_residual(fio_bs, fio_rw, fio_iodepth):
            residual_scenario = {'bs': fio_bs, 'rw': fio_rw, 'iodepth': fio_iodepth}
            combos = expand_scenario(residual_scenario)
            base_order = exec_order if exec_order else TaskNodeModel.get_max_exec_order(task_id)
            rows = []
            for i, combo in enumerate(combos):
                rows.append({
                    'task_id': task_id, 'scenario_id': int(scenario_id), 'node_id': int(node_id),
                    'device': device, 'exec_order': base_order + i, 'runtime': int(runtime),
                    'fio_bs': combo['bs'], 'fio_rw': combo['rw'], 'fio_iodepth': combo['iodepth'],
                    'numjobs': numjobs, 'rwmixread': rwmixread, 'size': size, 'offset': offset,
                    'direct': direct, 'time_based': time_based, 'extra_opts': extra_opts,
                    'start_delay': start_delay,
                })
            sub_task_ids = TaskNodeModel.bulk_create(rows)
            TaskScenarioModel.add(task_id, int(scenario_id))
            return jsonify({
                'success': True,
                'sub_task_id': sub_task_ids[0] if sub_task_ids else None,
                'sub_task_ids': sub_task_ids,
                'expanded': True,
                'io_model_count': len(combos),
                'message': f'逗号残留值展开为{len(combos)}个子任务',
            })

        if not exec_order:
            exec_order = TaskNodeModel.get_max_exec_order(task_id)

        new_id = TaskNodeModel.create(
            task_id, int(scenario_id), int(node_id), device,
            exec_order=exec_order, runtime=int(runtime),
            fio_bs=fio_bs, fio_rw=fio_rw, fio_iodepth=fio_iodepth,
            numjobs=numjobs, rwmixread=rwmixread, size=size, offset=offset,
            direct=direct, time_based=time_based, extra_opts=extra_opts,
            start_delay=start_delay,
        )

        TaskScenarioModel.add(task_id, int(scenario_id))

        return jsonify({
            'success': True,
            'sub_task_id': new_id,
            'sub_task_ids': [new_id],
            'expanded': False,
            'message': '子任务已创建',
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/subtasks/<int:sub_task_id>',
                methods=['DELETE'], endpoint='api_delete_subtask')
def api_delete_subtask(task_id, sub_task_id):
    try:
        status = TaskNodeModel.get_status_by_id(sub_task_id, task_id)
        if not status:
            return jsonify({'success': False, 'message': '子任务不存在'}), 404

        if status in ('running', 'checking'):
            # Bug 5 修复：运行中的子任务先尝试停止 FIO 进程，再标记为 cancelled 后删除
            sub_task = TaskNodeModel.get_by_id(sub_task_id)
            if sub_task:
                try:
                    ssh = TaskEngine._build_ssh(sub_task)
                    task_dir = f'/tmp/fio_platform/task_{task_id}'
                    ssh.exec_command(f'pkill -15 -f "{task_dir}/subtask_{sub_task_id}" || true', timeout=10)
                    time.sleep(2)
                    ssh.close()
                except Exception:
                    pass  # SSH 失败不影响删除
            # 标记为 cancelled
            TaskNodeModel.update_status(sub_task_id, 'cancelled')

        if status not in ('pending', 'failed', 'cancelled', 'running', 'checking'):
            return jsonify({'success': False, 'message': f'子任务状态为 {status}，不可删除'}), 409

        TaskNodeModel.delete_by_id(sub_task_id)

        return jsonify({'success': True, 'message': '子任务已删除'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/subtasks/reorder', methods=['POST'])
def api_reorder_subtasks(task_id):
    """批量更新子任务 exec_order（场景上移/下移专用）

    请求体: {"updates": [{"sub_task_id": 123, "exec_order": 10}, ...]}
    单次请求完成所有 exec_order 更新，替代前端 N 次串行 PATCH。
    """
    data = request.get_json()
    if not data or 'updates' not in data:
        return jsonify({'success': False, 'message': '缺少 updates 字段'}), 400

    updates = data['updates']
    if not isinstance(updates, list) or not updates:
        return jsonify({'success': False, 'message': 'updates 必须为非空数组'}), 400

    try:
        conn = get_db_connection()
        try:
            for item in updates:
                stid = item.get('sub_task_id')
                eo = item.get('exec_order')
                if stid is None or eo is None:
                    continue
                conn.execute(
                    'UPDATE task_nodes SET exec_order=%s WHERE id=%s AND task_id=%s',
                    (eo, stid, task_id)
                )
            conn.commit()
        finally:
            conn.close()

        return jsonify({'success': True, 'updated_count': len(updates)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/scenarios/reorder', methods=['POST'])
def api_reorder_scenarios(task_id):
    """批量更新场景 exec_order（场景上移/下移专用）

    请求体: {"updates": [{"scenario_id": 123, "exec_order": 10}, ...]}
    """
    data = request.get_json()
    if not data or 'updates' not in data:
        return jsonify({'success': False, 'message': '缺少 updates 字段'}), 400

    updates = data['updates']
    if not isinstance(updates, list) or not updates:
        return jsonify({'success': False, 'message': 'updates 必须为非空数组'}), 400

    try:
        conn = get_db_connection()
        try:
            for item in updates:
                sid = item.get('scenario_id')
                eo = item.get('exec_order')
                if sid is None or eo is None:
                    continue
                conn.execute(
                    'UPDATE task_scenarios SET exec_order=%s WHERE task_id=%s AND scenario_id=%s',
                    (eo, task_id, sid)
                )
            conn.commit()
        finally:
            conn.close()

        return jsonify({'success': True, 'updated_count': len(updates)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/subtasks/<int:sub_task_id>',
                methods=['PATCH'], endpoint='api_update_subtask')
def api_update_subtask(task_id, sub_task_id):
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': '请求体为空'}), 400

    try:
        status = TaskNodeModel.get_status_by_id(sub_task_id, task_id)
        if not status:
            return jsonify({'success': False, 'message': '子任务不存在'}), 404

        allowed_any_status = {'exec_order'}
        allowed_fio_only = {'fio_bs', 'fio_rw', 'fio_iodepth', 'runtime', 'device',
                            'numjobs', 'size', 'offset', 'direct', 'time_based',
                            'rwmixread', 'extra_opts', 'start_delay'}

        updates = {}
        for k, v in data.items():
            if k in allowed_any_status:
                # exec_order 禁止在 running/checking 状态下修改
                if status in ('running', 'checking'):
                    return jsonify({'success': False, 'message': '任务运行中，不可调整场景顺序'}), 409
                updates[k] = v
            elif k in allowed_fio_only:
                if status not in ('pending', 'failed', 'cancelled'):
                    return jsonify({'success': False, 'message': f'子任务状态为 {status}，FIO参数不可编辑'}), 409
                updates[k] = v

        if not updates:
            return jsonify({'success': False, 'message': '无可更新字段'}), 400

        # 设备路径格式校验：必须以 /dev/ 开头
        if 'device' in updates:
            _dev_pattern = re.compile(r'^/dev/\w+$')
            _devs = [d.strip() for d in updates['device'].split(',') if d.strip()]
            _invalid = [d for d in _devs if not _dev_pattern.match(d)]
            if _invalid:
                return jsonify({'success': False, 'message': f'设备路径格式错误: {", ".join(_invalid)}，应以 /dev/ 开头（如 /dev/sdb、/dev/vda）'}), 400

        TaskNodeModel.update_fields(sub_task_id, **updates)

        return jsonify({'success': True, 'updated': list(updates.keys())})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/scenarios', methods=['GET'], endpoint='api_get_task_scenarios')
def api_get_task_scenarios(task_id):
    """获取任务关联的IO用例（场景）列表"""
    try:
        scenarios = TaskScenarioModel.get_by_task_id(task_id)
        return jsonify({'success': True, 'scenarios': scenarios})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/scenarios/<int:scenario_id>',
                methods=['PUT'], endpoint='api_update_task_scenario')
def api_update_task_scenario(task_id, scenario_id):
    """更新任务的场景参数（方案B：就地更新 + 必要时重建）

    IO 参数归 scenarios 表管，task_nodes 只存 scenario_id 引用 + 矩阵展开后的单值。

    策略：
    - 如果新参数不影响矩阵展开维度（如只改 runtime/numjobs/rwmixread），
      则就地 UPDATE scenarios + 清除 task_nodes 覆盖值，零删除零重建。
    - 如果新参数改变了矩阵展开维度（bs/rw/iodepth 的值数量变了），
      则旧展开行标记为 abandoned 保留性能数据，同时重新展开创建新行。
    """
    from models.scenario import ScenarioModel
    from services.analytics.scenario_expander import (
        is_matrix_scenario, expand_scenario, get_combo_count,
    )
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': '请求体为空'}), 400

    try:
        status = TaskModel.get_status_by_id(task_id)
        if status in ('running', 'checking'):
            return jsonify({'success': False, 'message': '任务运行中，不可修改场景参数'}), 409

        scenario = ScenarioModel.get_by_id(scenario_id)
        if not scenario:
            return jsonify({'success': False, 'message': '场景不存在'}), 404

        old_combo_count = get_combo_count(scenario)

        merged = dict(scenario)
        merged.update({k: v for k, v in data.items() if v is not None and v != ''})

        new_combo_count = get_combo_count(merged)

        ScenarioModel.update_io_params(scenario_id, **data)

        # 检查现有子任务数量是否匹配 combo_count
        existing_rows = TaskNodeModel.get_by_task_id_lite(task_id)
        existing_count = len([r for r in existing_rows if r.get('scenario_id') == scenario_id])

        # 延迟展开模式：无执行行 → 只更新场景参数，不重建执行行
        if existing_count == 0:
            task_status = TaskModel.get_status_by_id(task_id)
            if task_status in ('completed', 'failed', 'cancelled', 'stopped', 'partial_failed', 'timeout', 'collect_failed'):
                TaskModel.update_status(task_id, 'pending')
            return jsonify({
                'success': True,
                'message': '场景参数已更新（延迟展开模式，执行行将在启动时生成）',
                'rebuild': False,
            })

        if new_combo_count == old_combo_count and existing_count == new_combo_count:
            # 展开维度未变：就地更新，清除覆盖值 + 重置执行行状态
            TaskNodeModel.clear_scenario_override(task_id, scenario_id)
            # 同步 scenarios 表的 runtime 到 task_nodes（clear_scenario_override 不清 runtime，
            # 但旧数据可能 runtime=0 来自之前的 bug，这里确保同步）
            updated_scenario = ScenarioModel.get_by_id(scenario_id)
            if updated_scenario and updated_scenario.get('runtime'):
                conn = get_db_connection()
                try:
                    conn.execute(
                        'UPDATE task_nodes SET runtime = %s WHERE task_id = %s AND scenario_id = %s',
                        (int(updated_scenario['runtime']), task_id, scenario_id)
                    )
                    conn.commit()
                finally:
                    conn.close()
            TaskNodeModel.reset_scenario_exec_rows(task_id, scenario_id)
            # 如果任务本身是终态，重置为 pending 以便重新运行
            task_status = TaskModel.get_status_by_id(task_id)
            if task_status in ('completed', 'failed', 'cancelled', 'stopped', 'partial_failed', 'timeout', 'collect_failed'):
                TaskModel.update_status(task_id, 'pending')
            return jsonify({
                'success': True,
                'message': f'场景参数已更新，{new_combo_count} 个执行单元已重置为待执行',
                'rebuild': False,
            })

        # 展开维度变了：旧展开行标记为 abandoned 保留数据 + 重新展开创建新行
        old_rows = TaskNodeModel.get_by_task_id_lite(task_id)
        scenario_rows = [r for r in old_rows if r['scenario_id'] == scenario_id]

        if not scenario_rows:
            return jsonify({
                'success': True,
                'message': '场景参数已更新（无执行单元需要重建）',
                'rebuild': False,
            })

        node_devices = {}
        for r in scenario_rows:
            nd_key = (r['node_id'], r.get('device', ''))
            if nd_key not in node_devices:
                node_devices[nd_key] = {
                    'node_id': r['node_id'],
                    'device': r.get('device', ''),
                }

        # 重新展开（先创建新行，旧行标记 abandoned 保留数据）
        updated_scenario = ScenarioModel.get_by_id(scenario_id)
        combos = expand_scenario(updated_scenario) if is_matrix_scenario(updated_scenario) else [
            {'bs': updated_scenario['bs'], 'rw': updated_scenario['rw'],
             'iodepth': updated_scenario['iodepth'], 'exec_order': 0}
        ]

        base_order = TaskNodeModel.get_max_exec_order(task_id)
        rows = []
        for nd_info in node_devices.values():
            for i, combo in enumerate(combos):
                rows.append({
                    'task_id': task_id, 'scenario_id': scenario_id,
                    'node_id': nd_info['node_id'], 'device': nd_info['device'],
                    'exec_order': base_order + len(rows),
                    'runtime': int(data.get('runtime', 0) or updated_scenario.get('runtime', 60)),
                    'fio_bs': combo['bs'], 'fio_rw': combo['rw'],
                    'fio_iodepth': combo.get('iodepth', 1),
                    'numjobs': int(data.get('numjobs', 0) or updated_scenario.get('numjobs', 1)),
                    'rwmixread': int(data.get('rwmixread', 0) or updated_scenario.get('rwmixread', 70)),
                    'size': data.get('size', '') or updated_scenario.get('size', ''),
                    'offset': data.get('offset', '') or updated_scenario.get('offset', ''),
                    'direct': int(data['direct']) if data.get('direct') is not None else updated_scenario.get('direct', 1),
                    'time_based': int(data['time_based']) if data.get('time_based') is not None else updated_scenario.get('time_based', 1),
                    'extra_opts': data.get('extra_opts', '') or updated_scenario.get('extra_opts', ''),
                    'start_delay': int(data.get('ramp_time', 0) or updated_scenario.get('ramp_time', 0)),
                })
        TaskNodeModel.bulk_create(rows)
        total_created = len(rows)

        # 旧 task_nodes 标记为 abandoned（保留所有性能数据供查看，不再执行）
        # 不迁移 latency_samples，旧行保留完整数据（汇总 + 图表）
        # 新行创建后 status=pending，重新执行时采集新数据
        conn = get_db_connection()
        try:
            old_ids = [r['id'] for r in scenario_rows]
            placeholders = ','.join(['%s'] * len(old_ids))
            conn.execute(
                f'UPDATE task_nodes SET status = %s WHERE id IN ({placeholders})',
                ['abandoned'] + old_ids
            )
            conn.commit()
        finally:
            conn.close()

        # 如果任务本身是终态，重置为 pending 以便重新运行
        task_status = TaskModel.get_status_by_id(task_id)
        if task_status in ('completed', 'failed', 'cancelled', 'stopped', 'partial_failed', 'timeout', 'collect_failed'):
            TaskModel.update_status(task_id, 'pending')

        return jsonify({
            'success': True,
            'message': f'场景参数已更新，重建 {total_created} 个执行单元（原 {len(scenario_rows)} 个已标记为已废弃，性能数据保留可查看）',
            'rebuild': True,
            'old_count': len(scenario_rows),
            'new_count': total_created,
            'abandoned_count': len(scenario_rows),
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/scenarios/<int:scenario_id>',
                methods=['DELETE'], endpoint='api_remove_task_scenario')
def api_remove_task_scenario(task_id, scenario_id):
    """删除任务的场景关联及该场景的所有子任务"""
    try:
        status = TaskModel.get_status_by_id(task_id)
        if status and status in ('running', 'checking'):
            return jsonify({'success': False, 'message': '任务运行中，不可删除场景'}), 409

        # 先查行数，再软删除（保留性能数据）
        conn = get_db_connection()
        try:
            row = conn.execute(
                'SELECT COUNT(*) as cnt FROM task_nodes WHERE task_id = %s AND scenario_id = %s',
                (task_id, scenario_id)).fetchone()
            deleted_count = row['cnt'] if row else 0
        finally:
            conn.close()
        TaskNodeModel.abandon_by_task_id_and_scenario_id(task_id, scenario_id)

        # 删除场景关联
        TaskScenarioModel.remove(task_id, scenario_id)

        return jsonify({'success': True, 'message': f'场景已删除（含 {deleted_count} 个子任务，性能数据保留）'})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
