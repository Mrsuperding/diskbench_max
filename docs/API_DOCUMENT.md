# FIO 性能测试平台 API 文档

> Base URL: `http://<host>:5000`  
> 所有接口返回 JSON，统一格式：`{"success": true/false, ...}`  
> 日期格式：`YYYY-MM-DD HH:MM:SS`

---

## 一、Dashboard 仪表盘

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/dashboard/stats` | 获取首页统计数据（节点数、场景数、任务数、基线数、最近5个任务） |

**返回示例**：
```json
{
  "success": true,
  "stats": {"nodes": 5, "scenarios": 12, "tasks": 38, "baselines": 3},
  "recent_tasks": [{"id": 425, "name": "xxx", "status": "completed", ...}]
}
```

---

## 二、工作空间 Workspaces

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/workspaces` | 获取所有工作空间（含任务计数） |
| GET | `/api/workspaces/<id>` | 获取单个工作空间详情 |
| POST | `/api/workspaces` | 创建工作空间 |
| PUT | `/api/workspaces/<id>` | 更新工作空间 |
| DELETE | `/api/workspaces/<id>` | 删除工作空间 |

**创建参数**：
```json
{"name": "空间名", "description": "描述", "color": "#409EFF"}
```

---

## 三、测试节点 Nodes

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/nodes` | 获取所有测试节点列表 |
| POST | `/api/nodes/add` | 添加测试节点 |
| POST | `/api/nodes/edit` | 编辑测试节点 |
| DELETE | `/api/nodes/<id>` | 删除单个节点 |
| POST | `/api/nodes/batch_delete` | 批量删除节点 |
| POST | `/api/nodes/<id>/test` | 测试单个节点连通性 |
| POST | `/api/nodes/batch_test` | 批量测试节点连通性 |
| POST | `/api/nodes/<id>/health_check` | 手动健康检查（SSH连接验证） |

**添加节点参数**：
```json
{
  "name": "节点名",
  "host": "8.5.123.4",
  "port": 22,
  "username": "root",
  "password": "xxx",
  "auth_type": "password",
  "jump_host_id": 7,
  "fio_path": "/usr/bin/fio",
  "ioengine": "libaio"
}
```

**批量删除参数**：`{"ids": [1, 2, 3]}`

---

## 四、IO 场景 Scenarios

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/scenarios` | 获取所有IO场景列表 |
| POST | `/api/scenarios/add` | 创建IO场景 |
| POST | `/api/scenarios/edit` | 编辑IO场景 |
| DELETE | `/api/scenarios/<id>` | 删除单个场景 |
| POST | `/api/scenarios/batch_delete` | 批量删除场景 |

**场景参数**（矩阵场景支持逗号分隔多值）：
```json
{
  "name": "4K随机写",
  "rw": "randwrite",
  "bs": "4k",
  "iodepth": "32",
  "numjobs": "1",
  "runtime": "60",
  "rwmixread": "70",
  "is_matrix": true
}
```

---

## 五、任务管理 Tasks

### 5.1 任务 CRUD

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/tasks` | 获取任务列表（支持 `?workspace_id=&status=&keyword=` 过滤） |
| POST | `/api/tasks/create` | 创建任务 |
| PATCH | `/api/tasks/<id>` | 更新任务信息 |
| DELETE | `/api/tasks/<id>` | 删除任务（软删除） |
| POST | `/api/tasks/batch_delete` | 批量删除任务 |
| POST | `/api/tasks/<id>/clone` | 克隆任务 |
| GET | `/api/tasks/<id>/clone_params` | 获取克隆参数（预填充） |

**创建任务参数**：
```json
{
  "name": "任务名",
  "workspace_id": 1,
  "scenario_id": 5,
  "think_time": 0,
  "notes": "备注"
}
```

### 5.2 任务生命周期

| 方法 | 路径 | 作用 |
|------|------|------|
| POST | `/api/tasks/<id>/start` | 启动任务（创建子任务+提交执行） |
| POST | `/api/tasks/<id>/cancel` | 取消任务（SIGTERM FIO进程） |
| POST | `/api/tasks/<id>/stop` | 停止任务 |
| POST | `/api/tasks/<id>/pause` | 暂停任务 |
| POST | `/api/tasks/<id>/resume` | 恢复暂停的任务 |
| POST | `/api/tasks/<id>/retry_failed` | 重试所有失败子任务 |

### 5.3 任务数据查询

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/tasks/<id>/status` | 获取任务实时状态（进度、子任务状态统计） |
| GET | `/api/tasks/<id>/logs` | 获取任务日志 |
| GET | `/api/tasks/<id>/latency_data` | 获取时延采样数据（图表用） |
| GET | `/api/tasks/<id>/matrix_data` | 获取矩阵测试数据（多维对比） |
| GET | `/api/tasks/<id>/iostat_data` | 获取 iostat 监控数据 |
| GET | `/api/tasks/<id>/steps` | 获取 Handler Chain 步骤状态 |
| GET | `/api/tasks/<id>/sysinfo` | 获取节点系统信息（CPU/内存/磁盘） |
| GET | `/api/devices/status` | 获取设备状态（是否被占用） |

