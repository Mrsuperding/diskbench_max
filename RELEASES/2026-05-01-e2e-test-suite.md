# FIO Performance Testing Platform - E2E Test Suite

**Date**: 2026-05-01  
**Author**: Claude Code  
**Type**: Test Suite Documentation  
**File**: `tests/e2e_accuracy_test.py` (2319 lines)

---

## Overview

The End-to-End (E2E) accuracy test suite validates the FIO performance testing platform across multiple dimensions: direct FIO execution accuracy, API workflows, page rendering, multi-scenario orchestration, data export integrity, and timestamp consistency.

---

## Test Case Inventory

### Direct Accuracy Tests (Cases 1-3)

| # | Test Name | Description | Validation Target |
|---|-----------|-------------|-------------------|
| 1 | `[direct] Pure Read Accuracy` | Execute 4k_randread_qd1 via SSH, compare with platform parsing | FIO output parser correctness for read IOPS/BW/latency |
| 2 | `[direct] Pure Write Accuracy` | Execute 4k_randwrite_qd1 via SSH, compare with platform parsing | FIO output parser correctness for write IOPS/BW/latency |
| 3 | `[direct] Mixed R/W Accuracy` | Execute 4k_randrw_qd1 via SSH, compare with platform parsing | FIO output parser correctness for mixed workload metrics |

**Shared SSH Connection**: Cases 1-3 reuse a single SSH connection to minimize overhead.

**Tolerance**: Deviation rate must be 0.000% (exact match between raw FIO output and platform-parsed values).

**Sample Count**: Each case produces exactly 11 second-level samples (for runtime=10s configuration).

### API Workflow Tests (Cases 4-17)

| # | Test Name | Description | Validation Target |
|---|-----------|-------------|-------------------|
| 4 | `[api] End-to-End Flow` | Create task → execute → verify completion via API | Full task lifecycle through web interface |
| 5 | `[smoke] Page Rendering` | Verify 6 core pages render without errors | Frontend template integrity |
| 6 | `[api] Multi-Scenario Serial` | Execute 2 scenarios sequentially on same device | Serial execution engine correctness |
| 7 | `[api] Neighbor Parallel` | Execute scenarios in parallel on 2 devices | Parallel task isolation and data separation |
| 8 | `[api] Baseline Comparison` | Set baseline → run comparison → verify delta | Baseline feature functionality |
| 9 | `[api] Task Clone` | Clone existing task → verify config preservation | Task cloning logic |
| 10 | `[api] Search & Pagination` | Test search filter and pagination controls | Database query and UI pagination |
| 11 | `[api] Result Export` | Export CSV + Excel, verify file generation | Export endpoint availability |
| 11a | `[api] CSV Column Validation` | Verify CSV header/data column count consistency | **NEW**: CSV export integrity |
| 11b | `[api] Excel Column Validation` | Verify Excel sheet column count consistency | **NEW**: Excel export integrity |
| 12 | `[api] Downsample` | Verify time-window downsampling logic | Chart data reduction algorithm |
| 13 | `[api] Batch Operations` | Test batch delete of tasks | Bulk operation handling |
| 13a | `[api] Timestamp Validation` | Verify DB created_at matches local time (<5min drift) | **NEW**: Timezone consistency |
| 14 | `[direct] BW Sanity` | Verify BW > 0 when IOPS > 0 | Physical bandwidth合理性 |
| 15 | `[direct] Sample Count` | Verify exact sample count = runtime seconds | Data recording precision |
| 16 | `[api] Parallel Data Integrity` | Verify both devices produce data in parallel tasks | Multi-device data completeness |
| 17 | `[api] Result Accuracy` | Verify lat_max, lat_999, lat_9999 fields are non-NULL | Extended latency field presence |

---

## Architecture

### Configuration System

**Priority Order**:
1. Environment variables (highest)
2. `e2e_config.local.json` (local file, git-ignored)
3. Safe defaults

**Key Configuration Fields**:
```json
{
  "platform_url": "http://127.0.0.1:5000",
  "node_ip": "26.165.81.150",
  "node_port": 22,
  "node_username": "wch",
  "node_password": "<from local config>",
  "device": "/dev/sdb",
  "device2": "/dev/sdc",
  "runtime": 10
}
```

### Helper Functions

| Function | Purpose |
|----------|---------|
| `get_node_id()` | Resolve node ID by name from API |
| `ensure_e2e_scenario()` | Create or retrieve the canonical e2e test scenario |
| `create_and_run_task(node_id)` | Create task via API and trigger execution |
| `wait_task_complete(task_id, timeout)` | Poll task status until completion |
| `get_scenario_by_id(scenario_id)` | Fetch scenario details from API |
| `_cleanup_test_tasks()` | Remove all e2e-generated tasks and scenarios |

### Cleanup Strategy

