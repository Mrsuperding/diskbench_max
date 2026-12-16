# -*- coding: utf-8 -*-
"""
统一 API Blueprint

将各路由文件中的 JSON API 视图函数集中注册到此 Blueprint，
确保 /api/* 路径在根路径下可访问，不受 /legacy/ 前缀影响。
"""
import json
from flask import Blueprint

api_bp = Blueprint('api', __name__)

# 导入各模块的 API 视图函数，注册到 api_bp
from routes.nodes import (
    api_nodes_list,
    api_delete_node,
    api_batch_delete_nodes,
    api_test_node,
    api_batch_test_nodes,
    api_node_health_check,
    api_add_node,
    api_edit_node,
)

from routes.scenarios import (
    api_scenarios_list,
    api_delete_scenario,
    api_batch_delete_scenarios,
    api_add_scenario,
    api_edit_scenario,
)

from routes.baselines import (
    api_baselines_list,
    api_delete_baseline,
    api_batch_delete_baselines,
    api_set_baseline_active,
    api_compare_task,
    api_set_baseline,
    api_get_environment,
    api_save_environment,
)

from routes.jump_hosts import (
    api_jump_host_list,
    api_jump_host_create,
    api_jump_host_update,
    api_jump_host_delete,
    api_jump_host_test,
)

from routes.tasks.task_detail import api_task_list
from routes.tasks.task_charts import (
    api_task_status,
    api_task_logs,
    api_latency_data,
    api_matrix_data,
    get_iostat_data,
    api_device_status,
    api_jitter_summary,
)
from routes.tasks.task_create import api_clone_params, api_create_task, api_clone_task
from routes.tasks.task_export import api_export_task, api_task_report
from routes.tasks.task_lifecycle import (
    api_delete_task,
    api_batch_delete_tasks,
    api_cancel_task,
    api_stop_task,
    api_force_stop_task,
    api_pause_task,
    api_resume_task,
    api_update_task,
    api_rerun_task,
    api_resume_run_task,
)
from routes.tasks.task_subtask import (
    api_retry_failed,
    api_rerun_subtask,
    api_batch_rerun_subtasks,
    api_update_subtask,
    api_delete_subtask,
    api_add_subtask,
    api_start_task,
    api_get_task_scenarios,
    api_remove_task_scenario,
    api_update_task_scenario,
    api_reorder_subtasks,
    api_reorder_scenarios,
)
from routes.tasks.task_nodes import (
    api_task_nodes_list,
    api_task_nodes_add,
    api_task_nodes_update,
    api_task_nodes_delete,
)
from routes.templates_api import (
    api_list_templates,
    api_create_template,
    api_get_template,
    api_update_template,
    api_delete_template,
)

from routes.baseline_data import (
    api_baseline_categories,
    api_baseline_versions,
    api_baseline_environments,
    api_baseline_perf,
    api_baseline_env_info,
    api_baseline_search,
    api_baseline_update_env_info,
    api_baseline_update_perf,
    api_baseline_import,
    api_baseline_check_existing,
    api_baseline_enter_from_task,
    api_baseline_extract_entries,
    api_baseline_collect_hardware_info,
    api_baseline_collect_business_config,
    api_baseline_collect_fsm_info,
    api_baseline_collect_bin_files,
    api_baseline_save_bin_files,
    api_baseline_get_bin_files,
    api_baseline_delete_bin_files,
    api_baseline_download_bin_file,
    api_task_bin_config_get,
    api_task_bin_config_save,
    api_task_dt_param_config_get,
    api_task_dt_param_config_save,
)

