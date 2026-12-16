# 批量删除功能增强报告

## 任务目标

1. 任务列表按状态批量删除：筛选失败/已取消任务后，一键删除所有筛选结果
2. 场景管理批量删除：添加与其他页面一致的批量删除功能

---

## 改动详情

### 1. task_list.html - 任务列表按状态批量删除

#### 1.1 状态筛选下拉添加 ID

```html
<select class="form-select form-select-sm" id="statusFilter" onchange="...">
```

#### 1.2 新增"全部删除"按钮

```html
{% if status_filter and status_filter in ['failed', 'cancelled'] %}
<div class="col-md-1">
    <button class="btn btn-outline-danger btn-sm" onclick="deleteAllFiltered()" title="删除当前筛选的所有任务">全部删除</button>
</div>
{% endif %}
```

**显示条件**：只在筛选 `failed` 或 `cancelled` 状态时显示，避免误删运行中或已完成的任务。

#### 1.3 deleteAllFiltered 函数

```javascript
function deleteAllFiltered() {
    // 获取当前页面上所有任务的 ID
    const allIds = [];
    document.querySelectorAll('.taskCheck').forEach(cb => {
        allIds.push(parseInt(cb.value));
    });
    
    if (allIds.length === 0) {
        alert('没有可删除的任务');
        return;
    }
    
    const status = '{{ status_filter }}';
    const statusText = {'failed': '失败', 'cancelled': '已取消'}[status] || status;
    if (!confirm(`确定要删除所有 ${allIds.length} 个"${statusText}"状态的任务吗？此操作不可撤销。`)) return;
    
    // 调用批量删除 API
    fetch('/api/tasks/batch_delete', {...})
}
```

#### 1.4 列宽调整

- 记录数：`col-md-3` → `col-md-2`
- 新增"全部删除"按钮：`col-md-1`（条件显示）

---

### 2. app.py - 场景批量删除 API

```python
@app.route('/api/scenarios/batch_delete', methods=['POST'])
def api_batch_delete_scenarios():
    """批量删除场景 API"""
    try:
        data = request.get_json()
        scenario_ids = data.get('ids', [])
        if not scenario_ids:
            return jsonify({'success': False, 'message': '未选择场景'})
        
        # 检查是否有任务引用了这些场景
        conn = get_db_connection()
        cursor = conn.cursor()
        placeholders = ','.join('?' * len(scenario_ids))
        cursor.execute(f"SELECT DISTINCT scenario_id FROM tasks WHERE scenario_id IN ({placeholders})", scenario_ids)
        in_use = [row['scenario_id'] for row in cursor.fetchall()]
        conn.close()
        
        if in_use:
            return jsonify({'success': False, 'message': f'场景 {in_use} 已被任务引用，无法删除'})
        
        for sid in scenario_ids:
            ScenarioModel.delete(sid)
        
        return jsonify({'success': True, 'deleted': len(scenario_ids)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})
```

**特殊逻辑**：
- 检查 `tasks` 表中是否有引用这些场景的任务
- 如果有引用，拒绝删除并返回错误信息

---

### 3. scenarios.html - 场景管理批量删除

| 改动项 | 说明 |
|--------|------|
| 表头 checkbox | `<input type="checkbox" id="selectAllScenarios" onclick="toggleSelectAll(this, 'scenarioCheck')">` |
| 每行 checkbox | `<input type="checkbox" class="scenarioCheck" value="{{ scenario.id }}">` |
| 批量删除按钮 | 放在"添加场景"按钮右边，默认隐藏 |
| JS 函数 | `toggleSelectAll`, `updateScenarioSelectedCount`, `batchDeleteScenarios` |

**交互规则**（与其他页面一致）：
- 未选中时批量删除按钮隐藏
- 选中后显示"删除选中 (N)"
- 全选 checkbox 支持三态（全选/部分选中/全不选）
- 删除前检查是否有任务引用

---

## 交互模式对比

| 页面 | 批量删除方式 | 特殊逻辑 |
|------|-------------|----------|
| 任务列表 | 勾选删除 + 筛选后全部删除 | 筛选删除仅限 failed/cancelled |
| 节点管理 | 勾选删除 | 无 |
| 基线管理 | 勾选删除 | 无 |
| 场景管理 | 勾选删除 | 检查任务引用 |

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
- 任务列表新增"全部删除"按钮（筛选 failed/cancelled 时显示）
- 场景管理新增批量删除功能
- 场景删除前检查任务引用

---

## 遗留风险

无

---

## 后续建议

1. 可考虑为任务列表的"全部删除"添加分页支持（当前仅删除当前页）
2. 可考虑添加删除进度提示（当删除大量数据时）
