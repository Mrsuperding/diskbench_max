# FIO 性能测试平台 - 延迟指标增强归档

**日期**: 2026-04-30  
**作者**: Claude Code  
**类型**: 功能增强

---

## 一、修改文件列表

| 文件 | 修改类型 | 说明 |
|------|---------|------|
| `services/latency_parser.py` | 新增 | 秒级延迟数据解析服务，兼容 FIO 2.x/3.x |
| `services/task_engine.py` | 修改 | 子任务执行和汇总逻辑增加 TP99.9/TP99.99/Max 字段 |
| `models/database.py` | 修改 | 数据库 schema 增加 `lat_999`, `lat_9999`, `lat_max` 字段 |
| `models/sub_task.py` | 修改 | 支持新延迟字段的读写 |
| `models/result.py` | 修改 | 支持新延迟字段的读写 |
| `models/task.py` | 修改 | 任务表增加 `avg_lat_999`, `avg_lat_9999`, `avg_lat_max` 字段 |
| `app.py` | 修改 | API 导出功能补齐新字段 |
| `tests/e2e_accuracy_test.py` | 修改 | E2E 测试增加 NULL 值校验和新字段验证 |

---

## 二、功能说明

### 1. 延迟指标增强

本次修改在原有 `lat_avg`（平均延迟）和 `lat_99`（TP99）基础上，新增三个关键延迟指标：

| 指标 | 字段名 | 说明 |
|------|--------|------|
| TP99.9 | `lat_999` / `avg_lat_999` | 99.9% 请求的延迟上限，反映极端毛刺 |
| TP99.99 | `lat_9999` / `avg_lat_9999` | 99.99% 请求的延迟上限，反映罕见毛刺 |
| Max | `lat_max` / `avg_lat_max` | 最大延迟，反映最坏情况 |

### 2. 数据库 Schema 变更

**tasks 表新增字段**:
```sql
ALTER TABLE tasks ADD COLUMN avg_lat_999 REAL;
ALTER TABLE tasks ADD COLUMN avg_lat_9999 REAL;
ALTER TABLE tasks ADD COLUMN avg_lat_max REAL;
```

**sub_tasks 表新增字段**:
```sql
ALTER TABLE sub_tasks ADD COLUMN lat_999 REAL;
ALTER TABLE sub_tasks ADD COLUMN lat_9999 REAL;
ALTER TABLE sub_tasks ADD COLUMN lat_max REAL;
```

**results 表新增字段**:
```sql
ALTER TABLE results ADD COLUMN lat_999 REAL;
ALTER TABLE results ADD COLUMN lat_9999 REAL;
ALTER TABLE results ADD COLUMN lat_max REAL;
```

### 3. 解析器兼容性

`LatencyParser` 类已兼容 FIO 2.x 和 3.x 的输出格式差异：

- **FIO 3.x**: `clat percentiles (usec): 99.90th=[value]`
- **FIO 2.x**: `lat percentiles (usec): 99.90th=[value]`

单位自动转换：nsec → usec（÷1000），msec → usec（×1000）。

### 4. 汇总策略

多子任务场景下，汇总规则如下：

| 指标 | 汇总方式 | 原因 |
|------|---------|------|
| IOPS | 求和 | 总吞吐量 |
| BW | 求和 | 总带宽 |
| lat_avg | IOPS 加权平均 | 数学意义正确 |
| lat_99/999/9999/max | 取最大值 | 保守估计，反映最差子任务 |

---

## 三、测试结果

### E2E 准确率测试

```
总计: 17 | 通过: 17 | 失败: 0 | 跳过: 0
结果: [OK] PASS
```

**关键验证项**:
- `[direct] 读/写/混合`: 各 11 样本，偏差率 0.000%
- `[api] 结果准确性`: sub_tasks lat_max=24041.0, task avg_lat_max=24041.0 ✅
- `[api] 双设备毛刺计算`: 2 设备 ~10 样本，BW 均 >0 ✅
- `[api] 数据导出`: CSV + Excel 包含新字段 ✅

### Smoke 测试

```
27 passed in 63.58s
```

---

## 四、API 变更

### 任务详情 API (`GET /api/tasks/{task_id}`)

响应新增字段：
```json
{
  "avg_lat_999": 150.5,
  "avg_lat_9999": 280.3,
  "avg_lat_max": 1250.0
}
```

### 子任务列表 API (`GET /api/tasks/{task_id}/subtasks`)

每个子任务新增：
```json
{
  "lat_99": 120.0,
  "lat_999": 150.5,
  "lat_9999": 280.3,
  "lat_max": 1250.0
}
```

### 导出功能

Excel/CSV 导出的"汇总 Sheet"和"子任务明细 Sheet"均已包含新字段：
- TP99.9 (us)
- TP99.99 (us)
- Max (us)

---

## 五、迁移说明

对于已有数据库，`init_db.py` 中的 `migrate_db()` 函数会自动检测并添加缺失字段：

```bash
python init_db.py
```

迁移日志示例：
```
[INFO] 检测到 tasks 表缺少 avg_lat_999 字段，正在添加...
[INFO] 检测到 tasks 表缺少 avg_lat_9999 字段，正在添加...
[INFO] 检测到 tasks 表缺少 avg_lat_max 字段，正在添加...
[INFO] 迁移完成
```

---

## 六、注意事项

1. **NULL 值处理**: E2E 测试中明确区分 `NULL`（解析失败）和 `0`（有效零值），避免漏检
2. **FIO 版本**: 确认节点上 FIO 版本 ≥ 2.1.10，确保 percentile 数据可用
3. **设备安全**: `/dev/sdb` 和 `/dev/sdc` 必须是专用测试盘，FIO 会直接读写设备

---

## 七、相关文件

- `RELEASES/fixes-20260429.md` - 上一轮架构复审修复
- `RELEASES/fixes-20260429-v2.md` - 配置系统重构
- `docs/fix_mixed_rw_p99_bug.md` - 混合读写 P99 修复历史
