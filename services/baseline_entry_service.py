# -*- coding: utf-8 -*-
"""
基线录入服务层

封装录入业务逻辑编排：归属信息校验、性能数据提取与预填、
新建/更新判定、事务编排。
"""
import json
import logging
from datetime import datetime

from models.database import get_db_connection
from models.task import TaskModel
from models.sub_task import SubTaskModel
from models.baseline_entry import BaselineEntryModel

logger = logging.getLogger(__name__)

ALLOWED_TASK_STATUSES = {'completed', 'partial_failed', 'failed'}


class BaselineEntryService:
    """基线录入服务层"""

    @staticmethod
    def check_existing(category, version, env_name, test_cases):
        """
        检查已存在条目，返回前端用于二次确认的数据。

        返回: {
            "existing_count": int,
            "existing_items": [{"test_case": str, "id": int}, ...],
            "new_count": int
        }
        """
        if not category or not category.strip():
            raise ValueError('请填写分类')
        if not version or not version.strip():
            raise ValueError('请填写版本')
        if not env_name or not env_name.strip():
            raise ValueError('请填写环境名称')
        if not test_cases:
            raise ValueError('测试用例列表不能为空')

        existing_items = BaselineEntryModel.check_existing(
            category.strip(), version.strip(), env_name.strip(), test_cases
        )
        existing_count = len(existing_items)
        new_count = len(test_cases) - existing_count

        logger.info(
            "检查基线已存在条目: category=%s, version=%s, env=%s, "
            "total=%d, existing=%d, new=%d",
            category, version, env_name,
            len(test_cases), existing_count, new_count
        )
        return {
            'existing_count': existing_count,
            'existing_items': existing_items,
            'new_count': new_count,
        }

    @staticmethod
    def enter_from_task(task_id, category, version, env_name,
                        entries, operator):
        """
        执行基线录入。

        校验:
          - task.status in ('completed', 'partial_failed', 'failed')
          - entries 非空，每条 test_case 非空、iops >= 0

        委托 BaselineEntryModel.enter_from_task 执行事务性写入。

        返回: EnterFromTaskResult
        """
        if not task_id:
            raise ValueError('缺少任务ID')
        if not operator or not operator.strip():
            raise ValueError('缺少操作人信息')
        if not category or not category.strip():
            raise ValueError('请填写分类')
        if not version or not version.strip():
            raise ValueError('请填写版本')
        if not env_name or not env_name.strip():
            raise ValueError('请填写环境名称')
        if not entries:
            raise ValueError('无可用性能数据')

        for i, entry in enumerate(entries):
            tc = entry.get('test_case', '')
            if not tc or not str(tc).strip():
                raise ValueError(f'第{i+1}条数据的测试用例标识不能为空')
            iops_val = entry.get('iops')
            if iops_val is None:
                raise ValueError(f'第{i+1}条数据的 IOPS 为必填指标')
            try:
                iops_num = float(iops_val)
            except (TypeError, ValueError):
                raise ValueError(f'第{i+1}条数据的 IOPS 必须为数值')
            if iops_num < 0:
                raise ValueError(f'第{i+1}条数据的 IOPS 应大于等于 0')

        task = TaskModel.get_by_id(task_id)
        if not task:
            raise ValueError(f'任务 {task_id} 不存在')
        task_status = task.get('status', '')
        if task_status not in ALLOWED_TASK_STATUSES:
            raise ValueError(
                f'仅已完成、部分失败或失败的任务可录入基线，当前状态: {task_status}'
            )

        logger.info(
            "开始基线录入: operator=%s, task_id=%s, task_name=%s, "
            "category=%s, version=%s, env=%s, entries_count=%d",
            operator, task_id, task.get('name', ''),
            category, version, env_name, len(entries)
        )

        result = BaselineEntryModel.enter_from_task(
            task_id, category.strip(), version.strip(), env_name.strip(),
            entries, operator.strip()
        )
        return result

    @staticmethod
    def extract_entries_from_task(task_id, granularity='task_summary'):
        """
        从任务性能数据中提取录入条目（供前端预填参考）。

        参数:
          - granularity: 'task_summary' 或 'subtask_detail'

        返回: List[BaselineEntryItem]
        """
        task = TaskModel.get_by_id(task_id)
        if not task:
            raise ValueError(f'任务 {task_id} 不存在')

        task_name = task.get('name', f'task_{task_id}')

        # 从 task_nodes 表查询子任务数据（与前端 /api/tasks/<id>/status 相同数据源）
        from models.database import get_db_connection
        conn = get_db_connection()
        try:
            c = conn.cursor()
            c.execute("""SELECT tn.id, tn.status, COALESCE(nd.device_path, tn.devices) AS device, s.name as scenario_name,
                         tn.iops, tn.bw, tn.bw_read, tn.bw_write,
                         tn.lat_avg, tn.lat_99, tn.lat_999, tn.lat_9999, tn.lat_max,
                         tn.started_at, tn.finished_at,
                         tn.fio_bs, tn.fio_rw, tn.fio_iodepth, tn.runtime, tn.exec_order,
                         tn.scenario_id, tn.node_id,
                         CASE WHEN tn.fio_bs IS NOT NULL AND tn.fio_bs != '' THEN tn.fio_bs ELSE s.bs END as bs,
                         CASE WHEN tn.fio_rw IS NOT NULL AND tn.fio_rw != '' THEN tn.fio_rw ELSE s.rw END as rw,
                         CASE WHEN tn.fio_iodepth IS NOT NULL AND tn.fio_iodepth > 0 THEN tn.fio_iodepth ELSE s.iodepth END as iodepth,
                         COALESCE(tn.numjobs, s.numjobs, 1) as numjobs,
                         COALESCE(tn.rwmixread, s.rwmixread, 70) as rwmixread,
                         COALESCE(tn.size, s.size, '') as size,
                         COALESCE(tn.offset, s.offset, '') as offset,
                         COALESCE(tn.direct, s.direct, 1) as direct,
                         COALESCE(tn.time_based, s.time_based, 1) as time_based,
                         COALESCE(tn.extra_opts, s.extra_opts, '') as extra_opts,
                         COALESCE(tn.start_delay, s.ramp_time, 0) as start_delay,
                         n.name as node_name, n.host as node_host
                         FROM task_nodes tn
                         LEFT JOIN scenarios s ON tn.scenario_id = s.id
                         LEFT JOIN node_devices nd ON tn.device_id = nd.id
                         LEFT JOIN nodes n ON tn.node_id = n.id
                         WHERE tn.task_id=? AND (tn.scenario_id != 0 OR tn.fio_bs != '')
                         ORDER BY tn.exec_order, tn.id""", (task_id,))
            sub_tasks = [dict(r) for r in c.fetchall()]
        finally:
            conn.close()

        if not sub_tasks:
            return []

        from routes.tasks.task_detail import _compute_aggregation
        aggregated = _compute_aggregation(sub_tasks) if sub_tasks else None
        if not aggregated:
            return []

        entries = []
        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

        if granularity == 'task_summary':
            total = aggregated.get('total')
            if not total:
                return []
            entry = {
                'test_case': f'{task_name}_汇总',
                'iops': total.get('iops', 0),
                'bw_mbs': total.get('bw', 0),
                'lat_ms': round((total.get('lat_avg', 0) or 0) / 1000, 2),
                'lat_99_ms': round((total.get('lat_99', 0) or 0) / 1000, 2),
                'lat_999_ms': round((total.get('lat_999', 0) or 0) / 1000, 2),
                'lat_max_ms': round((total.get('lat_max', 0) or 0) / 1000, 2),
                'read_iops': total.get('iops_read', 0),
                'write_iops': total.get('iops_write', 0),
                'read_bw_mbs': total.get('bw_read', 0),
                'write_bw_mbs': total.get('bw_write', 0),
                'lat_p9999_ms': round(
                    (total.get('lat_9999', 0) or 0) / 1000, 2
                ),
                'iodepth': _extract_iodepth(sub_tasks),
                'perf_level': '单卷',
                'extra_data': json.dumps({
                    'task_id': task_id,
                    'task_name': task_name,
                    'entry_time': now_str,
                }, ensure_ascii=False),
            }
            entries.append(entry)
        elif granularity == 'subtask_detail':
            by_io_model = aggregated.get('by_io_model', [])
            for agg in by_io_model:
                # 去掉场景名前缀，只保留用例编号 (如 6VM_24VOL_1024k_100R0W_100%Rand_128D)
                full_label = agg.get('label', '')
                scenario_name = agg.get('scenario_name', '')
                if scenario_name and full_label.startswith(scenario_name + '_'):
                    test_case = full_label[len(scenario_name) + 1:]
                else:
                    test_case = full_label
                entry = {
                    'test_case': test_case,
                    'iops': agg.get('iops', 0),
                    'bw_mbs': agg.get('bw', 0),
                    'lat_ms': round((agg.get('lat_avg', 0) or 0) / 1000, 2),
                    'lat_99_ms': round((agg.get('lat_99', 0) or 0) / 1000, 2),
                    'lat_999_ms': round((agg.get('lat_999', 0) or 0) / 1000, 2),
                    'lat_max_ms': round(
                        (agg.get('lat_max', 0) or 0) / 1000, 2
                    ),
                    'read_iops': agg.get('iops_read', 0),
                    'write_iops': agg.get('iops_write', 0),
                    'read_bw_mbs': agg.get('bw_read', 0),
                    'write_bw_mbs': agg.get('bw_write', 0),
                    'lat_p9999_ms': round(
                        (agg.get('lat_9999', 0) or 0) / 1000, 2
                    ),
                    'iodepth': _extract_iodepth_for_group(sub_tasks, agg),
                    'perf_level': '单卷',
                    'extra_data': json.dumps({
                        'task_id': task_id,
                        'task_name': task_name,
                        'io_model': agg.get('base_label', ''),
                        'entry_time': now_str,
                    }, ensure_ascii=False),
                }
                entries.append(entry)

        logger.info(
            "提取录入条目: task_id=%s, granularity=%s, entries=%d",
            task_id, granularity, len(entries)
        )
        return entries


def _extract_iodepth(sub_tasks):
    """从子任务列表中提取 iodepth（取第一个非空值）"""
    for st in sub_tasks:
        iodepth = st.get('fio_iodepth')
        if iodepth is not None and str(iodepth).strip():
            try:
                return int(iodepth)
            except (TypeError, ValueError):
                pass
    return None


def _extract_iodepth_for_group(sub_tasks, agg):
    """从子任务列表中提取与 IO 模型分组匹配的 iodepth"""
    target_label = agg.get('base_label', '')
    for st in sub_tasks:
        iodepth = st.get('fio_iodepth')
        if iodepth is not None and str(iodepth).strip():
            try:
                return int(iodepth)
            except (TypeError, ValueError):
                pass
    return None
