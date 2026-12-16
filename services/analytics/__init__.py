# services/analytics/ package

from services.analytics.compare_service import CompareService
from services.analytics.data_quality_checker import DataQualityChecker
from services.analytics.clickhouse_client import ClickHouseClient, get_clickhouse_client
from services.analytics.scenario_expander import parse_multi_value, is_matrix_scenario, expand_scenario, get_combo_count, has_comma_residual, RW_LABELS, LABEL_TO_RW
from services.analytics.archive_service import ArchiveService
from services.analytics.baseline_compare import BaselineCompareService

# ReportService requires reportlab which may not be available on all deploy targets
try:
    from services.analytics.report_service import ReportService
except ImportError:
    ReportService = None
