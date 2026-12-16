# 高级模式增强：矩阵批量生成 + 任务模板

**日期**：2026-04-28
**版本**：v1.0

---

## 概述

在现有高级模式基础上增强两个能力，不引入新概念，不改变用户心智模型。

- **能力 1：矩阵批量生成子任务** — 扩展现有批量添加模态框，支持 N设备 × M场景 自动生成子任务
- **能力 2：任务模板** — 保存/加载高级模式的子任务配置，支持一键复用

---

## 能力 1：矩阵批量生成子任务

### 改动范围

仅前端：`templates/task_create.html` 中的批量添加模态框。

### 改动内容

#### 1. 模态框升级

- 模态框尺寸从 `modal-dialog` 升级为 `modal-dialog modal-lg`
- 采用左右两列布局（`col-md-6`）

#### 2. 左列：场景多选

- 新增全选/清空按钮
- 场景列表高度从 200px 增加到 240px

#### 3. 右列：节点和设备

- 节点选择保持不变
- **设备路径**：从 `input` 改为 `textarea`（rows=4）
  - 支持多设备输入
  - 支持换行、逗号、分号分隔
  - ID 从 `batchDeviceInput` 改为 `batchDevicesTextarea`（修复重复 ID bug）

#### 4. 执行方式扩展

从 2 种扩展为 4 种：

| 选项 | 说明 | 执行组计算 |
|------|------|-----------|
| `all_parallel` | 全部并行（同一执行组） | 所有子任务 exec_order = startOrder |
| `serial_by_device` | 按设备串行 | 同设备的场景并行，不同设备串行 |
| `serial_by_scenario` | 按场景串行 | 同场景的设备并行，不同场景串行 |
| `all_serial` | 全部串行 | 每个子任务独立执行组 |

#### 5. 新增预览功能

- 点击"预览"按钮显示将生成的子任务列表
- 显示序号、节点、设备、场景、执行组
- 最多显示 160px 高度，超出滚动

### 生成规则

N个设备 × M个场景 = N×M 个子任务

### JS 函数

```javascript
// 场景全选/清空
function batchSelectAllScenarios()
function batchDeselectAllScenarios()

// 解析设备列表（支持换行、逗号、分号分隔）
function parseBatchDevices()

// 计算执行组
function calcBatchExecOrders(scenarios, devices, execMode, startOrder)

// 预览
function previewBatchAdd()

// 执行添加
function doBatchAdd()
```

---

## 能力 2：任务模板

### 改动文件

| 文件 | 改动内容 |
|------|---------|
| `init_db.py` | 新增 `task_templates` 表 |
| `models/template.py` | 新增模板模型（新建文件） |
| `models/__init__.py` | 注册 TemplateModel |
| `app.py` | 新增 5 个模板 API 路由 |
| `templates/task_create.html` | 新增模板按钮、模态框、JS 函数 |

### 数据库表结构

```sql
CREATE TABLE task_templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    description TEXT DEFAULT '',
    config_json TEXT NOT NULL,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
```

### API 路由

| 方法 | 路由 | 说明 |
|------|------|------|
| GET | `/api/templates` | 获取所有模板列表 |
| POST | `/api/templates` | 创建模板 |
| GET | `/api/templates/<id>` | 获取单个模板详情 |
| PUT | `/api/templates/<id>` | 更新模板 |
| DELETE | `/api/templates/<id>` | 删除模板 |

### 模型方法

```python
class TemplateModel:
    @staticmethod
    def get_all() -> list[dict]

    @staticmethod
    def get_by_id(template_id) -> dict | None

    @staticmethod
    def create(name, description, config_json) -> int

    @staticmethod
    def update(template_id, name, description, config_json)

    @staticmethod
    def delete(template_id)
```

### 前端功能

#### 1. 子任务列表工具栏

在高级模式子任务列表 card-header 中新增：

```html
<div class="btn-group me-2">
    <button onclick="saveAsTemplate()">保存为模板</button>
    <button onclick="openLoadTemplate()">加载模板</button>
</div>
```

#### 2. 保存模板模态框

- 输入模板名称（必填）
- 输入描述（可选）
- 点击保存后调用 POST `/api/templates`

#### 3. 加载模板模态框

- 显示模板列表（名称、子任务数、描述）
- 每个模板有"加载"和"删除"按钮
- 加载时询问是否清空现有子任务
  - 确定：清空后加载
  - 取消：追加到现有列表

#### 4. JS 函数

```javascript
// 收集当前子任务列表配置
function collectSubTasksConfig()

// 保存为模板
function saveAsTemplate()
async function doSaveTemplate()

// 加载模板
async function openLoadTemplate()
async function doLoadTemplate(templateId)

// 删除模板
async function doDeleteTemplate(templateId)
```

### 模板数据结构

```json
[
  {
    "node_id": 1,
    "node_name": "vbs-01",
    "node_host": "192.168.1.100",
    "device": "/dev/sdb",
    "scenario_id": 5,
    "scenario_name": "4k_randread_qd1",
    "exec_order": 0
  }
]
```

---

## 验证结果

### 数据库迁移

```
数据库迁移完成
```

### 模板 API 测试

```
GET /api/templates: success=True, count=0
POST /api/templates: success=True, id=2
GET /api/templates/2: success=True, name=smoke_test
PUT /api/templates/2: success=True
DELETE /api/templates/2: success=True
Flask 模板 API 测试通过
```

### 执行组计算测试

```
设备: ['/dev/sdb', '/dev/sdc']
场景: ['4k_randread', '4k_randwrite', '4k_seqread']

all_parallel:      [0, 0, 0, 0, 0, 0] ✓
serial_by_device:  [0, 0, 0, 1, 1, 1] ✓
serial_by_scenario:[0, 1, 2, 0, 1, 2] ✓
all_serial:        [0, 1, 2, 3, 4, 5] ✓
```

### 设备解析测试

```
'/dev/sdb'                    → ['/dev/sdb']
'/dev/sdb,/dev/sdc'           → ['/dev/sdb', '/dev/sdc']
'/dev/sdb;/dev/sdc'           → ['/dev/sdb', '/dev/sdc']
'/dev/sdb\n/dev/sdc'          → ['/dev/sdb', '/dev/sdc']
'/dev/sdb, /dev/sdc, /dev/sdd'→ ['/dev/sdb', '/dev/sdc', '/dev/sdd']
```

---

## 不变的内容

- `addSubTask()` 函数签名和内部逻辑不变
- 表单 `name` 属性不变
- `sub_tasks_json` 序列化逻辑不变
- 简单模式的任何代码不变
- 后端 `task_create()` 路由不变

---

## 使用说明

### 矩阵批量生成

1. 打开发起测试 → 切换到高级模式 → 点"批量添加"
2. 左侧多选场景，右侧输入多个设备（一行一个或逗号分隔）
3. 选择执行方式
4. 点"预览"确认生成的子任务
5. 点"添加"生成子任务

### 任务模板

1. 高级模式添加子任务 → 点"保存为模板" → 填写名称 → 保存
2. 点"加载模板" → 选择模板 → 加载
3. 可选择清空现有子任务或追加

---

## 后续建议

1. 可考虑增加模板导入/导出功能（JSON 文件）
2. 可考虑增加模板分类/标签功能
3. 可考虑在任务详情页增加"保存为模板"按钮
