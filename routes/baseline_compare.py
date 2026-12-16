# -*- coding: utf-8 -*-
"""
基线性能对比 API 路由

提供基线版本选择和任务对比接口。
"""
import logging

from flask import Blueprint, request, jsonify
from services.analytics.baseline_compare import (
    BaselineCompareService,
    TaskNotFoundError,
    BaselineEnvNotFoundError,
    InvalidPerfLevelError,
    VALID_PERF_LEVELS
)


logger = logging.getLogger(__name__)

baseline_compare_bp = Blueprint('baseline_compare', __name__, url_prefix='/api/baseline-compare')


@baseline_compare_bp.route('/versions', endpoint='api_baseline_compare_versions')
def api_get_versions():
    """
    GET /api/baseline-compare/versions

    获取可选基线版本列表

    Query params:
        category: 分类名称（可选）

    Response:
        {
            'success': true,
            'categories': [{
                'name': str,
                'display_name': str,
                'versions': [{
                    'id': int,
                    'version': str,
                    'env_count': int,
                    'data_count': int,
                    'perf_levels': [str, ...]
                }]
            }]
        }
    """
    category = request.args.get('category')

    logger.info(f'[BaselineCompare] 获取版本列表, category={category}')

    try:
        service = BaselineCompareService()
        result = service.get_available_versions(category)
        logger.info(f'[BaselineCompare] 版本列表返回 {len(result.get("categories", []))} 个分类')
        return jsonify(result)
    except Exception as e:
        logger.error(f'[BaselineCompare] 获取版本列表失败: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@baseline_compare_bp.route('', endpoint='api_baseline_compare')
def api_compare():
    """
    GET /api/baseline-compare

    执行基线对比

    Query params:
        task_id: 任务ID（必填）
        baseline_env_id: 基线环境ID（必填）
        perf_level: 对比维度（必填），可选值: 单卷/单节点/存储池

    Response:
        {
            'success': true,
            'summary': {'total': int, 'passed': int, 'failed': int, 'pass_rate': float},
            'data': [{test_case, current, baseline, diff, trend, status, match_method}, ...],
            'task_info': {'id': int, 'name': str},
            'baseline_info': {'env_id': int, 'env_name': str, 'version': str, 'perf_level': str}
        }
    """
    task_id = request.args.get('task_id', type=int)
    baseline_env_id = request.args.get('baseline_env_id', type=int)
    perf_level = request.args.get('perf_level')

    logger.info(f'[BaselineCompare] 开始对比, task_id={task_id}, baseline_env_id={baseline_env_id}, perf_level={perf_level}')

    if not task_id:
        logger.warning(f'[BaselineCompare] 缺少 task_id 参数')
        return jsonify({'success': False, 'error': '缺少 task_id 参数'}), 400

    if not baseline_env_id:
        logger.warning(f'[BaselineCompare] 缺少 baseline_env_id 参数')
        return jsonify({'success': False, 'error': '缺少 baseline_env_id 参数'}), 400

    if not perf_level:
        logger.warning(f'[BaselineCompare] 缺少 perf_level 参数')
        return jsonify({'success': False, 'error': '缺少 perf_level 参数'}), 400

    if perf_level not in VALID_PERF_LEVELS:
        logger.warning(f'[BaselineCompare] 无效的 perf_level: {perf_level}')
        return jsonify({'success': False, 'error': f'无效的对比维度: {perf_level}，可选值: {VALID_PERF_LEVELS}'}), 400

    try:
        service = BaselineCompareService()
        result = service.compare_task_with_baseline(task_id, baseline_env_id, perf_level)
        logger.info(f'[BaselineCompare] 对比完成, total={result["summary"]["total"]}, passed={result["summary"]["passed"]}, pass_rate={result["summary"]["pass_rate"]}%')
        return jsonify(result)
    except TaskNotFoundError as e:
        logger.warning(f'[BaselineCompare] 任务不存在: {e}')
        return jsonify({'success': False, 'error': str(e)}), 404
    except BaselineEnvNotFoundError as e:
        logger.warning(f'[BaselineCompare] 基线环境不存在: {e}')
        return jsonify({'success': False, 'error': str(e)}), 404
    except InvalidPerfLevelError as e:
        logger.warning(f'[BaselineCompare] 无效的对比维度: {e}')
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        logger.error(f'[BaselineCompare] 对比失败: {e}', exc_info=True)
        return jsonify({'success': False, 'error': f'对比失败: {str(e)}'}), 500
