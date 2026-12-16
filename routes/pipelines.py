# -*- coding: utf-8 -*-
"""
流水线路由：CRUD + 运行/暂停/终止
"""
import json
import logging
import threading
from datetime import datetime
from flask import Blueprint, jsonify, request
from models import (
    PipelineModel, PipelineNodeModel, PipelineEdgeModel,
    PipelineRunModel, PipelineNodeRunModel,
)
from models.database import get_db_connection
from services.pipeline_engine import PipelineEngine

pipelines_bp = Blueprint('pipelines', __name__)
logger = logging.getLogger(__name__)


@pipelines_bp.route('/api/pipelines', methods=['GET'])
def api_list_pipelines():
    pipelines = PipelineModel.get_all()
    return jsonify({'success': True, 'pipelines': pipelines})


@pipelines_bp.route('/api/pipelines', methods=['POST'])
def api_create_pipeline():
    data = request.get_json()
    if not data or not data.get('name'):
        return jsonify({'success': False, 'message': '名称不能为空'}), 400
    pid = PipelineModel.create(
        name=data['name'],
        description=data.get('description', ''),
        tags=data.get('tags', ''),
        created_by=data.get('created_by', ''),
    )
    nodes_data = data.get('nodes', [])
    edges_data = data.get('edges', [])
    if nodes_data:
        id_map = PipelineNodeModel.batch_create(pid, nodes_data)
        resolved_edges = []
        for ed in edges_data:
            from_id = id_map.get(ed.get('from'))
            to_id = id_map.get(ed.get('to'))
            if from_id and to_id and from_id != to_id:
                resolved_edges.append({
                    'from_node_id': from_id, 'to_node_id': to_id,
                    'edge_type': ed.get('edge_type', 'serial'),
                    'parallel_mode': ed.get('parallel_mode', 'all'),
                })
        if resolved_edges:
            PipelineEdgeModel.batch_create(pid, resolved_edges)
    return jsonify({'success': True, 'id': pid})


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>', methods=['GET'])
def api_get_pipeline(pipeline_id):
    pipeline = PipelineModel.get_by_id(pipeline_id)
    if not pipeline:
        return jsonify({'success': False, 'message': '流水线不存在'}), 404
    nodes = PipelineNodeModel.get_by_pipeline(pipeline_id)
    edges = PipelineEdgeModel.get_by_pipeline(pipeline_id)
    return jsonify({
        'success': True,
        'pipeline': pipeline,
        'nodes': nodes,
        'edges': edges,
    })


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>', methods=['PUT'])
def api_update_pipeline(pipeline_id):
    data = request.get_json()
    if not data:
        return jsonify({'success': False, 'message': '请求体为空'}), 400
    try:
        PipelineModel.update(pipeline_id, **{k: v for k, v in data.items() if k in ('name', 'description', 'tags', 'status')})
        if 'nodes' in data or 'edges' in data:
            nodes_data = data.get('nodes', [])
            edges_data = data.get('edges', [])

            # Smart update：更新已有节点 + 创建新节点 + 删除多余节点
            # 避免删除+重建导致 pipeline_nodes ID 变化，使已有 pipeline_node_runs 的 node_id 悬空
            existing_nodes = PipelineNodeModel.get_by_pipeline(pipeline_id)
            existing_ids = {n['id'] for n in existing_nodes}
            submitted_existing_ids = set()
            id_map = {}

            for nd in nodes_data:
                temp_id = nd.get('temp_id', nd.get('name'))
                # 判断 temp_id 是否是已有数据库 ID（整数或数字字符串）
                try:
                    node_id = int(temp_id)
                    is_existing = node_id in existing_ids
                except (ValueError, TypeError):
                    is_existing = False

                if is_existing:
                    PipelineNodeModel.update(node_id, **{
                        'name': nd['name'],
                        'task_type': nd.get('task_type', 'fio_test'),
                        'task_config': nd.get('task_config', '{}'),
                        'timeout_seconds': nd.get('timeout_seconds', 3600),
                        'retry_count': nd.get('retry_count', 0),
                        'failure_strategy': nd.get('failure_strategy', 'abort'),
                    })
                    id_map[temp_id] = node_id
                    submitted_existing_ids.add(node_id)
                else:
                    new_id = PipelineNodeModel.create(
                        pipeline_id, nd['name'], nd.get('task_type', 'fio_test'),
                        nd.get('task_config', '{}'), nd.get('timeout_seconds', 3600),
                        nd.get('retry_count', 0), nd.get('failure_strategy', 'abort'),
                    )
                    id_map[temp_id] = new_id

            # 删除提交列表中不存在的旧节点
            to_delete = existing_ids - submitted_existing_ids
            for nid in to_delete:
                PipelineNodeModel.delete(nid)

            # 重建边（边没有持久化 ID，删除+重建是安全的）
            PipelineEdgeModel.delete_by_pipeline(pipeline_id)
            resolved_edges = []
            for ed in edges_data:
                from_id = id_map.get(ed.get('from'))
                to_id = id_map.get(ed.get('to'))
                if from_id and to_id and from_id != to_id:
                    resolved_edges.append({'from_node_id': from_id, 'to_node_id': to_id, 'edge_type': ed.get('edge_type', 'serial'), 'parallel_mode': ed.get('parallel_mode', 'all')})
            if resolved_edges:
                PipelineEdgeModel.batch_create(pipeline_id, resolved_edges)
        return jsonify({'success': True})
    except Exception as e:
        logger.exception("Update pipeline %d failed", pipeline_id)
        return jsonify({'success': False, 'message': str(e)}), 500


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>', methods=['DELETE'])
def api_delete_pipeline(pipeline_id):
    running = PipelineRunModel.get_running_by_pipeline(pipeline_id)
    if running:
        return jsonify({'success': False, 'message': '有运行中的实例，请先终止'}), 400
    PipelineModel.delete(pipeline_id)
    return jsonify({'success': True})


