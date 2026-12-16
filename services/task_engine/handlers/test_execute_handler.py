# -*- coding: utf-8 -*-
"""
测试执行 Handler

参照 Diskbench FioTestHandler: 按 IO 模型分组循环执行 FIO 测试。

包含：
- iostat 并发监控启动/停止
- 按 场景+IO模型 分组
- 循环执行各组（含 ThinkTime、取消/暂停检查）
- 将 all_results / group_errors 写入 ctx 供后续 Handler 使用

通过 ctx.get('engine') 获取 TaskEngine 引用，调用 engine._run_subtask_group()。
"""
import time
from collections import defaultdict

from services.task_engine.handlers.base import Handler
from models.database import get_db_connection
from models.task import TaskModel
from models.task_node import TaskNodeModel
from services.monitoring.iostat_collector import IostatCollector
from services.task_engine.utils import build_model_label

import logging
_handler_logger = logging.getLogger(__name__)

TASK_STOPPING_STATES = ('cancelling', 'cancelled', 'pausing', 'paused',
                        'stopping', 'force_stopping', 'force_stopped')
TASK_CANCEL_STATES = ('cancelling', 'cancelled', 'stopping',
                      'force_stopping', 'force_stopped')


class TestExecuteHandler(Handler):
    name = 'test_execute'
    description = '按 IO 模型分组执行 FIO 测试'

    def execute(self, ctx):
        engine = ctx.get('engine')
        task_id = ctx.task_id
        sub_tasks = ctx.sub_tasks

        # --- 暂停/停止/取消状态检查 ---
        # 必须检查所有停止状态，不能只检查 pausing/paused
        # 否则停止操作设置的状态会被下面的 update_status('running') 覆盖
        current_status = TaskModel.get_status_by_id(task_id)
        if current_status in TASK_STOPPING_STATES:
            ctx.log(f'预检查完成，但任务状态为 {current_status}，停止执行')
            if current_status in ('pausing', 'paused'):
                TaskModel.update_status(task_id, 'paused')
            ctx.set('all_results', [])
            ctx.set('group_errors', [])
            return

        now_str = __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        TaskModel.update_status(task_id, 'running')
        ctx.log(f'前置检查通过，开始执行 {len(sub_tasks)} 个子任务')

        # --- iostat 并发监控启动 ---
        node_groups = defaultdict(list)
        for st in sub_tasks:
            node_groups[st['node_id']].append(st)

        iostat_collectors = {}
        for nid, group in node_groups.items():
            devices = []
            for st in group:
                if st.get('device'):
                    for d in st['device'].split(','):
                        d = d.strip().replace('/dev/', '')
                        if d and d not in devices:
                            devices.append(d)
            if devices:
                try:
                    # 从 group 中提取第一个 task_node_id 作为默认值
                    default_tn_id = group[0].get('id', 0) if group else 0
                    collector = IostatCollector(
                        task_id=task_id,
                        node_info=group[0],
                        target_devices=devices,
                        default_task_node_id=default_tn_id,
                    )
                    # 不启动独立线程（会因跳板机 MaxSessions 限制失败）
                    # 改为在 executor 中复用 FIO 的 SSH 连接启动和读取
                    # collector.start()  # 注释掉独立线程模式
                    iostat_collectors[nid] = collector
                    ctx.log(f'[iostat] 节点 {group[0]["host"]} (node_id={nid}) 采集器已创建，设备: {devices}')
                except Exception as e:
                    ctx.log(f'[iostat] 节点 {group[0]["host"]} 启动失败（不影响 FIO）: {e}')
        engine._iostat_collectors = iostat_collectors

        # --- 按 场景+IO模型 分组 ---
        io_model_groups = {}
        for st in sub_tasks:
            key = (st['scenario_id'], st['fio_bs'], st['fio_rw'],
                   str(st.get('fio_iodepth', 0) or 0),
                   st.get('scenario_numjobs', 1) or 1)
            if key not in io_model_groups:
                io_model_groups[key] = []
            io_model_groups[key].append(st)

        all_results = []
        group_errors = []

        def _group_sort_key(k):
            group = io_model_groups[k]
            min_exec_order = min(st.get('exec_order', 0) or 0 for st in group)
            return (min_exec_order, k)

        sorted_keys = sorted(io_model_groups.keys(), key=_group_sort_key)

        for group_idx, key in enumerate(sorted_keys):
            # --- 取消/暂停状态检查 ---
            try:
                conn_chk = get_db_connection()
                task_status = TaskModel.get_status_by_id(task_id)
                conn_chk.close()
                if task_status and task_status in TASK_STOPPING_STATES:
                    ctx.log(f'任务状态为 {task_status}，停止调度剩余 IO 模型组')
                    if task_status in TASK_CANCEL_STATES:
                        remaining_ids = []
                        for k2 in sorted_keys[group_idx:]:
                            remaining_ids.extend(st['id'] for st in io_model_groups[k2])
                        if remaining_ids:
                            TaskNodeModel.cancel_by_task_and_ids(task_id, remaining_ids)
                    break
            except Exception as e:
                ctx.log(f'检查任务状态异常（继续执行）: {e}')

            group = io_model_groups[key]
            scenario_id, bs, rw, iodepth_str, numjobs = key

            # --- ThinkTime ---
            if group_idx > 0:
                think_time = int(group[0].get('scenario_think_time', 0) or 0)
                task_think = 0
                try:
                    conn2 = get_db_connection()
                    row = conn2.execute('SELECT think_time FROM tasks WHERE id = ?', (task_id,)).fetchone()
                    conn2.close()
                    task_think = int(row['think_time'] or 0) if row else 0
                except Exception as e:
                    _handler_logger.warning(f'[test_execute] think_time lookup: {str(e)[:80]}')
                effective_think = max(think_time, task_think)
                if effective_think > 0:
                    ctx.log(f'ThinkTime: 等待 {effective_think}s（场景={think_time}s, 任务={task_think}s）让缓存冷却...')
                    remaining = effective_think
                    while remaining > 0:
                        chunk = min(5, remaining)
                        time.sleep(chunk)
                        remaining -= chunk
                        try:
                            conn_chk2 = get_db_connection()
                            ts2 = conn_chk2.execute('SELECT status FROM tasks WHERE id = ?', (task_id,)).fetchone()
                            conn_chk2.close()
                            if ts2 and ts2['status'] in TASK_STOPPING_STATES:
                                ctx.log(f'ThinkTime 被中断：任务状态={ts2["status"]}')
                                break
                        except Exception as e:
                            _handler_logger.warning(f'[test_execute] status check: {str(e)[:80]}')

            scenario_name = group[0].get('scenario_name', f'场景{scenario_id}')
            model_label = build_model_label(group, bs, rw, iodepth_str) if bs and rw else f'组{group_idx}'

            group_names = [f'{st["scenario_name"]}@{st["device"]}' for st in group]
            ctx.log(f'执行 [{scenario_name}] IO模型 [{model_label}] ({len(group)} 个子任务): {", ".join(group_names)}')

            try:
                group_results = engine._run_subtask_group(task_id, group)
                all_results.extend(group_results)
            except Exception as e:
                error_msg = str(e)
                ctx.log(f'IO 模型 [{model_label}] 执行失败: {error_msg}')
                group_errors.append(f'{model_label}: {error_msg}')

                for st in group:
                    try:
                        current = TaskNodeModel.get_by_id(st['id'])
                        if current and current.get('status') not in ('completed', 'failed'):
                            TaskNodeModel.update_status(st['id'], 'failed')
                    except Exception as e:
                        _handler_logger.warning(f'[test_execute] status update: {str(e)[:80]}')
                continue

        # --- iostat 停止采集 ---
        if hasattr(engine, '_iostat_collectors') and engine._iostat_collectors:
            for nid, ic in engine._iostat_collectors.items():
                try:
                    ic.stop_remote()
                    ic.stop()
                    ctx.log(f'[iostat] 节点 node_id={nid} 采集完成，共 {ic._sample_count} 个样本')
                except Exception as e:
                    ctx.log(f'[iostat] 节点 node_id={nid} 停止异常（不影响结果）: {e}')
            engine._iostat_collectors = {}

        # --- 将结果写入 ctx 供后续 Handler 使用 ---
        ctx.set('all_results', all_results)
        ctx.set('group_errors', group_errors)

        # 如果有组失败，抛出异常让 HandlerChain 记录 FAILED 状态
        # 但 on_failure() 返回 'skip'，不阻塞后续聚合和清理
        if group_errors:
            raise Exception('; '.join(group_errors))

    def on_failure(self):
        return 'skip'