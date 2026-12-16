# FIO 性能测试平台 - E2E 测试场景详细文档

本文档详细描述 `e2e_accuracy_test.py` 脚本中每个测试用例的测试目标、执行步骤、调用接口和通过条件。

---

## 运行方式

```bash
# 全量测试（默认）
python -m tests.e2e_accuracy_test --all

# 仅 Direct 模式（解析器准确性）
python -m tests.e2e_accuracy_test --mode direct

# 仅 API 模式（端到端流程）
python -m tests.e2e_accuracy_test --mode api

# 仅 Smoke 模式（页面渲染冒烟）
python -m tests.e2e_accuracy_test --mode smoke

# 指定场景名称（仅 direct 模式，默认跑三个场景）
python -m tests.e2e_accuracy_test --scenario 4k_randread_qd1
```

### 环境变量要求

API/Direct 模式需要以下环境变量：

| 变量名 | 说明 | 示例值 |
|--------|------|--------|
| `E2E_NODE_IP` | 测试节点 IP | `192.168.1.100` |
| `E2E_NODE_USERNAME` | SSH 用户名 | `root` |
| `E2E_NODE_PASSWORD` | SSH 密码 | `<password>` |
| `E2E_DEVICE` | 主测试设备路径 | `/dev/sda` |
| `E2E_DEVICE2` | 第二个设备路径（可选，用于并行/扰邻测试） | `/dev/sdb` |

---

## 测试用例详细说明

### 1. [direct] 纯读准确性 (4k_randread_qd1)

**源文件**: `tests/test_direct.py` - `DirectTests.test_direct_accuracy()`

**测试目标**: 验证平台解析器 (`LatencyParser`) 与独立参考解析器 (`parse_raw_fio_output`) 对同一份 FIO interval 文本输出的逐秒数据一致性。确保平台解析逻辑没有偏差。

**前置条件**:
- 节点 SSH 可达
- 测试设备存在（如 `/dev/sda`）
- 场景 `4k_randread_qd1` 在数据库中存在

**测试步骤**:
1. 从数据库读取场景 `4k_randread_qd1` 的配置（bs, rw, iodepth, numjobs, runtime）
2. 通过 SSH 连接到测试节点
3. 生成 FIO jobfile 并写入 `/tmp/e2e_4k_randread_qd1.fio`
4. 执行 FIO 命令：`fio <jobfile> --status-interval=1 --percentile_list=99:99.9:99.99 > /tmp/e2e_..._interval.txt 2>&1`
5. 等待 FIO 执行完成（超时 = runtime + 60s）
6. 读取 FIO 输出的 interval 文本
7. **平台解析器**: 调用 `LatencyParser.parse_interval_file(raw_text)` 得到 `platform_data`
8. **独立解析器**: 调用 `parse_raw_fio_output(raw_text)` 得到 `node_data`（作为基准参考）
9. 逐秒对比两个解析结果的 7 个指标：IOPS, BW, lat_avg, lat_p99, lat_p999, lat_p9999, lat_max
10. 计算最大相对差异百分比：`max_diff = max(|platform_val - node_val| / |node_val| * 100)`

**判定标准**:
- 通过: `max_diff < 0.1%`
- 失败: `max_diff >= 0.1%`

**关键代码位置**:
- `tests/test_direct.py:23-153`

---

### 2. [direct] 纯写准确性 (4k_randwrite_qd1)

**源文件**: `tests/test_direct.py` - `DirectTests.test_direct_accuracy()`

**测试目标**: 同上，针对纯写场景 `4k_randwrite_qd1`。

**前置条件**: 同用例 1，场景改为 `4k_randwrite_qd1`。

**测试步骤**: 同用例 1，场景名称改为 `4k_randwrite_qd1`。

**判定标准**: 同用例 1。

**关键代码位置**:
- `tests/test_direct.py:23-153`

---

### 3. [direct] 混合读写准确性 (4k_randrw_qd1)

**源文件**: `tests/test_direct.py` - `DirectTests.test_direct_accuracy()`

**测试目标**: 同上，针对混合读写场景 `4k_randrw_qd1`。

**前置条件**: 同用例 1，场景改为 `4k_randrw_qd1`。

**测试步骤**: 同用例 1，场景名称改为 `4k_randrw_qd1`。

**判定标准**: 同用例 1。