@pipelines_bp.route('/api/pipelines/batch_delete', methods=['POST'])
def api_batch_delete_pipelines():
    """批量删除流水线"""
    data = request.get_json() or {}
    ids = data.get('ids', [])
    if not ids:
        return jsonify({'success': False, 'message': '未选择流水线'}), 400
    deleted = 0
    skipped = 0
    for pid in ids:
        running = PipelineRunModel.get_running_by_pipeline(pid)
        if running:
            skipped += 1
            continue
        PipelineModel.delete(pid)
        deleted += 1
    return jsonify({'success': True, 'deleted': deleted, 'skipped': skipped})


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>/clone', methods=['POST'])
def api_clone_pipeline(pipeline_id):
    """克隆流水线：复制流水线定义 + 节点 + 边 + 深度克隆底层任务（FIO任务/脚本执行）"""
    pipeline = PipelineModel.get_by_id(pipeline_id)
    if not pipeline:
        return jsonify({'success': False, 'message': '流水线不存在'}), 404
    data = request.get_json() or {}
    deep_clone = data.get('deep_clone', True)
    new_name = data.get('name') or f'{pipeline["name"]}_clone'
    new_desc = data.get('description', pipeline.get('description', ''))
    new_tags = data.get('tags', pipeline.get('tags', ''))
    new_pid = PipelineModel.create(
        name=new_name, description=new_desc, tags=new_tags,
        created_by=data.get('created_by', pipeline.get('created_by', '')),
    )
    old_nodes = PipelineNodeModel.get_by_pipeline(pipeline_id)
    old_edges = PipelineEdgeModel.get_by_pipeline(pipeline_id)
    id_map = {}
    for nd in old_nodes:
        tc_raw = nd.get('task_config', '{}')
        tc = json.loads(tc_raw) if isinstance(tc_raw, str) else (tc_raw or {})
        task_type = nd.get('task_type', 'fio_test')

        if deep_clone:
            if task_type == 'fio_test' and tc.get('task_id'):
                new_task_id = _clone_fio_task(tc['task_id'], new_name)
                if new_task_id:
                    tc['task_id'] = new_task_id
                    tc['task_name'] = tc.get('task_name', '') + '_clone'
            elif task_type == 'script_execution' and tc.get('script_execution_id'):
                new_exec_id = _clone_script_execution(tc['script_execution_id'])
                if new_exec_id:
                    tc['script_execution_id'] = new_exec_id
                    tc['script_execution_name'] = tc.get('script_execution_name', '') + '_clone'

        new_nid = PipelineNodeModel.create(
            new_pid, nd['name'], task_type,
            json.dumps(tc, ensure_ascii=False),
            nd.get('timeout_seconds', 3600),
            nd.get('retry_count', 0), nd.get('failure_strategy', 'abort'),
        )
        id_map[nd['id']] = new_nid
    resolved_edges = []
    for ed in old_edges:
        from_id = id_map.get(ed['from_node_id'])
        to_id = id_map.get(ed['to_node_id'])
        if from_id and to_id and from_id != to_id:
            resolved_edges.append({
                'from_node_id': from_id, 'to_node_id': to_id,
                'edge_type': ed.get('edge_type', 'serial'),
                'parallel_mode': ed.get('parallel_mode', 'all'),
            })
    if resolved_edges:
        PipelineEdgeModel.batch_create(new_pid, resolved_edges)
    return jsonify({'success': True, 'id': new_pid})


