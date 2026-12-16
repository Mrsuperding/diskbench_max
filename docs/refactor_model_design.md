# FIO 性能测试平台 — 数据模型重构方案

## 目标

参照 diskbench_pro 的设计哲学，将 `task_nodes` 升级为执行单元，消除 `sub_tasks` 和 `results` 表。

## 旧模型 → 新模型 对照

```
旧模型（4 表）:
  task_nodes (task_id, node_id, devices=逗号串)  ← 纯关联
  sub_tasks  (task_id, node_id, device, scenario_id, 46列含13冗余) ← 执行单元
  results    (task_id, node_id, device, iops/bw/lat/fio_json) ← 结果副本
  task_scenarios (task_id, scenario_id) ← 场景关联

新模型（3 表）:
  node_devices  (node_id, device_path, ...)  ← 设备主数据（自动发现）
  task_nodes    (task_id, node_id, device_id, scenario_id, 状态, 指标, IO参数) ← 执行单元
  task_scenarios (task_id, scenario_id) ← 保留，场景关联
```

## 新表定义

### 1. node_devices（新增）— 设备主数据

```sql
CREATE TABLE node_devices (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id     INTEGER NOT NULL,
    device_path TEXT NOT NULL,       -- /dev/sdb
    device_type TEXT DEFAULT '',     -- ssd/hdd/nvme（自动检测）
    size_gb     INTEGER DEFAULT 0,
    scheduler   TEXT DEFAULT '',
    is_active   INTEGER DEFAULT 1,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (node_id) REFERENCES nodes(id),
    UNIQUE(node_id, device_path)
);
```

**数据来源**：节点 SSH 连接成功后，自动执行 `lsblk` 发现设备并 INSERT OR IGNORE。
**用户不可见**：前端选节点后下拉展示设备列表，用户只勾选，感知不到这张表。

### 2. task_nodes（升级）— 执行单元

```sql
-- 一个 task_node = 一个节点 + 一个设备 + 一个场景
-- 等价于 diskbench_pro 的 task_nodes（自带 status + 指标 + IO 参数）
CREATE TABLE task_nodes (
    -- 归属
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id         INTEGER NOT NULL,
    node_id         INTEGER NOT NULL,
    device_id       INTEGER NOT NULL,        -- FK → node_devices.id
    scenario_id     INTEGER NOT NULL DEFAULT 0,  -- 0=diskbench/高级模式

    -- 执行参数（从场景展开，可逐行覆写）
    exec_order      INTEGER DEFAULT 0,
    fio_bs          TEXT DEFAULT '',
    fio_rw          TEXT DEFAULT '',
    fio_iodepth     INTEGER DEFAULT 0,
    numjobs         INTEGER DEFAULT 1,
    rwmixread       INTEGER DEFAULT 70,
    runtime         INTEGER DEFAULT 0,
    size            TEXT DEFAULT '',
    offset          TEXT DEFAULT '',
    direct          INTEGER DEFAULT 1,
    time_based      INTEGER DEFAULT 1,
    extra_opts      TEXT DEFAULT '',
    start_delay     INTEGER DEFAULT 0,
    effective_runtime INTEGER DEFAULT 0,

    -- 状态
    status          TEXT DEFAULT 'pending',
    started_at      TIMESTAMP,
    finished_at     TIMESTAMP,
    fio_exit_code   INTEGER DEFAULT -1,
    error_msg       TEXT,

    -- 结果指标
    iops            REAL,
    iops_read       REAL,
    iops_write      REAL,
    bw              REAL,
    bw_read         REAL,
    bw_write        REAL,
    lat_avg         REAL,
    read_lat        REAL,
    write_lat       REAL,
    lat_99          REAL,
    lat_999         REAL,
    lat_9999        REAL,
    lat_max         REAL,

    -- 质量与运维
    fio_version     TEXT,
    fio_path        TEXT,
    data_quality_status TEXT DEFAULT 'not_checked',
    data_quality_msg    TEXT,
    parser_version      TEXT,
    remote_cleanup      INTEGER DEFAULT 0,
    remote_debug_dir    TEXT,

    FOREIGN KEY (task_id) REFERENCES tasks(id),
    FOREIGN KEY (node_id) REFERENCES nodes(id),
    FOREIGN KEY (device_id) REFERENCES node_devices(id),
    FOREIGN KEY (scenario_id) REFERENCES scenarios(id)
);

CREATE INDEX idx_task_nodes_task ON task_nodes(task_id);
CREATE INDEX idx_task_nodes_status ON task_nodes(task_id, status);
CREATE INDEX idx_task_nodes_node_device ON task_nodes(node_id, device_id);
```