**关键代码位置**:
- `tests/test_direct.py:23-153`

---

### 4. [api] 端到端流程

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_api_e2e()`

**测试目标**: 验证从任务创建 → 提交执行 → 等待完成 → 查询秒级数据的完整 API 链路。确保任务能正常执行且返回的数据合理。

**前置条件**: 同用例 1。

**测试步骤**:
1. 调用 `get_node_id()` 获取或创建测试节点 ID
2. 调用 `ensure_e2e_scenario()` 获取 E2E 专用场景 ID（runtime 固定为 TEST_CONFIG['runtime']）
3. 调用 `create_and_run_task(node_id)` 创建并提交任务：
   - 内部调用 `TaskModel.create()`, `SubTaskModel.create()`, `EnvironmentModel.create()`
   - 调用 `TaskEngine.submit(task_id)` 启动任务
4. 从 API 获取场景实际 runtime：`GET /api/scenarios/<id>`（或直接查库）
5. 调用 `wait_task_complete(task_id, timeout=runtime+300)` 轮询任务状态：
   - 每 3 秒调用 `GET /api/tasks/<task_id>/status`
   - 直到 status 为 `completed`/`failed`/`cancelled` 或超时
6. 调用 `get_platform_data(task_id)` 获取秒级数据：
   - `GET /api/tasks/<task_id>/latency_data?max_points=99999`
7. 验证数据：
   - 数据条数 >= runtime * 0.8
   - 前 5 秒每条数据的 IOPS > 0, BW > 0, lat_avg > 0
   - P99 >= lat_avg（数学上 P99 是第 99 百分位，不应低于均值）

**判定标准**:
- 通过: 所有检查项均满足
- 失败: 任一检查项不满足，记录具体原因

**关键代码位置**:
- `tests/test_api_workflow.py:31-89`
- `tests/e2e_helpers.py:234-253` (create_and_run_task)
- `tests/e2e_helpers.py:279-305` (wait_task_complete)
- `tests/e2e_helpers.py:308-315` (get_platform_data)

---

### 5. [smoke] 页面渲染

**源文件**: `tests/test_smoke.py` - `SmokeTests.test_smoke_pages()`

**测试目标**: 验证平台核心前端页面能否正常渲染（HTTP 200）。

**前置条件**: 无（只需平台服务运行）。

**测试步骤**:
1. 依次访问以下页面，检查 HTTP 状态码是否为 200：
   - `GET /` - 首页
   - `GET /nodes` - 节点管理
   - `GET /scenarios` - 场景管理
   - `GET /tasks/create` - 发起测试
   - `GET /tasks` - 任务列表
   - `GET /baselines` - 基线管理

**判定标准**:
- 通过: 所有页面返回 200
- 失败: 任一页面返回非 200 或抛出异常

**关键代码位置**:
- `tests/test_smoke.py:18-51`

---

### 5b. [smoke] 任务列表字段完整性

**源文件**: `tests/test_smoke.py` - `SmokeTests.test_task_list_fields()`

**测试目标**: 验证任务列表页显示了完整的延迟指标列（P99.9, P99.99, Max）。

**前置条件**: 无。

**测试步骤**:
1. `GET /tasks` 获取任务列表页 HTML
2. 检查 HTML 中是否包含字符串 `P99.9`, `P99.99`, `Max`

**判定标准**:
- 通过: 三个列名均存在于 HTML 中
- 失败: 缺少任一班列名

**关键代码位置**:
- `tests/test_smoke.py:53-77`

---

### 6. [api] 多场景串行

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_api_serial_multi_scenario()`

**测试目标**: 验证两个子任务按 exec_order 顺序串行执行（先读后写）。

**前置条件**: 同用例 1。

**测试步骤**:
1. 获取场景 `4k_randread_qd1` 和 `4k_randwrite_qd1` 的 ID
2. 获取节点 ID
3. 创建任务，添加两个子任务：
   - 子任务 1: read_scenario, device, exec_order=0
   - 子任务 2: write_scenario, device, exec_order=1
4. 调用 `TaskEngine.submit(task_id)` 启动任务
5. 等待任务完成（timeout = read_runtime + write_runtime + 240s）
6. 查询子任务：`SubTaskModel.get_by_task_id(task_id)`
7. 验证：
   - 子任务数量 = 2
   - 每个子任务 status = `completed`
   - 每个子任务 IOPS > 0
   - 两个子任务场景名称不同
   - 两个子任务 exec_order 不同