# 注册节点 API
api_bp.add_url_rule('/api/nodes', view_func=api_nodes_list, endpoint='api_nodes_list')
api_bp.add_url_rule('/api/nodes/<int:node_id>', view_func=api_delete_node, methods=['DELETE'], endpoint='api_delete_node')
api_bp.add_url_rule('/api/nodes/batch_delete', view_func=api_batch_delete_nodes, methods=['POST'], endpoint='api_batch_delete_nodes')
api_bp.add_url_rule('/api/nodes/<int:node_id>/test', view_func=api_test_node, methods=['POST'], endpoint='api_test_node')
api_bp.add_url_rule('/api/nodes/batch_test', view_func=api_batch_test_nodes, methods=['POST'], endpoint='api_batch_test_nodes')
api_bp.add_url_rule('/api/nodes/<int:node_id>/health_check', view_func=api_node_health_check, methods=['POST'], endpoint='api_node_health_check')
api_bp.add_url_rule('/api/nodes/add', view_func=api_add_node, methods=['POST'], endpoint='api_add_node')
api_bp.add_url_rule('/api/nodes/edit', view_func=api_edit_node, methods=['POST'], endpoint='api_edit_node')

# 注册场景 API
api_bp.add_url_rule('/api/scenarios', view_func=api_scenarios_list, endpoint='api_scenarios_list')
api_bp.add_url_rule('/api/scenarios/<int:scenario_id>', view_func=api_delete_scenario, methods=['DELETE'], endpoint='api_delete_scenario')
api_bp.add_url_rule('/api/scenarios/batch_delete', view_func=api_batch_delete_scenarios, methods=['POST'], endpoint='api_batch_delete_scenarios')
api_bp.add_url_rule('/api/scenarios/add', view_func=api_add_scenario, methods=['POST'], endpoint='api_add_scenario')
api_bp.add_url_rule('/api/scenarios/edit', view_func=api_edit_scenario, methods=['POST'], endpoint='api_edit_scenario')

# 注册基线 API
api_bp.add_url_rule('/api/baselines', view_func=api_baselines_list, endpoint='api_baselines_list')
api_bp.add_url_rule('/api/baselines/<int:baseline_id>', view_func=api_delete_baseline, methods=['DELETE'], endpoint='api_delete_baseline')
api_bp.add_url_rule('/api/baselines/batch_delete', view_func=api_batch_delete_baselines, methods=['POST'], endpoint='api_batch_delete_baselines')
api_bp.add_url_rule('/api/baselines/<int:baseline_id>/set_active', view_func=api_set_baseline_active, methods=['POST'], endpoint='api_set_baseline_active')
api_bp.add_url_rule('/api/tasks/<int:task_id>/compare/<int:baseline_id>', view_func=api_compare_task, endpoint='api_compare_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/set_baseline', view_func=api_set_baseline, methods=['POST'], endpoint='api_set_baseline')
api_bp.add_url_rule('/api/tasks/<int:task_id>/environment', view_func=api_get_environment, endpoint='api_get_environment')
api_bp.add_url_rule('/api/tasks/<int:task_id>/environment', view_func=api_save_environment, methods=['POST'], endpoint='api_save_environment')

# 注册跳板机 API
api_bp.add_url_rule('/api/jump_hosts', view_func=api_jump_host_list, endpoint='api_jump_host_list')
api_bp.add_url_rule('/api/jump_hosts/create', view_func=api_jump_host_create, methods=['POST'], endpoint='api_jump_host_create')
api_bp.add_url_rule('/api/jump_hosts/<int:jh_id>/update', view_func=api_jump_host_update, methods=['POST'], endpoint='api_jump_host_update')
api_bp.add_url_rule('/api/jump_hosts/<int:jh_id>/delete', view_func=api_jump_host_delete, methods=['POST'], endpoint='api_jump_host_delete')
api_bp.add_url_rule('/api/jump_hosts/<int:jh_id>/test', view_func=api_jump_host_test, methods=['POST'], endpoint='api_jump_host_test')