def _clone_fio_task(source_task_id, clone_prefix):
    """深度克隆 FIO 任务（tasks + task_nodes + environments），返回新 task_id"""
    from models.scenario import ScenarioModel
    from models.node_device import NodeDeviceModel
    conn = get_db_connection()
    try:
        task = conn.execute('SELECT * FROM tasks WHERE id = %s', (source_task_id,)).fetchone()
        if not task:
            return None
        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        ws = task['workspace_id'] if 'workspace_id' in task.keys() else None
        cursor = conn.execute(
            'INSERT INTO tasks (name, scenario_id, status, created_at, workspace_id) VALUES (%s, %s, %s, %s, %s)',
            (task['name'] + '_clone', task['scenario_id'], 'pending', now_str, ws),
        )
        new_task_id = cursor.lastrowid

        for row in conn.execute(
            'SELECT node_id, devices FROM task_nodes WHERE task_id = %s AND scenario_id = 0', (source_task_id,)
        ).fetchall():
            conn.execute('INSERT INTO task_nodes (task_id, node_id, devices) VALUES (%s, %s, %s)',
                         (new_task_id, row['node_id'], row['devices']))

        sub_tasks = conn.execute(
            'SELECT tn.scenario_id, tn.node_id, COALESCE(nd.device_path, tn.devices) AS device, '
            'tn.exec_order, tn.runtime, tn.fio_bs, tn.fio_rw, tn.fio_iodepth, tn.start_delay, '
            'tn.numjobs, tn.size, tn.offset, tn.direct, tn.time_based, tn.rwmixread, tn.extra_opts '
            'FROM task_nodes tn LEFT JOIN node_devices nd ON tn.device_id = nd.id '
            'WHERE tn.task_id = %s AND tn.scenario_id != 0 ORDER BY tn.exec_order, tn.id', (source_task_id,)
        ).fetchall()

        # 一次性预加载所有需要的场景（避免循环中嵌套 DB 连接导致死锁）
        scenario_ids = set(st['scenario_id'] for st in sub_tasks if st['scenario_id'])
        scenario_cache = {}
        if scenario_ids:
            sid_placeholders = ','.join(['%s'] * len(scenario_ids))
            for sc in conn.execute(f'SELECT * FROM scenarios WHERE id IN ({sid_placeholders})', list(scenario_ids)).fetchall():
                scenario_cache[sc['id']] = sc

        for st in sub_tasks:
            sid = st['scenario_id']
            sc = scenario_cache.get(sid) if sid else None
            fio_bs = st['fio_bs'] or (sc['bs'] if sc else '')
            fio_rw = st['fio_rw'] or (sc['rw'] if sc else '')
            fio_iodepth = st['fio_iodepth'] or (sc['iodepth'] if sc else 0)
            runtime = st['runtime'] or (sc['runtime'] if sc else 0)
            time_based = st['time_based'] if st['time_based'] is not None else (sc['time_based'] if sc and sc['time_based'] is not None else 0)
            size = st['size'] or (sc['size'] if sc else '')
            direct = st['direct'] if st['direct'] is not None else (sc['direct'] if sc and sc['direct'] is not None else 1)
            numjobs = st['numjobs'] or (sc['numjobs'] if sc else 1)
            rwmixread = st['rwmixread'] or (sc['rwmixread'] if sc else 70)
            offset_val = st['offset'] or (sc['offset'] if sc else '')
            extra_opts = st['extra_opts'] or (sc['extra_opts'] if sc else '')

            device_id = 0
            devices_str = ''
            if st['device']:
                rows_nd = conn.execute('SELECT id FROM node_devices WHERE node_id = %s AND device_path = %s', (st['node_id'], st['device'])).fetchone()
                if rows_nd:
                    device_id = rows_nd['id']
                else:
                    devices_str = st['device']

            conn.execute(
                'INSERT INTO task_nodes (task_id, node_id, devices, device_id, scenario_id, exec_order, runtime, '
                'fio_bs, fio_rw, fio_iodepth, start_delay, numjobs, size, offset, direct, time_based, rwmixread, extra_opts) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
                (new_task_id, st['node_id'], devices_str, device_id, sid, st['exec_order'] or 0,
                 runtime, fio_bs, fio_rw, fio_iodepth, st['start_delay'] or 0,
                 numjobs, size, offset_val, direct, time_based, rwmixread, extra_opts),
            )

        env = conn.execute('SELECT * FROM environments WHERE task_id = %s', (source_task_id,)).fetchone()
        if env:
            conn.execute('INSERT INTO environments (task_id, version, cluster_info, pool_config, notes) VALUES (%s, %s, %s, %s, %s)',
                         (new_task_id, env['version'], env.get('cluster_info', ''), env.get('pool_config', ''), env.get('notes', '')))

        for row in conn.execute('SELECT scenario_id FROM task_scenarios WHERE task_id = %s', (source_task_id,)).fetchall():
            conn.execute('INSERT IGNORE INTO task_scenarios (task_id, scenario_id) VALUES (%s, %s)',
                         (new_task_id, row['scenario_id']))

        conn.commit()
        return new_task_id
    except Exception as e:
        logger.exception("Clone FIO task %d failed", source_task_id)
        conn.rollback()
        return None
    finally:
        conn.close()