**判定标准**:
- 通过: 所有检查项均满足
- 失败: 任一检查项不满足

**关键代码位置**:
- `tests/test_api_workflow.py:229-301`

---

### 7. [api] 扰邻并行

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_api_neighbor_parallel()`

**测试目标**: 验证两个子任务在不同设备上以相同 exec_order 并行执行。

**前置条件**:
- 同用例 1
- 配置了第二个设备 `E2E_DEVICE2`（如 `/dev/sdb`），且该设备在节点上存在

**测试步骤**:
1. 获取场景 `4k_randread_qd1` 和 `4k_randwrite_qd1` 的 ID
2. 获取节点 ID
3. 检查 device2 是否存在于节点上（SSH 执行 `test -b <device2>`）
4. 创建任务，添加两个子任务：
   - 子任务 1: read_scenario, device1, exec_order=0
   - 子任务 2: write_scenario, device2, exec_order=0（相同 exec_order = 并行）
5. 调用 `TaskEngine.submit(task_id)` 启动任务
6. 等待任务完成（timeout = max(runtime1, runtime2) + 240s）
7. 查询子任务并验证：
   - 子任务数量 = 2
   - 每个子任务 status = `completed`
   - 每个子任务 IOPS > 0（若 IOPS=0 且 status=failed，记为失败）
   - 两个子任务设备不同
   - 两个子任务 exec_order 相同（= 并行）

**判定标准**:
- 通过: 所有检查项均满足
- 失败: 任一检查项不满足

**关键代码位置**:
- `tests/test_api_workflow.py:303-402`

---

### 8. [api] 基线设置与对比

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_api_baseline()`

**测试目标**: 验证基线任务的设置和对比功能正常工作。

**前置条件**: 同用例 1。

**测试步骤**:
1. 获取节点 ID 和 E2E 场景 ID
2. 创建基线任务 task_id1，提交并等待完成
3. 调用 `BaselineModel.create(scenario_id, task_id1, 'e2e test baseline')` 设为基线
4. 创建对比任务 task_id2（相同场景和设备），提交并等待完成
5. 访问对比页面：`GET /tasks/<task_id2>/compare/<task_id1>`
6. 检查页面内容是否包含对比结果关键词：`通过`/`警告`/`失败`/`PASS`/`WARN`/`FAIL`

**判定标准**:
- 通过: 对比页面包含至少一个结果关键词
- 失败: 页面无结果关键词或 HTTP 非 200

**关键代码位置**:
- `tests/test_api_workflow.py:404-472`

---

### 9. [api] 任务克隆

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_api_clone()`

**测试目标**: 验证高级模式任务克隆页面能正常打开。

**前置条件**: 数据库中有已完成的带子任务的任务。

**测试步骤**:
1. 从数据库查询最近一个 completed 且有 sub_tasks 的任务 ID
2. 访问克隆页面：`GET /tasks/create?clone_task_id=<source_task_id>`
3. 检查 HTTP 状态码 = 200

**判定标准**:
- 通过: 页面返回 200
- 失败: 页面返回非 200

**关键代码位置**:
- `tests/test_api_workflow.py:474-510`

---

### 10. [api] 搜索分页

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_api_search_pagination()`

**测试目标**: 验证任务列表的搜索、状态筛选、分页和组合查询功能。

**前置条件**: 无。

**测试步骤**:
1. `GET /tasks?search=e2e` - 搜索 e2e 相关任务
2. `GET /tasks?status=completed` - 筛选已完成任务
3. `GET /tasks?page=1&per_page=5` - 测试分页
4. `GET /tasks?search=e2e&status=completed&page=1` - 组合查询
5. 检查所有请求均返回 HTTP 200

**判定标准**:
- 通过: 所有请求返回 200
- 失败: 任一请求返回非 200

**关键代码位置**:
- `tests/test_api_workflow.py:512-546`

---

### 11. [api] 结果导出 (CSV + Excel)

**源文件**: `tests/test_api_export.py` - `ApiExportTests.test_api_export()`

**测试目标**: 验证 CSV 和 Excel 导出功能的可用性。

**前置条件**: 数据库中有已完成的任务。