# 注册任务 API
api_bp.add_url_rule('/api/tasks', view_func=api_task_list, endpoint='api_task_list')
api_bp.add_url_rule('/api/tasks/create', view_func=api_create_task, methods=['POST'], endpoint='api_create_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>', view_func=api_delete_task, methods=['DELETE'], endpoint='api_delete_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>', view_func=api_update_task, methods=['PATCH'], endpoint='api_update_task')
api_bp.add_url_rule('/api/tasks/batch_delete', view_func=api_batch_delete_tasks, methods=['POST'], endpoint='api_batch_delete_tasks')
api_bp.add_url_rule('/api/tasks/<int:task_id>/cancel', view_func=api_cancel_task, methods=['POST'], endpoint='api_cancel_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/stop', view_func=api_stop_task, methods=['POST'], endpoint='api_stop_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/force_stop', view_func=api_force_stop_task, methods=['POST'], endpoint='api_force_stop_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/pause', view_func=api_pause_task, methods=['POST'], endpoint='api_pause_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/resume', view_func=api_resume_task, methods=['POST'], endpoint='api_resume_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/rerun', view_func=api_rerun_task, methods=['POST'], endpoint='api_rerun_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/resume_run', view_func=api_resume_run_task, methods=['POST'], endpoint='api_resume_run_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/status', view_func=api_task_status, endpoint='api_task_status')
api_bp.add_url_rule('/api/tasks/<int:task_id>/logs', view_func=api_task_logs, endpoint='api_task_logs')
api_bp.add_url_rule('/api/tasks/<int:task_id>/latency_data', view_func=api_latency_data, endpoint='api_latency_data')
api_bp.add_url_rule('/api/tasks/<int:task_id>/matrix_data', view_func=api_matrix_data, endpoint='api_matrix_data')
api_bp.add_url_rule('/api/tasks/<int:task_id>/iostat_data', view_func=get_iostat_data, endpoint='api_iostat_data')
api_bp.add_url_rule('/api/tasks/<int:task_id>/jitter_summary', view_func=api_jitter_summary, endpoint='api_jitter_summary')
api_bp.add_url_rule('/api/devices/status', view_func=api_device_status, endpoint='api_device_status')
api_bp.add_url_rule('/api/tasks/<int:task_id>/clone_params', view_func=api_clone_params, endpoint='api_clone_params')
api_bp.add_url_rule('/api/tasks/<int:task_id>/clone', view_func=api_clone_task, methods=['POST'], endpoint='api_clone_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/export', view_func=api_export_task, endpoint='api_export_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/report', view_func=api_task_report, endpoint='api_task_report')
api_bp.add_url_rule('/api/tasks/<int:task_id>/retry_failed', view_func=api_retry_failed, methods=['POST'], endpoint='api_retry_failed')
api_bp.add_url_rule('/api/tasks/<int:task_id>/subtasks/<int:sub_task_id>/rerun', view_func=api_rerun_subtask, methods=['POST'], endpoint='api_rerun_subtask')
api_bp.add_url_rule('/api/tasks/<int:task_id>/subtasks/<int:sub_task_id>', view_func=api_update_subtask, methods=['PATCH'], endpoint='api_update_subtask')
api_bp.add_url_rule('/api/tasks/<int:task_id>/subtasks/<int:sub_task_id>', view_func=api_delete_subtask, methods=['DELETE'], endpoint='api_delete_subtask')
api_bp.add_url_rule('/api/tasks/<int:task_id>/subtasks', view_func=api_add_subtask, methods=['POST'], endpoint='api_add_subtask')
api_bp.add_url_rule('/api/tasks/<int:task_id>/start', view_func=api_start_task, methods=['POST'], endpoint='api_start_task')
api_bp.add_url_rule('/api/tasks/<int:task_id>/subtasks/batch_rerun', view_func=api_batch_rerun_subtasks, methods=['POST'], endpoint='api_batch_rerun_subtasks')
api_bp.add_url_rule('/api/tasks/<int:task_id>/subtasks/reorder', view_func=api_reorder_subtasks, methods=['POST'], endpoint='api_reorder_subtasks')

# Handler Chain 步骤状态 + 系统信息
@api_bp.route('/api/tasks/<int:task_id>/steps', endpoint='api_task_steps')
def api_task_steps(task_id):
    from models.database import get_db_connection
    conn = get_db_connection()
    rows = conn.execute('SELECT step_name, status, error_msg, updated_at FROM task_step_status WHERE task_id = %s ORDER BY updated_at', (task_id,)).fetchall()
    conn.close()
    return jsonify({'success': True, 'steps': [dict(r) for r in rows]})

