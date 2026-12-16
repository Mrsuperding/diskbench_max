# 发起测试页面（task_create.html）布局可用性改造

## 背景

Opus 审查了发起测试页面的可用性，发现 7 个问题。本文档是给你的改造任务，请按优先级逐项实施。

**改造原则：只改布局和交互体验，不动业务逻辑、不动后端、不动表单字段名、不动 JS 提交验证的核心逻辑。**

---

## 改造项 1：base.html — 容器宽度升级

**文件：** `templates/base.html`

**改动：** 将 `<main>` 的容器类从 `container` 改为 `container-xl`

```html
<!-- 改前 -->
<main class="container my-4">

<!-- 改后 -->
<main class="container-xl my-4">
```

**原因：** `container` 在大屏最大 1140px，`container-xl` 最大 1320px，多出 180px 给内容区。

**注意：** navbar 里的 `<div class="container">` 不要改，导航栏保持原宽度即可。footer 里的 `container` 也不用改。

---

## 改造项 2：task_create.html — 去掉 col-md-8，改全宽布局

**文件：** `templates/task_create.html`

**改动：** 表单外层的 `col-md-8` 改为 `col-12`

```html
<!-- 改前 -->
<div class="col-md-8">
    <form method="POST" ...>

<!-- 改后 -->
<div class="col-12">
    <form method="POST" ...>
```

**原因：** 消灭右侧 33% 的空白区域。

---

## 改造项 3：任务名称 + 场景选择合并到同一行

**文件：** `templates/task_create.html`

**改动：** 把"基本配置" card 和"测试场景" card 合并成一张 card，任务名和场景选择放在同一行。

改后的结构（替换原来的"基本配置" card 和简单模式里的"测试场景" card）：

```html
<div class="card mb-4">
    <div class="card-header"><h5 class="mb-0">基本配置</h5></div>
    <div class="card-body">
        <div class="row">
            <div class="col-md-4">
                <div class="mb-3">
                    <label class="form-label">任务名称</label>
                    <input type="text" class="form-control" name="task_name" id="taskNameInput" required
                           placeholder="如: 26.3.0_4k_randwrite" value="{{ default_task_name }}">
                </div>
            </div>
            <div class="col-md-4" id="simpleScenarioGroup">
                <div class="mb-3">
                    <label class="form-label">测试场景</label>
                    <select class="form-select" name="scenario_id" id="scenarioSelect" required onchange="updateScenarioSummary()">
                        {% for s in scenarios %}
                        <option value="{{ s.id }}"
                                data-bs="{{ s.bs }}" data-rw="{{ s.rw }}"
                                data-iodepth="{{ s.iodepth }}" data-numjobs="{{ s.numjobs }}"
                                data-runtime="{{ s.runtime }}"
                                {% if s.id == default_scenario_id %}selected{% endif %}>
                            {{ s.name }}
                        </option>
                        {% endfor %}
                    </select>
                    <small id="scenarioSummary" class="text-muted mt-1 d-block"></small>
                </div>
            </div>
            <div class="col-md-2">
                <div class="mb-3">
                    <label class="form-label">存储版本</label>
                    <input type="text" class="form-control" name="version" placeholder="如: 26.3.0" value="{{ clone_data.version if clone_data else '' }}">
                </div>
            </div>
            <div class="col-md-2">
                <div class="mb-3">
                    <label class="form-label">备注</label>
                    <input type="text" class="form-control" name="notes" placeholder="正式基线测试" value="{{ clone_data.notes if clone_data else '' }}">
                </div>
            </div>
        </div>
    </div>
</div>
```

**注意：**
- 场景选择这个 col 需要根据模式切换显示/隐藏：简单模式显示，高级模式隐藏。在 `setMode()` 函数里加：
  ```javascript
  document.getElementById('simpleScenarioGroup').style.display = (mode === 'simple') ? '' : 'none';
  ```
- 原来的"测试场景" card（简单模式里那个独立 card）整个删掉，场景选择已合并到上面。

---

## 改造项 4：环境信息改为可折叠，默认收起

**文件：** `templates/task_create.html`

**改动：** 原来的"环境信息" card 改为 Bootstrap collapse，默认收起。集群信息和池配置是低频字段，不需要常驻显示。存储版本和备注已经合并到改造项 3 的基本配置行里了。

用以下结构替换原来的环境信息 card：

```html
<div class="mb-4">
    <a class="text-decoration-none text-muted small" data-bs-toggle="collapse" href="#envCollapse" role="button" aria-expanded="false">
        ▶ 更多环境信息（集群、池配置）
    </a>
    <div class="collapse mt-2" id="envCollapse">
        <div class="card">
            <div class="card-body">
                <div class="row">
                    <div class="col-md-6">
                        <div class="mb-3">
                            <label class="form-label">集群信息 (JSON)</label>
                            <textarea class="form-control" name="cluster_info" rows="2"
                                      placeholder='{"nodes": 3, "disk_model": "SSD"}'>{{ clone_data.cluster_info if clone_data else '' }}</textarea>
                        </div>
                    </div>
                    <div class="col-md-6">
                        <div class="mb-3">
                            <label class="form-label">池配置 (JSON)</label>
                            <textarea class="form-control" name="pool_config" rows="2"
                                      placeholder='{"pool_name": "data", "raid_type": "RAID5"}'>{{ clone_data.pool_config if clone_data else '' }}</textarea>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
</div>
```

**注意：** 如果 clone_data 里有 cluster_info 或 pool_config 的值，需要默认展开：
```html
<div class="collapse mt-2 {% if clone_data and (clone_data.cluster_info or clone_data.pool_config) %}show{% endif %}" id="envCollapse">
```
对应的触发链接 aria-expanded 也要条件判断。