**latency_data 参数**：`?node_id=&direction=read&metric=iops`

### 5.4 子任务管理

| 方法 | 路径 | 作用 |
|------|------|------|
| POST | `/api/tasks/<id>/subtasks` | 添加子任务（支持矩阵展开） |
| PATCH | `/api/tasks/<id>/subtasks/<sid>` | 更新子任务 |
| DELETE | `/api/tasks/<id>/subtasks/<sid>` | 删除子任务 |
| POST | `/api/tasks/<id>/subtasks/<sid>/rerun` | 重跑单个子任务 |
| POST | `/api/tasks/<id>/subtasks/batch_rerun` | 批量重跑子任务 |

**添加子任务参数**（矩阵展开）：
```json
{
  "fio_bs": "4k,64k,1m",
  "fio_rw": "randread,randwrite",
  "fio_iodepth": "1,32",
  "node_id": 1,
  "device": "/dev/sdb"
}
```
> 矩阵展开：逗号分隔多值自动组合，如 3×2×2 = 12 个子任务

### 5.5 任务节点（执行行）

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/tasks/<id>/nodes` | 获取任务的执行行列表 |
| POST | `/api/tasks/<id>/nodes` | 添加执行行 |
| PATCH | `/api/tasks/<id>/nodes/<nid>` | 更新执行行 |
| DELETE | `/api/tasks/<id>/nodes/<nid>` | 删除执行行 |

### 5.6 任务场景关联

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/tasks/<id>/scenarios` | 获取任务关联的IO场景 |
| DELETE | `/api/tasks/<id>/scenarios/<sid>` | 移除场景关联 |
| PUT | `/api/tasks/<id>/scenarios/<sid>` | 更新场景关联 |

### 5.7 导出与报告

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/tasks/<id>/export` | 导出任务数据（Excel） |
| GET | `/api/tasks/<id>/report` | 生成测试报告 |

---

## 六、基线管理 Baselines

### 6.1 基线 CRUD

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/baselines` | 获取基线列表 |
| DELETE | `/api/baselines/<id>` | 删除基线 |
| POST | `/api/baselines/batch_delete` | 批量删除基线 |
| POST | `/api/baselines/<id>/set_active` | 设置基线激活/停用 |
| POST | `/api/tasks/<tid>/set_baseline` | 将任务结果设为基线 |
| GET | `/api/tasks/<tid>/compare/<bid>` | 任务与基线对比 |

### 6.2 环境信息

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/tasks/<tid>/environment` | 获取任务环境信息 |
| POST | `/api/tasks/<tid>/environment` | 保存任务环境信息 |

### 6.3 基线数据

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/baseline-data/categories` | 获取基线分类列表 |
| GET | `/api/baseline-data/versions` | 获取基线版本列表 |
| GET | `/api/baseline-data/environments` | 获取基线环境列表 |
| GET | `/api/baseline-data/perf` | 获取基线性能数据 |
| GET | `/api/baseline-data/env-info` | 获取基线环境详情 |
| GET | `/api/baseline-data/search` | 搜索基线数据 |
| PUT | `/api/baseline-data/env-info` | 更新基线环境信息 |
| PUT | `/api/baseline-data/perf` | 更新基线性能数据 |
| POST | `/api/baseline-data/import` | 导入基线数据 |

---

