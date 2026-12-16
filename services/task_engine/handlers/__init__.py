# -*- coding: utf-8 -*-
"""
Handler Chain 框架

参照 Diskbench 责任链模式，将任务执行拆分为独立 Handler，
每个 Handler 负责一个阶段，可插拔、可配置、可追踪状态。

Handler 执行顺序（对应 Diskbench Handler Chain）:
  1. InitHandler           — TaskBeginHandler: 初始化目录和日志
  2. PreCheckHandler       — WaitForEnvHandler: 前置检查（SSH/部署/版本/设备）
  3. SysinfoHandler        — PreparePerfmonHost: 系统信息采集
  4. PreconditionHandler   — FlushCacheHandler: 预写满盘
  5. TestExecuteHandler    — FioTestHandler: 执行 FIO 测试
  6. CollectHandler        — Parser: 数据采集与解析
  7. ThinkTimeHandler      — ThinkTimeHandler: 指标间思考时间
  8. CleanupHandler        — CleanHandler: 清理环境
  9. CompleteHandler       — TaskCompleteHandler: 释放资源、更新状态
"""
from services.task_engine.handlers.base import Handler, HandlerContext, HandlerChain

__all__ = ['Handler', 'HandlerContext', 'HandlerChain']