def _clone_script_execution(source_exec_id):
    """深度克隆脚本执行记录，返回新 execution_id"""
    from services.custom_script.execution_engine import ExecutionEngine
    from models.script_execution import ScriptExecutionModel
    try:
        source = ScriptExecutionModel.get_by_id(source_exec_id)
        new_name = (source['name'] + '_clone') if source else f'clone_{source_exec_id}'
        new_id, err = ExecutionEngine.clone_execution(source_exec_id, new_name)
        if err:
            logger.warning("Clone script_execution %d failed: %s", source_exec_id, err)
            return None
        return new_id
    except Exception as e:
        logger.exception("Clone script_execution %d failed", source_exec_id)
        return None


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>/run', methods=['POST'])
def api_run_pipeline(pipeline_id):
    pipeline = PipelineModel.get_by_id(pipeline_id)
    if not pipeline:
        return jsonify({'success': False, 'message': '流水线不存在'}), 404
    nodes = PipelineNodeModel.get_by_pipeline(pipeline_id)
    if not nodes:
        return jsonify({'success': False, 'message': '流水线没有节点'}), 400
    unlinked = []
    for n in nodes:
        tc = json.loads(n.get('task_config', '{}')) if isinstance(n.get('task_config'), str) else (n.get('task_config') or {})
        tt = n.get('task_type', '')
        if tt == 'script_execution':
            if tc.get('script_execution_id'):
                from models.script_execution import ScriptExecutionModel
                se = ScriptExecutionModel.get_by_id(tc['script_execution_id'])
                if not se:
                    unlinked.append(f"{n.get('name', '未命名')}(所选脚本执行记录不存在)")
            elif tc.get('script_id'):
                pass
            else:
                unlinked.append(f"{n.get('name', '未命名')}(未选择脚本执行记录)")
        elif tt == 'data_summary':
            pass
        else:
            if not tc.get('task_id'):
                unlinked.append(f"{n.get('name', '未命名')}(未关联任务)")
    if unlinked:
        return jsonify({'success': False, 'message': '以下节点未完成配置: ' + ', '.join(unlinked)}), 400
    data = request.get_json() or {}
    scheduled_at = data.get('scheduled_at')
    run_id = PipelineRunModel.create(
        pipeline_id,
        trigger_type=data.get('trigger_type', 'manual'),
        triggered_by=data.get('triggered_by', ''),
        scheduled_at=scheduled_at,
    )
    node_ids = [n['id'] for n in nodes]
    PipelineNodeRunModel.batch_create(run_id, node_ids)
    PipelineEngine.start(run_id)
    return jsonify({'success': True, 'run_id': run_id})


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>/cancel', methods=['POST'])
def api_cancel_pipeline(pipeline_id):
    try:
        PipelineEngine.cancel(pipeline_id)
    except Exception as e:
        logger.exception("PipelineEngine.cancel failed for pipeline_id=%d: %s", pipeline_id, e)
    PipelineRunModel.cancel_running(pipeline_id)
    return jsonify({'success': True})


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>/pause', methods=['POST'])
def api_pause_pipeline(pipeline_id):
    running = PipelineRunModel.get_running_by_pipeline(pipeline_id)
    if not running:
        return jsonify({'success': False, 'message': '没有运行中的流水线'}), 409
    # 后台线程执行暂停（对齐任务暂停路由的异步模式）：
    # PipelineEngine.pause 内部会对每个运行中任务做 SIGTERM+等待（最长 120s/任务），
    # 同步执行会阻塞 HTTP 请求，多任务流水线会阻塞数分钟触发网关超时
    def _pause_worker():
        try:
            PipelineEngine.pause(pipeline_id)
        except Exception as e:
            logger.exception("PipelineEngine.pause failed for pipeline_id=%d: %s", pipeline_id, e)
    threading.Thread(target=_pause_worker, name=f'pipeline-pause-{pipeline_id}', daemon=True).start()
    return jsonify({'success': True, 'message': '暂停指令已下发，任务正在终止中'})


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>/resume', methods=['POST'])
def api_resume_pipeline(pipeline_id):
    data = request.get_json() or {}
    scheduled_at = data.get('scheduled_at')
    # 类型防护：只接受字符串/None（前端 @click 会把事件对象传进 handleResume，
    # axios 序列化为 {"isTrusted":false} 之类的 dict → pymysql 报
    # "dict can not be used as parameter" → 500，用户表现为"点继续没反应"）
    if not isinstance(scheduled_at, (str, type(None))):
        scheduled_at = None
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT id FROM pipeline_runs WHERE pipeline_id = ? AND status IN ('paused','cancelled','failed','partial','force_stopped') ORDER BY id DESC LIMIT 1",
            (pipeline_id,)
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return jsonify({'success': False, 'message': '没有可恢复的流水线'}), 409
    run_id = row['id'] if hasattr(row, 'keys') else row[0]
    if scheduled_at:
        conn = get_db_connection()
        try:
            conn.execute(
                "UPDATE pipeline_runs SET scheduled_at = ? WHERE id = ?",
                (scheduled_at, run_id)
            )
            conn.commit()
        finally:
            conn.close()
    ok, err = PipelineEngine.resume(run_id)
    if not ok:
        return jsonify({'success': False, 'message': err}), 409
    return jsonify({'success': True})