## 七、跳板机 Jump Hosts

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/jump_hosts` | 获取所有跳板机列表 |

---

## 八、Diskbench 模式

> Diskbench 采用"主机配置 × 测试用例"正交模型

### 8.1 测试主机配置

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/test_host_configs` | 获取所有主机配置 |
| POST | `/api/test_host_configs` | 创建主机配置 |
| PUT | `/api/test_host_configs/<id>` | 更新主机配置 |
| DELETE | `/api/test_host_configs/<id>` | 删除主机配置 |

**创建参数**：
```json
{
  "name": "配置名",
  "description": "描述",
  "node_id": 1,
  "devices": "/dev/sdb,/dev/sdc",
  "is_pressure": 0
}
```

### 8.2 测试用例

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/test_cases` | 获取所有测试用例 |
| POST | `/api/test_cases` | 创建测试用例 |
| PUT | `/api/test_cases/<id>` | 更新测试用例 |
| DELETE | `/api/test_cases/<id>` | 删除测试用例 |
| POST | `/api/test_cases/<id>/judge` | 用例级 pass/fail 判定 |

**创建参数**：
```json
{
  "name": "4K随机读写",
  "bs": "4k", "rw": "randrw", "iodepth": 32,
  "numjobs": 1, "runtime": 60, "rwmixread": 70,
  "baseline_iops": 100000, "baseline_bw": 500, "baseline_lat": 100
}
```

**判定参数**：
```json
{"iops": 120000, "bw": 600, "lat": 80}
```
**返回**：`{"verdict": "pass", "message": "IOPS: 120000 >= 100000 ✓"}`

---

## 九、流水线 Pipelines

> 流水线支持 DAG 编排（串行/并行/菱形），节点类型：fio_test / ssh_command / env_check / data_summary / script_execution

### 9.1 流水线 CRUD

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/pipelines` | 获取所有流水线列表 |
| POST | `/api/pipelines` | 创建流水线 |
| GET | `/api/pipelines/<id>` | 获取流水线详情（含节点+边） |
| PUT | `/api/pipelines/<id>` | 更新流水线（全量替换节点和边） |
| DELETE | `/api/pipelines/<id>` | 删除流水线（运行中不可删） |
| POST | `/api/pipelines/batch_delete` | 批量删除流水线 |
| GET | `/api/pipelines/stats` | 获取流水线统计 |

**创建参数**：
```json
{
  "name": "串行流水线",
  "description": "描述",
  "nodes": [
    {"temp_id": 1, "name": "FIO测试", "task_type": "fio_test", "task_config": "{\"task_id\":425}", "timeout_seconds": 3600, "retry_count": 0, "failure_strategy": "abort"},
    {"temp_id": 2, "name": "数据汇总", "task_type": "data_summary", "task_config": "{}", "timeout_seconds": 300, "retry_count": 0, "failure_strategy": "skip"}
  ],
  "edges": [
    {"from": 1, "to": 2}
  ]
}
```
> `temp_id`：前端临时 ID，后端创建后返回 `id_map: {temp_id: real_id}`  
> `from/to`：边的起止节点 temp_id，有边 = 串行（B 等 A 完成），无边 = 并行

### 9.2 流水线运行

| 方法 | 路径 | 作用 |
|------|------|------|
| POST | `/api/pipelines/<id>/run` | 启动流水线运行 |
| POST | `/api/pipelines/<id>/cancel` | 取消流水线运行 |
| GET | `/api/pipelines/<id>/runs` | 获取流水线运行历史 |
| GET | `/api/pipeline-runs/<run_id>` | 获取单次运行详情（含节点运行状态） |

**启动参数**：
```json
{"trigger_type": "manual", "triggered_by": "admin"}
```

**运行详情返回**：
```json
{
  "success": true,
  "run": {"id": 72, "status": "running", "started_at": "..."},
  "node_runs": [
    {"node_id": 516, "status": "running", "started_at": "..."},
    {"node_id": 517, "status": "pending"}
  ],
  "summary": {"total": 2, "completed": 0, "failed": 0, "running": 1, "pending": 1}
}
```

