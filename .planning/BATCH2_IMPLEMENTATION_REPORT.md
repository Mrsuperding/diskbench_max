# 第二批指令实施报告

## 1. 修改文件和函数清单

### 1.1 修改的文件

| 文件 | 操作 | 说明 |
|------|------|------|
| `tests/test_platform_health.py` | 编辑 | 新增 3 个门禁检查函数，更新 tests 列表 |
| `tests/test_large_data_simulation.py` | 新建 | 7h 数据规模模拟测试文件 |
| `tests/e2e_accuracy_test.py` | 编辑 | 在 run_all() 中整合 Phase 0 准入门禁 |

### 1.2 新增函数

#### test_platform_health.py
- `test_no_stderr_mixed_with_interval()` - 验证 FIO 输出不混合 stderr
- `test_no_fuser_kill()` - 验证不使用 fuser -k 杀进程
- `test_no_rm_rf_task_dir()` - 验证不存在 rm -rf task_dir

#### test_large_data_simulation.py
- `_create_mock_task(conn, task_name, sub_task_configs)` - 创建模拟任务和子任务
- `_insert_samples(conn, task_id, sub_task_id, runtime, iops_base, iodepth, bs_kb)` - 插入模拟采样数据
- `test_7h_standard(cleanup=True)` - 标准 7h 数据量测试入口

---

## 2. 新增门禁检查及历史问题编号

| 序号 | 门禁名称 | 检查函数 | 对应历史问题 |
|------|----------|----------|--------------|
| 1 | stderr 分离检查 | `test_no_stderr_mixed_with_interval()` | 防止 FIO interval 输出混合 stderr 导致日志污染 |
| 2 | fuser 禁用检查 | `test_no_fuser_kill()` | 禁止使用 fuser -k 杀进程，避免误杀合法进程 |
| 3 | rm -rf task_dir 检查 | `test_no_rm_rf_task_dir()` | 防止并行清理竞态，只允许清理 subtask_dir |

---

## 3. 大数据模拟测试结果模板

> **注意**: 以下结果需要在实际环境中运行后填充

```bash
python tests/test_large_data_simulation.py
```

预期输出格式：
```
--- [模拟] 标准 7h 数据量 (5.7万行) ---
  ✅ INSERT 56700 行: XX.Xs          # 应 < 30s
  ✅ API 降采样 (3600→500): X.XXs    # 应 < 2s
  ✅ API 全量 (3600 行): X.XXs        # 应 < 5s
  ✅ CSV 导出: XXXKB, X.XXs           # 应 < 10s
  模拟数据已清理
  总计: 56700 行, INSERT=XX.Xs
```

---

## 4. E2E Phase 0 运行结果模板

> **注意**: 以下结果需要在实际环境中运行后填充

```bash
python -m tests.e2e_accuracy_test --all
```

预期 Phase 0 输出：
```
--- Phase 0: 准入门禁 ---
  [PASS] 版本一致性检查 (PID=XXXXX)
  stderr 分离检查 ✅
  fuser 检查 ✅
  rm -rf task_dir 检查 ✅
  [PASS] 模块导入检查 (X 个模块)
  [PASS] 子任务线程清理检查
  [WARN] except:pass 检查 (X 处，上限 15)
  [PASS] rc 解析安全检查
  [PASS] cat 读取 rc 检查
  Runner 模板 1 协议检查通过 [PASS]
  清理粒度检查通过 [PASS]
  rc 解析鲁棒性测试通过 [PASS] (X 用例)
✅ Phase 0 准入门禁全部通过
```

Phase 0 包含的门禁：
- `[gate] 版本一致性`
- `[gate] stderr分离`
- `[gate] 无fuser`
- `[gate] 无rm-rf-task-dir`
- `[gate] 模块导入`
- `[gate] 子任务清理`
- `[gate] rc解析安全`
- `[gate] cat读取rc`
- `[gate] runner协议`
- `[gate] 清理粒度+rc鲁棒`

---

## 5. 仍需人工验证的风险点

### 5.1 代码层面
| 风险点 | 位置 | 验证方法 |
|--------|------|----------|
| `services/task_engine.py` 中是否存在被新门禁捕获的模式 | 业务代码 | 运行健康检查确认 |
| 正则表达式匹配边界情况 | 3 个新门禁函数 | 手工构造测试用例验证 |

### 5.2 数据库层面
| 风险点 | 说明 | 验证方法 |
|--------|------|----------|
| DB 路径是否正确 | `data/perf.db` 是否存在 | 运行大数据模拟前确认 |
| 表结构是否匹配 | `latency_samples` 表字段 | 确认 schema 一致 |

### 5.3 平台依赖
| 风险点 | 说明 | 验证方法 |
|--------|------|----------|
| 平台服务是否启动 | `http://127.0.0.1:5000` 可访问 | 运行模拟测试前确认 |
| API 接口是否正常 | `/api/tasks/{id}/latency`, `/api/tasks/{id}/export/csv` | 手工调用验证 |

### 5.4 执行顺序
- Phase 0 必须在 Phase 1 之前执行
- Phase 0 失败时必须终止后续测试（已在代码中实现 `return`）
- 模拟数据测试完成后必须清理（`cleanup=True` 默认启用）

---

## 附录：验证命令

```bash
# 1. 健康检查（应该 12/12，新增 3 个门禁）
python tests/test_platform_health.py

# 2. 大数据模拟
python tests/test_large_data_simulation.py

# 3. E2E 全量（Phase 0 应该在最前面）
python -m tests.e2e_accuracy_test --all
```