@pipelines_bp.route('/api/pipeline-runs/<int:run_id>', methods=['GET'])
def api_get_run(run_id):
    run = PipelineRunModel.get_by_id(run_id)
    if not run:
        return jsonify({'success': False, 'message': '运行实例不存在'}), 404
    node_runs = PipelineNodeRunModel.get_by_run(run_id)
    summary = PipelineNodeRunModel.get_run_summary(run_id)
    return jsonify({
        'success': True,
        'run': run,
        'node_runs': node_runs,
        'summary': summary,
    })


@pipelines_bp.route('/api/pipelines/<int:pipeline_id>/runs', methods=['GET'])
def api_list_runs(pipeline_id):
    limit = request.args.get('limit', 20, type=int)
    runs = PipelineRunModel.get_by_pipeline(pipeline_id, limit=limit)
    return jsonify({'success': True, 'runs': runs})


@pipelines_bp.route('/api/pipelines/stats', methods=['GET'])
def api_pipeline_stats():
    stats = PipelineModel.get_stats()
    return jsonify({'success': True, 'stats': stats})


@pipelines_bp.route('/api/pipeline-tasks', methods=['GET'])
def api_pipeline_tasks():
    """流水线节点配置：获取可关联的任务列表，支持按空间筛选"""
    from models.database import get_db_connection
    keyword = request.args.get('keyword', '')
    workspace_id = request.args.get('workspace_id', type=int)
    per_page = min(request.args.get('per_page', 200, type=int), 500)
    conn = get_db_connection()
    try:
        conditions = []
        params = []
        if workspace_id:
            # 选定空间时：同时包含该空间的任务 + 无空间的任务
            conditions.append('(workspace_id = ? OR workspace_id IS NULL)')
            params.append(workspace_id)
        if keyword:
            conditions.append('name LIKE ?')
            params.append(f'%{keyword}%')
        where = (' WHERE ' + ' AND '.join(conditions)) if conditions else ''
        params.append(per_page)
        rows = conn.execute(
            'SELECT id, name, status, workspace_id, scenario_id, created_at FROM tasks'
            + where + ' ORDER BY id DESC LIMIT ?', params).fetchall()
        tasks = [dict(r) for r in rows]
        return jsonify({'success': True, 'tasks': tasks})
    finally:
        conn.close()