### 9.3 流水线辅助 API

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/pipeline-tasks` | 获取可关联的任务列表（节点配置用） |
| GET | `/api/pipeline-scripts` | 获取可关联的脚本列表 |
| GET | `/api/pipeline-scripts/<id>/versions` | 获取脚本版本列表 |
| GET | `/api/pipeline-script-executions` | 获取脚本执行记录列表 |

**pipeline-tasks 参数**：`?workspace_id=1&keyword=测试&per_page=200`
> `workspace_id` 不传或为 0 时返回全部任务；传值时同时包含该空间 + 无空间归属的任务

---

## 十、自定义脚本 Custom Scripts

### 10.1 脚本管理

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/custom-scripts` | 获取脚本列表 |
| POST | `/api/custom-scripts` | 创建脚本 |
| GET | `/api/custom-scripts/<id>` | 获取脚本详情 |
| PUT | `/api/custom-scripts/<id>` | 更新脚本 |
| DELETE | `/api/custom-scripts/<id>` | 删除脚本 |
| POST | `/api/custom-scripts/batch_delete` | 批量删除脚本 |
| GET | `/api/custom-scripts/<id>/versions` | 获取脚本版本列表 |
| GET | `/api/custom-scripts/<id>/versions/<ver>` | 获取指定版本 |
| GET | `/api/custom-scripts/<id>/conflicts` | 检测脚本冲突 |

### 10.2 脚本执行

| 方法 | 路径 | 作用 |
|------|------|------|
| POST | `/api/custom-scripts/<id>/execute` | 执行脚本 |
| GET | `/api/script-executions` | 获取执行记录列表 |
| GET | `/api/script-executions/<id>` | 获取执行记录详情 |
| POST | `/api/script-executions/<id>/cancel` | 取消执行 |
| POST | `/api/script-executions/<id>/rerun` | 重跑执行 |
| POST | `/api/script-executions/<id>/clone` | 克隆执行 |
| PATCH | `/api/script-executions/<id>/name` | 重命名执行记录 |
| POST | `/api/script-executions/<id>/add-nodes` | 添加执行节点 |
| POST | `/api/script-executions/<id>/start-addon-nodes` | 启动追加节点 |
| POST | `/api/script-executions/<id>/start` | 启动执行 |
| PUT | `/api/script-executions/<id>/nodes/reorder` | 重排执行节点顺序 |
| PUT | `/api/script-executions/<id>/nodes/<nid>/config` | 配置执行节点参数 |
| GET | `/api/script-executions/<id>/log/<nid>/<type>` | 获取节点日志（type=stdout/stderr） |
| GET | `/api/script-executions/<id>/live-log/<nid>/<type>` | 获取实时日志（SSE 流） |
| GET | `/api/script-executions/<id>/compare` | 对比多次执行结果 |

### 10.3 FIO 二进制信息

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/fio-binary-info` | 获取 FIO 二进制版本和 ioengine 信息 |

---

## 十一、模板 Templates

| 方法 | 路径 | 作用 |
|------|------|------|
| GET | `/api/templates` | 获取模板列表 |
| POST | `/api/templates` | 创建模板 |
| GET | `/api/templates/<id>` | 获取模板详情 |
| PUT | `/api/templates/<id>` | 更新模板 |
| DELETE | `/api/templates/<id>` | 删除模板 |

---

## 通用错误码

| HTTP 状态码 | 含义 |
|-------------|------|
| 200 | 成功 |
| 400 | 参数错误（缺少必填字段等） |
| 404 | 资源不存在 |
| 409 | 冲突（如重名） |
| 500 | 服务器内部错误 |

**错误返回格式**：
```json
{"success": false, "message": "具体错误信息"}
```

---

## 核心数据流

```
用户创建任务
  → POST /api/tasks/create（创建任务记录）
  → POST /api/tasks/<id>/subtasks（添加子任务，矩阵展开）
  → POST /api/tasks/<id>/start（启动执行）
    → TaskEngine.submit() → 为每个子任务创建 SSH 执行线程
      → 远端运行 FIO → 采集日志 → 解析入库
  → GET /api/tasks/<id>/status（轮询状态）
  → GET /api/tasks/<id>/latency_data（获取图表数据）
  → GET /api/tasks/<id>/export（导出报告）
```

```
流水线运行
  → POST /api/pipelines/<id>/run
    → PipelineEngine.start() → DAG 调度
      → get_ready_nodes()：找前置全部 success 的 pending 节点
      → 并行执行 ready 节点
        → fio_test：克隆/直接运行任务，轮询等待完成
        → ssh_command：执行远程命令
        → env_check：检查环境
        → data_summary：汇总前置节点数据
        → script_execution：执行自定义脚本
      → 失败策略：abort（终止下游）/ skip（跳过）/ retry（重试）
  → GET /api/pipeline-runs/<run_id>（查看运行状态）
```