@api_bp.route('/api/tasks/<int:task_id>/sysinfo', endpoint='api_task_sysinfo')
def api_task_sysinfo(task_id):
    from models.database import get_db_connection
    conn = get_db_connection()
    rows = conn.execute('SELECT node_id, host, sysinfo_json, collected_at FROM task_sysinfo WHERE task_id = %s', (task_id,)).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        if d.get('sysinfo_json'):
            try:
                d['sysinfo'] = json.loads(d['sysinfo_json'])
            except Exception:
                d['sysinfo'] = {}
        result.append(d)
    return jsonify({'success': True, 'sysinfo': result})

# 注册任务节点 API
api_bp.add_url_rule('/api/tasks/<int:task_id>/nodes', view_func=api_task_nodes_list, endpoint='api_task_nodes_list')
api_bp.add_url_rule('/api/tasks/<int:task_id>/nodes', view_func=api_task_nodes_add, methods=['POST'], endpoint='api_task_nodes_add')
api_bp.add_url_rule('/api/tasks/<int:task_id>/nodes/<int:task_node_id>', view_func=api_task_nodes_update, methods=['PATCH'], endpoint='api_task_nodes_update')
api_bp.add_url_rule('/api/tasks/<int:task_id>/nodes/<int:task_node_id>', view_func=api_task_nodes_delete, methods=['DELETE'], endpoint='api_task_nodes_delete')

# 注册任务场景 API
api_bp.add_url_rule('/api/tasks/<int:task_id>/scenarios', view_func=api_get_task_scenarios, endpoint='api_get_task_scenarios_v2')
api_bp.add_url_rule('/api/tasks/<int:task_id>/scenarios/<int:scenario_id>', view_func=api_remove_task_scenario, methods=['DELETE'], endpoint='api_remove_task_scenario_v2')
api_bp.add_url_rule('/api/tasks/<int:task_id>/scenarios/<int:scenario_id>', view_func=api_update_task_scenario, methods=['PUT'], endpoint='api_update_task_scenario_v2')
api_bp.add_url_rule('/api/tasks/<int:task_id>/scenarios/reorder', view_func=api_reorder_scenarios, methods=['POST'], endpoint='api_reorder_scenarios')

# 注册模板 API
api_bp.add_url_rule('/api/templates', view_func=api_list_templates, endpoint='api_list_templates')
api_bp.add_url_rule('/api/templates', view_func=api_create_template, methods=['POST'], endpoint='api_create_template')
api_bp.add_url_rule('/api/templates/<int:template_id>', view_func=api_get_template, endpoint='api_get_template')
api_bp.add_url_rule('/api/templates/<int:template_id>', view_func=api_update_template, methods=['PUT'], endpoint='api_update_template')
api_bp.add_url_rule('/api/templates/<int:template_id>', view_func=api_delete_template, methods=['DELETE'], endpoint='api_delete_template')