@pipelines_bp.route('/api/pipeline-scripts', methods=['GET'])
def api_pipeline_scripts():
    """流水线节点配置：获取可关联的脚本列表，支持按空间筛选"""
    from models.custom_script import CustomScriptModel
    workspace_id = request.args.get('workspace_id', type=int)
    per_page = min(request.args.get('per_page', 200, type=int), 500)
    result = CustomScriptModel.list_all(
        workspace_id=workspace_id, per_page=per_page
    )
    return jsonify({'success': True, 'scripts': result.get('scripts', []), 'total': result.get('total', 0)})


@pipelines_bp.route('/api/pipeline-scripts/<int:script_id>/versions', methods=['GET'])
def api_pipeline_script_versions(script_id):
    """获取脚本版本列表（含参数定义）"""
    from models.script_version import ScriptVersionModel
    versions = ScriptVersionModel.list_by_script(script_id)
    return jsonify({'success': True, 'versions': [dict(v) for v in versions]})


@pipelines_bp.route('/api/pipeline-script-executions', methods=['GET'])
def api_pipeline_script_executions():
    """流水线节点配置：获取可关联的脚本执行记录列表

    硬过滤 status != 'running'：运行中的执行记录不应被选为流水线节点来源
    （spec 4.3 #4 安全约束：避免运行中记录被克隆导致不可预期行为）
    """
    from models.database import get_db_connection

    keyword = request.args.get('keyword', '')
    status = request.args.get('status', '')
    per_page = min(request.args.get('per_page', 200, type=int), 500)

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        conditions = ["se.status != 'running'"]
        params = []

        if keyword:
            conditions.append("se.name LIKE ?")
            params.append(f'%{keyword}%')
        if status:
            conditions.append("se.status = ?")
            params.append(status)

        where_clause = ' AND '.join(conditions)

        count_sql = f'SELECT COUNT(*) AS cnt FROM script_executions se WHERE {where_clause}'
        cursor.execute(count_sql, params)
        row = cursor.fetchone()
        total = list(row.values())[0] if row else 0

        data_sql = (
            f'SELECT se.id, se.name, se.status, se.created_at, '
            f'cs.name AS script_name, '
            f'(SELECT COUNT(*) FROM execution_nodes en WHERE en.execution_id = se.id) AS node_count '
            f'FROM script_executions se '
            f'LEFT JOIN custom_scripts cs ON se.script_id = cs.id '
            f'WHERE {where_clause} '
            f'ORDER BY se.created_at DESC LIMIT ?'
        )
        cursor.execute(data_sql, params + [per_page])
        rows = cursor.fetchall()
        executions = [dict(r) for r in rows]
    finally:
        conn.close()

    return jsonify({'success': True, 'executions': executions, 'total': total})
