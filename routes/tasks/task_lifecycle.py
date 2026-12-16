# -*- coding: utf-8 -*-
"""任务生命周期管理路由（删除、取消、更新、重新运行、继续运行）"""
from flask import jsonify, request
from models import TaskModel
from services import TaskEngine
from services.task_rerun_service import TaskRerunService
from . import tasks_bp


@tasks_bp.route('/api/tasks/<int:task_id>', methods=['PATCH'], endpoint='api_update_task')
def api_update_task(task_id):
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'message': '请求体为空'}), 400

        allowed = {'workspace_id', 'scheduled_at', 'name'}
        updates = {k: v for k, v in data.items() if k in allowed}
        if not updates:
            return jsonify({'success': False, 'message': '无可更新字段'}), 400

        TaskModel.update_fields(task_id, **updates)
        return jsonify({'success': True, 'updated': list(updates.keys())})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>', methods=['DELETE'], endpoint='api_delete_task')
def api_delete_task(task_id):
    try:
        task = TaskModel.get_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'})
        if task['status'] in ('checking', 'running', 'stopping', 'cancelling', 'pausing', 'scheduled'):
            return jsonify({'success': False, 'message': '任务正在运行中，禁止删除。请先取消任务。'})
        TaskModel.delete(task_id)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@tasks_bp.route('/api/tasks/batch_delete', methods=['POST'], endpoint='api_batch_delete_tasks')
def api_batch_delete_tasks():
    try:
        data = request.get_json()
        task_ids = data.get('ids', [])
        if not task_ids:
            return jsonify({'success': False, 'message': '未选择任务'})

        running = []
        for tid in task_ids:
            task = TaskModel.get_by_id(tid)
            if task and task['status'] in ('checking', 'running', 'stopping', 'cancelling', 'pausing', 'scheduled'):
                running.append(tid)
        if running:
            return jsonify({'success': False, 'message': f'任务 {running} 正在运行，无法删除'})

        for tid in task_ids:
            TaskModel.delete(tid)
        return jsonify({'success': True, 'deleted': len(task_ids)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})


@tasks_bp.route('/api/tasks/<int:task_id>/cancel', methods=['POST'], endpoint='api_cancel_task')
def api_cancel_task(task_id):
    """取消任务（异步）：立即返回，后台线程执行 SSH 操作"""
    # 先检查任务状态
    status = TaskModel.get_status_by_id(task_id)
    if not status:
        return jsonify({'success': False, 'message': '任务不存在'}), 404
    if status not in ('running', 'checking', 'pending', 'scheduled'):
        return jsonify({'success': False, 'message': f'任务状态为 {status}，无法取消'}), 409

    # 立即更新状态为 cancelling（防止重复操作）
    TaskModel.update_status(task_id, 'cancelling')

    # 后台线程执行实际的取消操作
    def _do_cancel():
        engine = TaskEngine()
        engine.cancel(task_id)

    import threading
    t = threading.Thread(target=_do_cancel, daemon=True)
    t.start()

    return jsonify({'success': True, 'message': '正在取消任务...'})


@tasks_bp.route('/api/tasks/<int:task_id>/stop', methods=['POST'], endpoint='api_stop_task')
def api_stop_task(task_id):
    """停止任务并采集已产生的数据（异步）：立即返回，后台线程执行"""
    status = TaskModel.get_status_by_id(task_id)
    if not status:
        return jsonify({'success': False, 'message': '任务不存在'}), 404
    if status not in ('running', 'checking', 'pending', 'scheduled'):
        return jsonify({'success': False, 'message': f'任务状态为 {status}，无法停止'}), 409

    TaskModel.update_status(task_id, 'stopping')

    def _do_stop():
        engine = TaskEngine()
        engine.stop_task(task_id)

    import threading
    t = threading.Thread(target=_do_stop, daemon=True)
    t.start()

    return jsonify({'success': True, 'message': '正在停止任务并采集数据...'})


@tasks_bp.route('/api/tasks/<int:task_id>/force_stop', methods=['POST'], endpoint='api_force_stop_task')
def api_force_stop_task(task_id):
    """强制停止任务：杀掉FIO进程并删除所有远端文件（异步）"""
    status = TaskModel.get_status_by_id(task_id)
    if not status:
        return jsonify({'success': False, 'message': '任务不存在'}), 404
    allowed = ('running', 'checking', 'pending', 'stopping', 'cancelling', 'pausing', 'paused')
    if status not in allowed:
        return jsonify({'success': False, 'message': f'任务状态为 {status}，无法强制停止'}), 409

    TaskModel.update_status(task_id, 'force_stopping')

    def _do_force_stop():
        engine = TaskEngine()
        engine.force_stop(task_id)

    import threading
    t = threading.Thread(target=_do_force_stop, daemon=True)
    t.start()

    return jsonify({'success': True, 'message': '正在强制停止任务...'})


@tasks_bp.route('/api/tasks/<int:task_id>/pause', methods=['POST'], endpoint='api_pause_task')
def api_pause_task(task_id):
    """暂停任务（异步）：立即返回，后台线程执行 SSH 操作"""
    status = TaskModel.get_status_by_id(task_id)
    if not status:
        return jsonify({'success': False, 'message': '任务不存在'}), 404
    if status not in ('running', 'checking'):
        return jsonify({'success': False, 'message': f'任务状态为 {status}，无法暂停'}), 409

    # 立即更新状态为 pausing（防止重复操作）
    TaskModel.update_status(task_id, 'pausing')

    # 后台线程执行实际的暂停操作
    def _do_pause():
        engine = TaskEngine()
        engine.pause(task_id)

    import threading
    t = threading.Thread(target=_do_pause, daemon=True)
    t.start()

    return jsonify({'success': True, 'message': '正在暂停任务...'})


@tasks_bp.route('/api/tasks/<int:task_id>/resume', methods=['POST'], endpoint='api_resume_task')
def api_resume_task(task_id):
    try:
        status = TaskModel.get_status_by_id(task_id)
        if not status:
            return jsonify({'success': False, 'message': '任务不存在'}), 404
        if status not in ('paused', 'stopped'):
            return jsonify({'success': False, 'message': f'任务状态为 {status}，无法恢复'}), 409

        result = TaskRerunService.resume(task_id)
        if result.get('success'):
            return jsonify(result), 200
        status_code = result.get('status_code', 500)
        return jsonify(result), status_code
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/rerun', methods=['POST'], endpoint='api_rerun_task')
def api_rerun_task(task_id):
    """重新运行任务：清除所有子任务数据并从头执行全部IO模型"""
    try:
        result = TaskRerunService.rerun(task_id)
        if result.get('success'):
            return jsonify(result), 200
        status_code = result.get('status_code', 500)
        return jsonify(result), status_code
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@tasks_bp.route('/api/tasks/<int:task_id>/resume_run', methods=['POST'], endpoint='api_resume_run_task')
def api_resume_run_task(task_id):
    """继续运行任务：保留已完成子任务数据，仅执行未完成部分"""
    try:
        result = TaskRerunService.resume(task_id)
        if result.get('success'):
            return jsonify(result), 200
        status_code = result.get('status_code', 500)
        return jsonify(result), status_code
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