**测试步骤**:
1. 从数据库查询最近一个 completed 任务 ID
2. **CSV 导出**:
   - `GET /api/tasks/<task_id>/export?format=csv`
   - 检查 status_code = 200
   - 检查 Content-Type 包含 `text/csv`
   - 检查响应内容长度 >= 50 字节
3. **Excel 导出**:
   - `GET /api/tasks/<task_id>/export?format=xlsx`
   - 检查 status_code = 200
   - 检查 Content-Type 包含 `spreadsheet`
   - 检查响应内容长度 >= 100 字节

**判定标准**:
- 通过: CSV 和 Excel 导出均正常
- 失败: 任一检查项不满足

**关键代码位置**:
- `tests/test_api_export.py:23-68`

---

### 11a. [api] CSV 导出列校验

**源文件**: `tests/test_api_export.py` - `ApiExportTests.test_api_export_csv_columns()`

**测试目标**: 验证 CSV 导出的表头列数与数据行列数一致，表头无空值/重复，关键列存在，UTF-8 BOM 存在。

**前置条件**: 同用例 11。

**测试步骤**:
1. `GET /api/tasks/<task_id>/export?format=csv`
2. 使用 `csv.reader` 解析 CSV 内容为行列表
3. 提取表头行 `header = rows[0]`
4. 验证：
   - 行数 >= 2（至少表头 + 1 行数据）
   - 所有数据行的列数 = 表头列数
   - 表头中无空字符串 `''`
   - 表头无重复列名（`len(set(header)) == len(header)`）
   - 关键列存在：`IOPS`, `BW(MB/s)`, `Lat_Avg(us)`, `P99(us)`
   - UTF-8 BOM 存在：`r.content.startswith(b'\xef\xbb\xbf')`
   - 第一个数据行的 IOPS 列可转换为 float

**判定标准**:
- 通过: 所有检查项均满足
- 失败: 任一检查项不满足

**关键代码位置**:
- `tests/test_api_export.py:70-143`

---

### 11b. [api] Excel 导出列校验

**源文件**: `tests/test_api_export.py` - `ApiExportTests.test_api_export_xlsx_columns()`

**测试目标**: 验证 Excel 导出各 Sheet 的表头列数与数据行列数一致。

**前置条件**: 同用例 11，且安装了 openpyxl。

**测试步骤**:
1. `GET /api/tasks/<task_id>/export?format=xlsx`
2. 使用 `openpyxl.load_workbook()` 加载 Excel
3. 遍历每个 Sheet：
   - 读取所有行 `rows = list(ws.iter_rows(values_only=True))`
   - 跳过行数 < 2 的 Sheet（汇总 Sheet 格式不同）
   - 提取表头 `header = rows[0]`
   - 验证每个数据行的列数 = 表头列数
   - 验证表头中无 `None` 值（除汇总 Sheet 外）

**判定标准**:
- 通过: 所有 Sheet 检查通过
- 失败: 任一检查项不满足

**关键代码位置**:
- `tests/test_api_export.py:145-208`

---

### 12. [api] 降采样

**源文件**: `tests/test_api_export.py` - `ApiExportTests.test_api_downsample()`

**测试目标**: 验证降采样功能正确限制数据点数，且保留毛刺（最大 P99 不被平滑掉）。

**前置条件**: 数据库中有 latency_samples 数据且 > 10 条的任务。

**测试步骤**:
1. 从数据库查询有足够 samples 的 completed 任务 ID
2. **全量请求**: `GET /api/tasks/<task_id>/latency_data?max_points=99999`
   - 记录 `full_count = len(data)`
   - 记录 `full_max_p99 = max(d.lat_p99 for d in data)`
3. **降采样请求**: `GET /api/tasks/<task_id>/latency_data?max_points=5`
   - 记录 `ds_count = len(data)`
   - 记录 `ds_max_p99 = max(d.lat_p99 for d in data)`
4. 验证：
   - `ds_count <= 5`
   - `ds_count > 0`
   - `ds_max_p99 >= full_max_p99 * 0.5`（降采样不应丢失超过 50% 的毛刺）

**判定标准**:
- 通过: 所有检查项均满足
- 失败: 任一检查项不满足

**关键代码位置**:
- `tests/test_api_export.py:210-292`

---

### 13. [api] 批量操作