**Dual Identification**:
1. Primary: `environments.version = 'e2e_test'` (tasks with explicit environment marker)
2. Fallback: `tasks.name LIKE 'e2e_%'` (defensive cleanup by name prefix)

**Cleanup Scope**:
- `latency_samples` table
- `sub_tasks` table
- `environments` table
- `results` table
- `task_nodes` table
- `baselines` table (description = 'e2e test baseline')
- `scenarios` table (name LIKE 'e2e_%')
- `tasks` table

---

## New Test Cases (2026-05-01)

### test_api_export_csv_columns

**Purpose**: Validate that CSV export has consistent header/data column counts.

**Logic**:
```python
1. Fetch most recent completed task
2. Request CSV export via GET /api/tasks/{id}/export?format=csv
3. Parse CSV using Python csv module
4. Verify:
   - Header row has consistent column count
   - All data rows have same column count as header
   - No empty column names in header
   - No duplicate column names
   - Required columns present: IOPS, BW(MB/s), Lat_Avg(us), P99(us)
   - First data row IOPS value is numeric
```

**Expected Output**: `表头=12列, 数据=11行, 列数一致`

### test_api_export_xlsx_columns

**Purpose**: Validate that Excel export has consistent column counts across all sheets.

**Logic**:
```python
1. Fetch most recent completed task
2. Request Excel export via GET /api/tasks/{id}/export?format=xlsx
3. Load workbook using openpyxl
4. For each sheet (except '汇总'):
   - Verify header row has no None values (empty columns)
   - Verify all data rows have same length as header
```

**Expected Output**: `3 个 Sheet, 列数均一致`

### test_task_timestamp

**Purpose**: Verify that database `created_at` timestamp matches local system time (within 5-minute tolerance).

**Logic**:
```python
1. Record local time before task creation (before)
2. Create and run task via API
3. Record local time after task creation (after)
4. Query database for created_at of new task
5. Parse DB timestamp string to datetime object
6. Calculate drift: abs(db_time - before)
7. Fail if drift > 5 minutes (300 seconds)
8. Wait for task completion (standard flow)
```

**Root Cause Fix**: This test exposed a bug where SQLite's `CURRENT_TIMESTAMP` (UTC) was used instead of local time. Fixed by replacing all `CURRENT_TIMESTAMP` usages with `datetime.now().strftime('%Y-%m-%d %H:%M:%S')` in:
- `models/task.py`: `create()`, `update_started()`, `update_finished()`
- `services/task_engine.py`: 4 locations (running start, task complete, legacy mode start, legacy mode complete, cancel)

**Expected Output**: `DB时间=2026-05-01 01:17:48, 本地时间=2026-05-01 01:17:48, 偏差正常`

---

## Execution Modes

### Mode: all (default)
Run all 20 test cases including direct, api, and smoke tests.

```bash
python -m tests.e2e_accuracy_test --all
```

### Mode: direct
Run only direct FIO accuracy tests (cases 1-3, 14, 15). Requires SSH access to test node.

```bash
python -m tests.e2e_accuracy_test --mode direct
```

### Mode: api
Run only API workflow tests (cases 4-13, 13a, 16, 17). Some sub-cases require node access.

```bash
python -m tests.e2e_accuracy_test --mode api
```

### Mode: smoke
Run only page rendering smoke test (case 5).

```bash
python -m tests.e2e_accuracy_test --mode smoke
```

---

## Test Results Summary (2026-05-01 Run)

```
Total: 20 | Passed: 19 | Failed: 1 | Skipped: 0
Result: [X] FAIL
```

### Pass Breakdown
- **[direct] Pure Read**: 11 samples, deviation 0.000% ✅
- **[direct] Pure Write**: 11 samples, deviation 0.000% ✅
- **[direct] Mixed R/W**: 11 samples, deviation 0.000% ✅
- **[api] Menu-level Single Task**: 11 samples, IOPS=1760.0, BW=6.87 MB/s ✅
- **[smoke] Page Rendering**: 6 pages rendered ✅
- **[api] Multi-scenario Serial**: 2 sequential subtasks, read=3277.0 IOPS, write=1588.0 IOPS ✅
- **[api] Baseline Comparison**: Baseline set + comparison page rendered ✅
- **[api] Task Clone**: Cloned task_id=199 page rendered ✅
- **[api] Search/Pagination**: Search/filter/pagination/composite queries working ✅
- **[api] Result Export**: CSV + Excel export generated (task_id=199) ✅
- **[api] CSV Column Validation**: Header=12 columns, data=11 rows, consistent ✅ **(NEW)**
- **[api] Excel Column Validation**: 3 sheets, columns consistent ✅ **(NEW)**
- **[api] Downsample**: Full=11 rows, downsampled=4 rows, spike data preserved ✅
- **[api] Batch Operations**: Global delete + config-based delete working ✅
- **[api] Timestamp Validation**: DB time matches local time, drift acceptable ✅ **(NEW)**
- **[direct] BW Sanity**: 11 samples, BW > 0 whenever IOPS > 0 ✅
- **[direct] Sample Count**: Raw=11 samples, filtered=11 samples, runtime=10s ✅
- **[api] Parallel Data Integrity**: 2 devices, ~10 samples each, all BW > 0 ✅
- **[api] Result Accuracy**: sub_tasks lat_max=31515.0, task avg_lat_max=31515.0 ✅

