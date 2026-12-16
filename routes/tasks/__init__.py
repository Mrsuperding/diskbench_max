# -*- coding: utf-8 -*-
"""
任务路由子包

将原 tasks.py 按功能域拆分为 6 个子模块：
  - task_create   : 任务创建（GET/POST /tasks/create, clone_params）
  - task_detail   : 任务详情/列表（GET /tasks, GET /tasks/<id>）
  - task_lifecycle: 生命周期管理（DELETE, batch_delete, cancel）
  - task_subtask  : 子任务操作（retry_failed, rerun, batch_rerun）
  - task_charts   : 图表/监控数据（latency_data, matrix_data, iostat_data, status, device_status）
  - task_export   : 导出/报告（export, report）
"""
from flask import Blueprint

tasks_bp = Blueprint('tasks', __name__)

# 导入各子模块以注册路由
from . import task_create
from . import task_detail
from . import task_lifecycle
from . import task_subtask
from . import task_charts
from . import task_export
