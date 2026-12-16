# -*- coding: utf-8 -*-
"""
基线对比服务
"""
from models.database import get_db_connection
from models.task import TaskModel
from models.baseline import BaselineModel


class CompareService:
    """基线对比服务类"""

    # 阈值配置：IOPS/BW 降低超过 5% 告警，超过 10% 失败
    # 延迟升高超过 10% 告警，超过 20% 失败
    THRESHOLDS = {
        'total_iops': {'warn': -0.05, 'fail': -0.10},
        'total_bw': {'warn': -0.05, 'fail': -0.10},
        'avg_lat': {'warn': 0.10, 'fail': 0.20},
        'avg_lat_99': {'warn': 0.15, 'fail': 0.30},
    }

    def compare(self, task_id, baseline_task_id):
        """
        对比当前任务与基线任务

        Args:
            task_id: 当前任务ID
            baseline_task_id: 基线任务ID

        Returns:
            {
                'overall': 'PASS' | 'WARN' | 'FAIL',
                'details': {
                    'total_iops': {'baseline': float, 'current': float, 'change_pct': float, 'status': str},
                    ...
                }
            }
        """
        current = TaskModel.get_by_id(task_id)
        baseline = TaskModel.get_by_id(baseline_task_id)

        if not current or not baseline:
            raise Exception('任务或基线任务不存在')

        diff = {}
        overall_status = 'PASS'

        for metric, threshold in self.THRESHOLDS.items():
            base_val = baseline.get(metric) or 0
            curr_val = current.get(metric) or 0

            if base_val == 0:
                diff[metric] = {
                    'baseline': 0,
                    'current': round(curr_val, 2),
                    'change_pct': 0,
                    'status': 'SKIP',
                    'reason': '基线值为0',
                }
                continue

            change = (curr_val - base_val) / base_val

            # 延迟类：升高为劣化；IOPS/BW类：降低为劣化
            if metric in ['avg_lat', 'avg_lat_99']:
                if change >= threshold['fail']:
                    status = 'FAIL'
                elif change >= threshold['warn']:
                    status = 'WARN'
                else:
                    status = 'PASS'
            else:
                if change <= threshold['fail']:
                    status = 'FAIL'
                elif change <= threshold['warn']:
                    status = 'WARN'
                else:
                    status = 'PASS'

            diff[metric] = {
                'baseline': round(base_val, 2),
                'current': round(curr_val, 2),
                'change_pct': round(change * 100, 1),
                'status': status,
            }

            if status == 'FAIL':
                overall_status = 'FAIL'
            elif status == 'WARN' and overall_status != 'FAIL':
                overall_status = 'WARN'

        return {
            'overall': overall_status,
            'details': diff,
            'baseline_task_id': baseline_task_id,
            'current_task_id': task_id,
        }

    def get_baseline_for_task(self, task_id):
        """
        获取某任务对应的基线

        Args:
            task_id: 任务ID

        Returns:
            基线任务信息，如果不存在返回 None
        """
        task = TaskModel.get_by_id(task_id)
        if not task:
            return None

        baseline = BaselineModel.get_by_scenario_id(task['scenario_id'])
        return baseline

    def compare_values(self, baseline, current):
        """
        对比两个子任务的指标值

        Args:
            baseline: 基线子任务数据（dict）
            current: 当前子任务数据（dict）

        Returns:
            {
                'iops': {'baseline': float, 'current': float, 'change_pct': float, 'status': str},
                'bw': {...},
                'lat_avg': {...},
                'lat_99': {...}
            }
        """
        # 子任务级别的阈值
        thresholds = {
            'iops': {'warn': -0.05, 'fail': -0.10},
            'bw': {'warn': -0.05, 'fail': -0.10},
            'lat_avg': {'warn': 0.10, 'fail': 0.20},
            'lat_99': {'warn': 0.15, 'fail': 0.30},
        }

        metrics = ['iops', 'bw', 'lat_avg', 'lat_99']
        result = {}

        for metric in metrics:
            base_val = baseline.get(metric) or 0
            curr_val = current.get(metric) or 0

            if base_val == 0:
                result[metric] = {
                    'baseline': 0,
                    'current': round(curr_val, 2),
                    'change_pct': 0,
                    'status': 'SKIP',
                }
                continue

            change = (curr_val - base_val) / base_val
            threshold = thresholds[metric]

            # 延迟类：升高为劣化；IOPS/BW类：降低为劣化
            if metric in ['lat_avg', 'lat_99']:
                if change >= threshold['fail']:
                    status = 'FAIL'
                elif change >= threshold['warn']:
                    status = 'WARN'
                else:
                    status = 'PASS'
            else:
                if change <= threshold['fail']:
                    status = 'FAIL'
                elif change <= threshold['warn']:
                    status = 'WARN'
                else:
                    status = 'PASS'

            result[metric] = {
                'baseline': round(base_val, 2),
                'current': round(curr_val, 2),
                'change_pct': round(change * 100, 1),
                'status': status,
            }

        return result