### 3. latency_samples（外键迁移）

```sql
-- sub_task_id → task_node_id（唯一改动）
-- 表结构其余字段不变
CREATE TABLE latency_samples (
    ... -- 同现在
    task_node_id    INTEGER NOT NULL,  -- 替代原 sub_task_id
    ... -- 其余字段不变
    UNIQUE(task_node_id, second),      -- 替代原 UNIQUE(sub_task_id, second)
    FOREIGN KEY (task_node_id) REFERENCES task_nodes(id)
);
```

### 4. task_scenarios（保留不变）

场景关联仍独立维护，用于前端"IO用例"tab。

### 5. iostat_samples（外键迁移）

同 latency_samples，`sub_task_id → task_node_id`。

## 废弃的表

| 表 | 废弃原因 |
|---|---|
| `sub_tasks` | 功能完全由 task_nodes 承担 |
| `results` | 指标已存 task_nodes；fio_json 改存文件系统（路径存 task_nodes.remote_debug_dir 或新字段 fio_json_path） |

## diskbench 模式适配

test_host_configs / test_cases / task_test_config 三张表**保留**。
创建任务时，test_cases 的 IO 参数展开写入 task_nodes 的 fio_bs/fio_rw/... 字段，
test_host_configs 的 devices 通过 node_devices 解析后写入 task_nodes.device_id。

## 关键设计决策

### 1. SSH 凭证不再冗余存储

旧模型：sub_tasks 冗余存了 host/username/password 等 13 个字段。
新模型：执行时 `task_nodes JOIN nodes` 获取，不存储。

orchestrator 的 `_build_ssh(st)` 改为 `_build_ssh_from_task_node(task_node)`：
```python
@staticmethod
def _build_ssh_from_task_node(task_node):
    """从 task_node JOIN nodes 获取 SSH 凭证"""
    node = NodeModel.get_by_id(task_node['node_id'])
    return TaskEngine._build_ssh(node)
```

### 2. 设备路径通过 JOIN 获取

`task_nodes.device_id → node_devices.device_path`。
前端展示时：`SELECT tn.*, nd.device_path FROM task_nodes tn LEFT JOIN node_devices nd ON tn.device_id = nd.id`

### 3. fio_json 改存文件系统

旧模型：`results.fio_json` 存原始 JSON（可能几 MB）。
新模型：FIO JSON 存远端/本地文件系统，DB 只存路径（`task_nodes.remote_debug_dir` 已有此功能）。

### 4. task_nodes 的"行"语义变化

旧模型：一行 task_nodes = 一个节点 + 多设备（逗号串）。
新模型：一行 task_nodes = 一个节点 + 一个设备 + 一个场景。

1331 个 subtask → 1331 行 task_nodes（行数不变，但语义更清晰）。

## 迁移步骤

### Phase 1: 新表创建 + 数据迁移（可回滚）

1. CREATE TABLE node_devices
2. 从现有 nodes + task_nodes.devices 提取设备，填充 node_devices
3. CREATE TABLE task_nodes_new（新结构）
4. 从 sub_tasks 迁移数据到 task_nodes_new
5. RENAME TABLE task_nodes → task_nodes_old, task_nodes_new → task_nodes
6. latency_samples 新增 task_node_id 列，从 sub_tasks.id 映射

### Phase 2: 代码适配

7. 重写 TaskNodeModel（CRUD + 状态更新 + 结果写入）
8. 重写 orchestrator 核心执行路径
9. 重写 API 路由
10. 重写前端

### Phase 3: 清理

11. 删除 sub_tasks 表
12. 删除 results 表
13. 删除 task_nodes_old 表
14. latency_samples 删除 sub_task_id 列

## 风险控制

- Phase 1 完成后可随时回滚（旧表改名未删）
- Phase 2 中 orchestrator 是最高风险点，需 60s 真实任务验证
- Phase 3 仅在 Phase 2 稳定运行 1 周后执行
