# -*- coding: utf-8 -*-
"""
业务逻辑服务包

子包结构：
  services.fio         - FIO 相关（解析器、采集器、部署、配置）
  services.ssh         - SSH 连接管理
  services.monitoring  - 监控（设备锁、watchdog、节点健康、iostat）
  services.analytics   - 分析（对比、质量检查、ClickHouse、报告、场景展开、归档）
  services.task_engine - 任务引擎（编排、执行、采集、清理）
"""

# 兼容旧 import 路径：from services.xxx import YYY
# 新代码应使用：from services.fio.xxx import YYY

# fio 子包
from services.fio.config import (
    FIO_HIST_COARSENESS, FIDELITY_P99_THRESHOLD, FIDELITY_P999_THRESHOLD,
    FIO_LOG_AVG_MSEC, FIO_LOG_HIST_MSEC, FIO_LOG_WINDOW_VALUE,
    IOSTAT_ENABLED, IOSTAT_INTERVAL, FIO_EXPECTED_VERSION,
    FIO_BINARY_DIR, FIO_REMOTE_PATH,
)
from services.fio.deployer import FioDeployer
from services.fio.installer import (
    get_project_root, check_and_install_fio, FIO_BINARIES,
    LIBAIO_PACKAGES, REMOTE_FIO_PATH,
)
from services.fio.service import FioService
from services.fio.v3_collector import FioV3Collector
from services.fio.v3_parser import FioV3Parser, fio_bucket_ranges, calc_percentiles
from services.fio.log_parser import FioLogParser
from services.fio.latency_parser import LatencyParser

# ssh 子包
from services.ssh.service import SSHService

# monitoring 子包
from services.monitoring.device_lock import DeviceLockManager, get_device_lock_manager
from services.monitoring.watchdog import TaskWatchdog
from services.monitoring.node_health import (
    NodeHealthService, HEALTH_CHECK_INTERVAL, HEALTH_CHECK_TIMEOUT,
    OFFLINE_THRESHOLD, MAX_CONCURRENT_CHECKS,
)
from services.monitoring.iostat_collector import IostatCollector
from services.monitoring.iostat_parser import parse_iostat_output, detect_iostat_capabilities

# analytics 子包
from services.analytics.compare_service import CompareService
from services.analytics.data_quality_checker import DataQualityChecker
from services.analytics.clickhouse_client import ClickHouseClient, get_clickhouse_client
try:
    from services.analytics.report_service import ReportService
except ImportError:
    ReportService = None
from services.analytics.scenario_expander import (
    parse_multi_value, is_matrix_scenario, expand_scenario,
    get_combo_count, has_comma_residual, RW_LABELS, LABEL_TO_RW,
)
from services.analytics.archive_service import ArchiveService

# task_engine 子包
from services.task_engine.orchestrator import TaskEngine
from services.task_rerun_service import TaskRerunService

__all__ = [
    # fio
    'FIO_HIST_COARSENESS', 'FIDELITY_P99_THRESHOLD', 'FIDELITY_P999_THRESHOLD',
    'FIO_LOG_AVG_MSEC', 'FIO_LOG_HIST_MSEC', 'FIO_LOG_WINDOW_VALUE',
    'IOSTAT_ENABLED', 'IOSTAT_INTERVAL', 'FIO_EXPECTED_VERSION',
    'FIO_BINARY_DIR', 'FIO_REMOTE_PATH',
    'FioDeployer', 'FioService', 'FioV3Collector', 'FioV3Parser',
    'fio_bucket_ranges', 'calc_percentiles', 'FioLogParser', 'LatencyParser',
    'get_project_root', 'check_and_install_fio', 'FIO_BINARIES',
    'LIBAIO_PACKAGES', 'REMOTE_FIO_PATH',
    # ssh
    'SSHService',
    # monitoring
    'DeviceLockManager', 'get_device_lock_manager', 'TaskWatchdog',
    'NodeHealthService', 'HEALTH_CHECK_INTERVAL', 'HEALTH_CHECK_TIMEOUT',
    'OFFLINE_THRESHOLD', 'MAX_CONCURRENT_CHECKS',
    'IostatCollector', 'parse_iostat_output', 'detect_iostat_capabilities',
    # analytics
    'CompareService', 'DataQualityChecker', 'ClickHouseClient',
    'get_clickhouse_client', 'ReportService', 'parse_multi_value',
    'is_matrix_scenario', 'expand_scenario', 'get_combo_count', 'has_comma_residual',
    'RW_LABELS', 'LABEL_TO_RW', 'ArchiveService',
    # task_engine
    'TaskEngine',
    # task_rerun
    'TaskRerunService',
]