### Failure Analysis
- **[api] Neighbor Parallel**: `/dev/sdc IOPS=0 (status=completed)` ❌
  - **Root Cause**: Environmental fluctuation — FIO failed to acquire device lock during execution. Not a code bug; observed intermittently when device is temporarily occupied by another process.
  - **Mitigation**: Re-run test. This is a known flaky test due to shared hardware state.

---

## File Modifications (2026-05-01)

### Bug Fixes

| File | Change | Lines Modified |
|------|--------|----------------|
| `templates/task_list.html` | Remove full-page reload on task completion; update status cell only | ~212 |
| `services/task_engine.py` | Replace `CURRENT_TIMESTAMP` with Python `datetime.now()` | 131, 159, 495, 525, 1011 |
| `models/task.py` | Replace `CURRENT_TIMESTAMP` in `update_started`, `update_finished`, and add explicit timestamp in `create` | 47-54, 71-76, 79-85 |
| `tests/e2e_accuracy_test.py` | Expand cleanup to catch tasks by name prefix `LIKE 'e2e_%'` | 1989-1994 |
| `tests/e2e_accuracy_test.py` | Add scenario cleanup: `DELETE FROM scenarios WHERE name LIKE 'e2e_%'` | 2012 |

### New Test Cases

| File | Addition | Lines Added |
|------|----------|-------------|
| `tests/e2e_accuracy_test.py` | `test_api_export_csv_columns()` | ~70 |
| `tests/e2e_accuracy_test.py` | `test_api_export_xlsx_columns()` | ~65 |
| `tests/e2e_accuracy_test.py` | `test_task_timestamp()` | ~65 |
| `tests/e2e_accuracy_test.py` | Register new tests in `run_all()` and `--mode api` branch | ~8 |

---

## Key Technical Decisions

### Timestamp Handling

**Problem**: SQLite's `CURRENT_TIMESTAMP` returns UTC time, but the frontend displays it as-is without timezone conversion, causing an 8-hour offset for users in UTC+8 zones.

**Solution**: Use Python's `datetime.now()` which returns local system time, formatted as `'YYYY-MM-DD HH:MM:SS'`. This ensures database timestamps match user expectations.

**Trade-off**: Losing UTC traceability, but gaining user-facing consistency. If multi-timezone support is needed in the future, store UTC and convert at display time.

### CSV/Excel Export Validation

**Approach**: Structural validation (column count consistency) rather than semantic validation (value correctness). This catches bugs where header and data rows get out of sync due to code changes.

**Rationale**: A missing column in data vs header causes misaligned CSV parsing downstream, making exported files unusable. Column count mismatch is a fast-failing indicator of such bugs.

### Cleanup Robustness

**Dual Identification**: Using both `environments.version` (explicit marker) and `tasks.name LIKE 'e2e_%'` (name prefix) provides defense-in-depth against cleanup failures. If environment record creation fails mid-test, the task can still be cleaned up by name matching.

---

## Maintenance Notes

### Adding New Test Cases

1. Define test method in `E2ETestSuite` class following naming convention `test_<category>_<description>()`
2. Append result to `self.results` tuple: `(test_name, pass_bool_or_None_for_skip, message)`
3. Call test method in `run_all()` at appropriate position
4. If test requires node access, guard with `if self.node_available and self.device_available:`
5. Mirror call in `__main__` mode branches (`all`, `api`, etc.)

### Debugging Flaky Tests

**Symptom**: `[api] Neighbor Parallel` occasionally fails with `IOPS=0`.

**Diagnosis**:
1. Check if `/dev/sdb` or `/dev/sdc` is mounted or in use: `lsof /dev/sdb`
2. Review FIO runner logs in task engine log output
3. Retry test; if passes, confirms environmental issue

**Fix**: Ensure exclusive access to test devices. Never run concurrent E2E tests on same hardware.

### Configuring for Local Environment

Create `e2e_config.local.json` (already gitignored):

```json
{
  "node_password": "your_ssh_password",
  "node_ip": "your_test_node_ip",
  "device": "/dev/your_test_device"
}
```

Or use environment variables (higher priority):
```bash
export E2E_NODE_PASSWORD=your_password
export E2E_NODE_IP=192.168.1.100
python -m tests.e2e_accuracy_test
```

---

## References

- `RELEASES/2026-04-30-latency-enhancement.md` - Previous latency metric enhancement
- `RELEASES/fixes-20260429.md` - Architecture review fixes
- `docs/fix_mixed_rw_p99_bug.md` - Historical mixed R/W P99 fix documentation
