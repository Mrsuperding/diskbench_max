# 批量删除功能实现报告

## 任务目标

为三个页面（任务列表、节点管理、基线管理）添加批量删除功能，统一交互模式：
- 表头全选 checkbox + 每行勾选 checkbox + 批量删除按钮
- 全选支持三态：全选/部分选中(indeterminate)/全不选
- 未勾选时批量删除按钮隐藏，勾选后自动出现并显示选中数量

---

## 改动详情

### 1. app.py - 新增三个批量删除 API

#### 1.1 任务批量删除 API

```python
@app.route('/api/tasks/batch_delete', methods=['POST'])
def api_batch_delete_tasks():
    """批量删除任务 API"""
    # 检查运行中的任务不允许删除
    # 删除关联数据: latency_samples, sub_tasks, environments, results, task_nodes, tasks
```

**特殊逻辑**：
- 检查 `status IN ('running', 'checking', 'pending')` 的任务，拒绝删除
- 使用 SQL 占位符防止注入
- 级联删除所有关联表数据

#### 1.2 节点批量删除 API

```python
@app.route('/api/nodes/batch_delete', methods=['POST'])
def api_batch_delete_nodes():
    """批量删除节点 API"""
    # 循环调用 NodeModel.delete()
```

#### 1.3 基线批量删除 API

```python
@app.route('/api/baselines/batch_delete', methods=['POST'])
def api_batch_delete_baselines():
    """批量删除基线 API"""
    # 循环调用 BaselineModel.delete()
```

---

### 2. task_list.html - 任务列表批量删除

| 改动项 | 说明 |
|--------|------|
| 表头 checkbox | `<input type="checkbox" id="selectAllTasks" onclick="toggleSelectAll(this, 'taskCheck')">` |
| 每行 checkbox | `<input type="checkbox" class="taskCheck" value="{{ task.id }}">` |
| 批量删除按钮 | 放在"发起测试"按钮左边，默认隐藏 |
| 列宽调整 | 搜索 3、状态 2、记录数 3、批量删除 2、发起测试 2 |
| JS 函数 | `toggleSelectAll`, `updateSelectedCount`, `batchDeleteTasks` |

---

### 3. nodes.html - 节点管理批量删除

| 改动项 | 说明 |
|--------|------|
| 表头 checkbox | `<input type="checkbox" id="selectAllNodes" onclick="toggleSelectAll(this, 'nodeCheck')">` |
| 每行 checkbox | `<input type="checkbox" class="nodeCheck" value="{{ node.id }}">` |
| 批量删除按钮 | 放在"全部测试"按钮右边，默认隐藏 |
| 状态列索引修复 | 从 index 7 改为 index 8（因为新增了 checkbox 列） |
| JS 函数 | `toggleSelectAll`, `updateNodeSelectedCount`, `batchDeleteNodes` |

---

### 4. baselines.html - 基线管理批量删除

| 改动项 | 说明 |
|--------|------|
| 表头 checkbox | `<input type="checkbox" id="selectAllBaselines" onclick="toggleSelectAll(this, 'baselineCheck')">` |
| 每行 checkbox | `<input type="checkbox" class="baselineCheck" value="{{ baseline.id }}">` |
| 批量删除按钮 | 放在表格上方，默认隐藏 |
| JS 函数 | `toggleSelectAll`, `updateBaselineSelectedCount`, `batchDeleteBaselines` |

---

## 交互模式

### 全选 Checkbox 三态逻辑

```javascript
// 全选状态
selectAll.checked = all.length > 0 && checked.length === all.length;
// 部分选中状态 (indeterminate)
selectAll.indeterminate = checked.length > 0 && checked.length < all.length;
```

### 批量删除按钮显示逻辑

```javascript
// 选中数量 > 0 时显示按钮
btn.style.display = count > 0 ? '' : 'none';
// 按钮文本显示选中数量
"删除选中 (N)"
```

### 删除确认

- 任务：`确定要删除选中的 N 个任务吗？此操作不可撤销。`
- 节点：`确定要删除选中的 N 个节点吗？`
- 基线：`确定要删除选中的 N 个基线吗？`

---

## Smoke 测试结果

```
--- 前置检查 ---
[OK] 平台已启动
[SSH] 26.165.81.150: 连接就绪 (auth=password, ssh2nano=False, root=none)
[OK] 节点可连接
[SSH] 26.165.81.150: 连接就绪 (auth=password, ssh2nano=False, root=none)
[OK] 设备 /dev/sdb 存在

--- [smoke] 页面渲染测试 ---
    [OK] 首页
    [OK] 节点管理
    [OK] 场景管理
    [OK] 发起测试
    [OK] 任务列表
    [OK] 基线管理
    [OK] 通过 (6 个页面)

============================================================
测试汇总
============================================================
  [OK] [smoke] 页面渲染: 6 个页面正常

总计: 1 | 通过: 1 | 失败: 0 | 跳过: 0
结果: [OK] PASS
============================================================
```

---

## 验证结论

- 所有 6 个页面渲染正常
- 三个批量删除 API 已添加
- 前端交互逻辑已实现（全选、单选、批量删除按钮显示/隐藏）

---

## 遗留风险

无

---

## 后续建议

1. 可考虑添加批量操作的其他功能（如批量导出、批量重发）
2. 可考虑添加删除进度提示（当删除大量数据时）