# 注册基线数据 API
api_bp.add_url_rule('/api/baseline-data/categories', view_func=api_baseline_categories, endpoint='api_baseline_categories')
api_bp.add_url_rule('/api/baseline-data/versions', view_func=api_baseline_versions, endpoint='api_baseline_versions')
api_bp.add_url_rule('/api/baseline-data/environments', view_func=api_baseline_environments, endpoint='api_baseline_environments')
api_bp.add_url_rule('/api/baseline-data/perf', view_func=api_baseline_perf, endpoint='api_baseline_perf')
api_bp.add_url_rule('/api/baseline-data/env-info', view_func=api_baseline_env_info, endpoint='api_baseline_env_info')
api_bp.add_url_rule('/api/baseline-data/search', view_func=api_baseline_search, endpoint='api_baseline_search')
api_bp.add_url_rule('/api/baseline-data/env-info', view_func=api_baseline_update_env_info, methods=['PUT'], endpoint='api_baseline_update_env_info')
api_bp.add_url_rule('/api/baseline-data/perf', view_func=api_baseline_update_perf, methods=['PUT'], endpoint='api_baseline_update_perf')
api_bp.add_url_rule('/api/baseline-data/import', view_func=api_baseline_import, methods=['POST'], endpoint='api_baseline_import')
api_bp.add_url_rule('/api/baseline-data/check-existing', view_func=api_baseline_check_existing, methods=['POST'], endpoint='api_baseline_check_existing')
api_bp.add_url_rule('/api/baseline-data/enter-from-task', view_func=api_baseline_enter_from_task, methods=['POST'], endpoint='api_baseline_enter_from_task')
api_bp.add_url_rule('/api/baseline-data/extract-entries', view_func=api_baseline_extract_entries, endpoint='api_baseline_extract_entries')
api_bp.add_url_rule('/api/baseline-data/collect-hardware-info', view_func=api_baseline_collect_hardware_info, methods=['POST'], endpoint='api_baseline_collect_hardware_info')
api_bp.add_url_rule('/api/baseline-data/collect-business-config', view_func=api_baseline_collect_business_config, methods=['POST'], endpoint='api_baseline_collect_business_config')
api_bp.add_url_rule('/api/baseline-data/collect-fsm-info', view_func=api_baseline_collect_fsm_info, methods=['POST'], endpoint='api_baseline_collect_fsm_info')
api_bp.add_url_rule('/api/baseline-data/collect-bin-files', view_func=api_baseline_collect_bin_files, methods=['POST'], endpoint='api_baseline_collect_bin_files')
api_bp.add_url_rule('/api/baseline-data/save-bin-files', view_func=api_baseline_save_bin_files, methods=['POST'], endpoint='api_baseline_save_bin_files')
api_bp.add_url_rule('/api/baseline-data/bin-files', view_func=api_baseline_get_bin_files, endpoint='api_baseline_get_bin_files')
api_bp.add_url_rule('/api/baseline-data/bin-files', view_func=api_baseline_delete_bin_files, methods=['DELETE'], endpoint='api_baseline_delete_bin_files')
api_bp.add_url_rule('/api/baseline-data/bin-files/download', view_func=api_baseline_download_bin_file, endpoint='api_baseline_download_bin_file')

# Bin 替换配置 API（任务级）
api_bp.add_url_rule('/api/tasks/<int:task_id>/bin-config', view_func=api_task_bin_config_get, endpoint='api_task_bin_config_get')
api_bp.add_url_rule('/api/tasks/<int:task_id>/bin-config', view_func=api_task_bin_config_save, methods=['POST'], endpoint='api_task_bin_config_save')

# DT 参数修改配置 API（任务级）
api_bp.add_url_rule('/api/tasks/<int:task_id>/dt-param-config', view_func=api_task_dt_param_config_get, endpoint='api_task_dt_param_config_get')
api_bp.add_url_rule('/api/tasks/<int:task_id>/dt-param-config', view_func=api_task_dt_param_config_save, methods=['POST'], endpoint='api_task_dt_param_config_save')

# CloudTest 用例回填 API
from routes.cloudtest_api import (
    api_cloudtest_login,
    api_cloudtest_branches,
    api_cloudtest_iterations,
    api_cloudtest_testcases,
    api_cloudtest_create_manual_task,
    api_cloudtest_set_results,
    api_task_perf_summary,
)

api_bp.add_url_rule('/api/cloudtest/login', view_func=api_cloudtest_login, methods=['POST'], endpoint='api_cloudtest_login')
api_bp.add_url_rule('/api/cloudtest/branches', view_func=api_cloudtest_branches, endpoint='api_cloudtest_branches')
api_bp.add_url_rule('/api/cloudtest/iterations', view_func=api_cloudtest_iterations, endpoint='api_cloudtest_iterations')
api_bp.add_url_rule('/api/cloudtest/testcases', view_func=api_cloudtest_testcases, endpoint='api_cloudtest_testcases')
api_bp.add_url_rule('/api/cloudtest/create-manual-task', view_func=api_cloudtest_create_manual_task, methods=['POST'], endpoint='api_cloudtest_create_manual_task')
api_bp.add_url_rule('/api/cloudtest/set-results', view_func=api_cloudtest_set_results, methods=['POST'], endpoint='api_cloudtest_set_results')
api_bp.add_url_rule('/api/tasks/<int:task_id>/perf-summary', view_func=api_task_perf_summary, endpoint='api_task_perf_summary')