**源文件**: `tests/test_api_advanced.py` - `ApiAdvancedTests.test_api_batch_operations()`

**测试目标**: 验证批量删除 API 的空列表拒绝、不存在 ID 幂等性、被引用场景无法删除。

**前置条件**: 无。

**测试步骤**:
1. **空列表拒绝**: 对以下 URL 发送 `POST` 请求，body = `{"ids": []}`：
   - `/api/tasks/batch_delete`
   - `/api/nodes/batch_delete`
   - `/api/baselines/batch_delete`
   - `/api/scenarios/batch_delete`
   - 预期返回 `success = false`
2. **不存在 ID 幂等**: `POST /api/tasks/batch_delete` with `{"ids": [999999]}`
   - 预期返回 `success = true`（不报错）
3. **引用检查**:
   - 查询一个被任务引用的场景 ID
   - `POST /api/scenarios/batch_delete` with `{"ids": [<in_use_id>]}`
   - 预期返回 `success = false`（应被拦截）

**判定标准**:
- 通过: 所有检查项均符合预期
- 失败: 任一检查项不符合预期

**关键代码位置**:
- `tests/test_api_advanced.py:21-75`

---

### 13a. [api] 时间戳校验

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_task_timestamp()`

**测试目标**: 验证任务 `created_at` 时间与本地时间偏差 < 5 分钟（检测 UTC vs 本地时区问题）。

**前置条件**: 同用例 1。

**测试步骤**:
1. 记录本地时间 `before = datetime.now()`
2. 调用 `create_and_run_task(node_id)` 创建任务
3. 记录本地时间 `after = datetime.now()`
4. 从数据库查询任务的 `created_at`
5. 解析 `created_at` 为 datetime 对象
6. 验证：`before - 5min <= db_time <= after + 5min`
7. 等待任务完成

**判定标准**:
- 通过: DB 时间在本地时间 ±5 分钟范围内
- 失败: 偏差超过 5 分钟

**关键代码位置**:
- `tests/test_api_workflow.py:548-609`

---

### 14. [direct] BW 解析物理合理性

**源文件**: `tests/test_direct.py` - `DirectTests.test_direct_bw_sanity()`

**测试目标**: 验证当 IOPS > 0 时，BW 也必须 > 0（有 IO 就一定有带宽）。

**前置条件**: 同用例 1。

**测试步骤**:
1. 执行 FIO 测试（场景 `4k_randread_qd1`），获取 interval 文本
2. 调用 `LatencyParser.parse_interval_file(raw_text)` 解析
3. 遍历每秒样本，检查：
   - 若 `iops > 0` 且 `bw <= 0`，则记录问题

**判定标准**:
- 通过: 无 IOPS>0 但 BW<=0 的情况
- 失败: 存在此类情况

**关键代码位置**:
- `tests/test_direct.py:155-245`

---

### 15. [direct] 秒级数据条数精确性

**源文件**: `tests/test_direct.py` - `DirectTests.test_direct_sample_count()`

**测试目标**: 验证 FIO 输出的原始段数和解析后的样本数与 runtime 一致。

**前置条件**: 同用例 1。

**测试步骤**:
1. 执行 FIO 测试（场景 `4k_randread_qd1`），获取 interval 文本
2. 用正则 `re.split(r'(?=\S+: \(groupid=0)', raw_text)` 分割得到原始段数
3. 调用 `LatencyParser.parse_interval_file(raw_text)` 解析得到样本数
4. 验证：
   - `raw_segment_count >= runtime`（FIO 可能多输出 1 个汇总段）
   - `abs(sample_count - runtime) <= 1`
   - `raw_segment_count - sample_count <= 1`（解析器最多丢弃 1 个汇总段）

**判定标准**:
- 通过: 所有检查项均满足
- 失败: 任一检查项不满足

**关键代码位置**:
- `tests/test_direct.py:247-350`

---

### 16. [api] 并行任务秒级数据完整性

**源文件**: `tests/test_api_advanced.py` - `ApiAdvancedTests.test_api_parallel_data_integrity()`

**测试目标**: 验证并行任务中每个设备的样本数均在容差范围内（`runtime ± max(3, runtime*0.2)`）。

**前置条件**:
- 同用例 1
- 配置了 `E2E_DEVICE2`

**测试步骤**:
1. 获取场景 `4k_randread_qd1` 的 ID 和 runtime
2. 创建任务，添加两个并行子任务（相同 exec_order=0，不同设备）
3. 提交任务并等待完成（timeout = runtime + 180s）
4. 对每个子任务，查询 `latency_samples` 表的计数：
   ```sql
   SELECT COUNT(*) FROM latency_samples WHERE sub_task_id = ?
   ```
5. 验证每个设备的样本数在 `runtime ± tolerance` 范围内，其中 `tolerance = max(3, int(runtime * 0.2))`

**判定标准**:
- 通过: 两个设备的样本数均在容差范围内
- 失败: 任一设备超出容差

**关键代码位置**:
- `tests/test_api_advanced.py:77-176`

---

### 17. [api] 结果准确性 (lat_max/lat_999 字段验证)

**源文件**: `tests/test_api_workflow.py` - `ApiWorkflowTests.test_api_result_accuracy()`

**测试目标**: 验证 `sub_tasks`, `tasks`, `results` 三表中的延迟字段在有 IOPS 时不为 NULL，且 P99 不低于均值。

**前置条件**: 同用例 1。

**测试步骤**:
1. 创建并提交任务，等待完成
2. **sub_tasks 表验证**:
   ```sql
   SELECT id, device, iops, lat_max, lat_99, lat_999, lat_9999, lat_avg FROM sub_tasks WHERE task_id = ?
   ```
   - 若有 IOPS > 0，则 `lat_max`, `lat_99`, `lat_999`, `lat_9999` 不能为 NULL
   - 若 IOPS > 0 且 `lat_99 < lat_avg * 0.5`，记录问题
3. **tasks 表验证**:
   ```sql
   SELECT total_iops, avg_lat, avg_lat_99, avg_lat_999, avg_lat_9999, avg_lat_max FROM tasks WHERE id = ?
   ```
   - 若 `total_iops > 0`，则 `avg_lat_max`, `avg_lat_99`, `avg_lat_999`, `avg_lat_9999` 不能为 NULL
   - 若 `avg_lat_99 < avg_lat * 0.5`，记录问题
4. **results 表验证**:
   ```sql
   SELECT device, iops, lat_max, lat_99, lat_999, lat_9999 FROM results WHERE task_id = ?
   ```
   - 若有 IOPS > 0，则 `lat_max`, `lat_99`, `lat_999`, `lat_9999` 不能为 NULL

**判定标准**:
- 通过: 所有检查项均满足
- 失败: 任一检查项不满足（NULL 或 P99 异常低）

**关键代码位置**:
- `tests/test_api_workflow.py:91-227`

---

## 测试模块与源文件对应关系

| 测试类 | 源文件 | 覆盖用例编号 |
|--------|--------|-------------|
| DirectTests | tests/test_direct.py | 1, 2, 3, 14, 15 |
| ApiWorkflowTests | tests/test_api_workflow.py | 4, 5b, 6, 7, 8, 9, 10, 13a, 17 |
| ApiExportTests | tests/test_api_export.py | 11, 11a, 11b, 12 |
| ApiAdvancedTests | tests/test_api_advanced.py | 13, 16 |
| SmokeTests | tests/test_smoke.py | 5 |

---

## 辅助函数说明

所有辅助函数位于 `tests/e2e_helpers.py`：

| 函数名 | 用途 |
|--------|------|
| `check_platform_running()` | 检查平台是否启动 |
| `check_tcp_connectivity(ip, port)` | TCP 连通性预检查 |
| `check_node_accessible()` | 综合检查节点 SSH 可达性 |
| `check_device_exists(ssh, device)` | 检查设备是否在节点上存在 |
| `get_node_id()` | 获取或创建测试节点，返回 node_id |
| `ensure_e2e_scenario()` | 获取或创建 E2E 专用场景（runtime 固定） |
| `get_scenario(name)` | 按名称获取场景配置 |
| `get_scenario_by_id(id)` | 按 ID 获取场景配置 |
| `create_and_run_task(node_id)` | 创建任务并提交，返回 task_id |
| `wait_task_complete(task_id, timeout)` | 轮询任务状态直到完成，返回 bool |
| `get_platform_data(task_id)` | 获取任务的秒级延迟数据 |
| `parse_raw_fio_output(text)` | 独立 FIO 文本解析器（作为基准参考） |