---

## 改造项 5：节点选择区工具栏重排

**文件：** `templates/task_create.html`

**改动：** 原来工具栏三个 `col-md-4` 在窄空间里挤得很紧。现在全宽了空间够用，改为更合理的比例：

```html
<div class="row mb-3 align-items-center">
    <div class="col-md-3">
        <div class="input-group input-group-sm">
            <input type="text" class="form-control" id="nodeSearchInput"
                   placeholder="输入 IP 或名称筛选..." oninput="filterNodes()">
            <button class="btn btn-outline-secondary" type="button" onclick="clearSearch()">清除</button>
        </div>
    </div>
    <div class="col-md-5">
        <button type="button" class="btn btn-outline-primary btn-sm me-2" onclick="selectAllVisible()">全选当前</button>
        <button type="button" class="btn btn-outline-secondary btn-sm me-2" onclick="deselectAll()">清空已选</button>
        <span class="text-muted small" id="selectedCount">已选 0 个节点</span>
    </div>
    <div class="col-md-4">
        <div class="input-group input-group-sm">
            <input type="text" class="form-control" id="batchDeviceInput"
                   placeholder="批量设备路径，如 /dev/sdk,/dev/sdl">
            <button class="btn btn-primary btn-sm" type="button" onclick="batchFillDevices()">批量填充</button>
        </div>
    </div>
</div>
```

同时节点列表和已选节点的列比例从 `col-md-5 / col-md-1 / col-md-6` 改为：

```html
<div class="col-md-5">
    <!-- 节点列表 -->
</div>
<div class="col-md-1 d-flex align-items-center justify-content-center">
    <span class="text-muted fs-3">→</span>
</div>
<div class="col-md-6">
    <!-- 已选节点 -->
</div>
```

这个比例不变（原来就是 5/1/6），但因为外层从 col-md-8 变成了 col-12，实际像素宽度大幅增加，不需要调比例。

---

## 改造项 6：表单验证改为内联提示

**文件：** `templates/task_create.html`

**改动：** 把 `alert()` 弹窗改为 Bootstrap 的表单验证样式。

在节点选择区域下方加一个隐藏的错误提示：
```html
<div class="invalid-feedback d-block" id="nodeError" style="display: none !important;"></div>
```

修改 submit 事件处理中的验证逻辑，把 `alert()` 替换为内联提示：

```javascript
// 原来：
// alert('请选择至少一个节点');

// 改为：
const nodeError = document.getElementById('nodeError');
if (count === 0) {
    e.preventDefault();
    nodeError.textContent = '请选择至少一个节点';
    nodeError.style.display = 'block !important' ;
    // 改用 removeAttribute + setAttribute 更可靠：
    nodeError.removeAttribute('style');
    nodeError.classList.add('d-block');
    document.getElementById('selectedNodesArea').scrollIntoView({behavior: 'smooth'});
    return;
}
// 设备路径未填写的错误，给对应的 input 加红框：
for (const [nodeId, info] of Object.entries(selectedNodes)) {
    if (!info.devices.trim()) {
        e.preventDefault();
        const input = document.querySelector(`input[name="devices_${nodeId}"]`);
        if (input) {
            input.classList.add('is-invalid');
            input.scrollIntoView({behavior: 'smooth', block: 'center'});
        }
        nodeError.textContent = `节点 ${info.name} 未填写设备路径`;
        nodeError.classList.add('d-block');
        return;
    }
}
```

同时在设备路径 input 的 `onchange` 里清除红框：
```javascript
onchange="selectedNodes['${nodeId}'].devices = this.value; this.classList.remove('is-invalid');"
```

选择节点时也清除错误提示：在 `toggleNode()` 函数开头加：
```javascript
const nodeError = document.getElementById('nodeError');
if (nodeError) { nodeError.classList.remove('d-block'); nodeError.style.display = 'none'; }
```

---

## 改造项 7：Chart.js 按需加载

**文件：** `templates/base.html`

**改动：** 把 Chart.js 的 script 标签从 base.html 移到需要它的页面。

```html
<!-- base.html 中删除这一行 -->
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
```

在 `templates/task_detail.html` 的 `{% block extra_js %}` 开头加上：
```html
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
```

检查其他模板文件是否也用到了 Chart.js（grep 一下 `new Chart` 或 `Chart.`），如果有，也在对应模板的 `extra_js` block 里加上这行。

---

## 验证清单

改完后请验证以下场景：

1. **简单模式基本流程**：选节点 → 填设备 → 选场景 → 提交，确认表单字段名没变，后端能正常接收
2. **高级模式基本流程**：切换到高级模式 → 添加子任务 → 提交，确认 sub_tasks_json 正常序列化
3. **克隆重发**：从任务详情页点克隆，确认参数预填正常（简单模式预填节点+场景，高级模式预填子任务列表）
4. **克隆时环境信息展开**：如果克隆数据有 cluster_info/pool_config，collapse 应该默认展开
5. **场景选择在模式切换时的可见性**：简单模式显示场景下拉，高级模式隐藏
6. **内联验证**：不选节点直接提交 → 红色提示出现；不填设备路径 → 对应输入框红框
7. **Chart.js 不影响其他页面**：访问 task_detail 页面，图表正常渲染；访问其他页面，F12 Network 里不应加载 chart.js
8. **响应式**：缩小浏览器窗口到 768px 以下，表单各字段应该自动堆叠，不溢出

## 不要改的东西

- 所有 `name="xxx"` 表单字段名
- JS 里 subTasksData 的收集逻辑
- 防重复提交的 spinner 逻辑
- 模态框（批量添加子任务）的结构和逻辑
- 导航栏的结构和高亮逻辑
