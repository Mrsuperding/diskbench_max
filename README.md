# diskbench_max（FIO 性能测试平台）

业界专业级 FIO 性能测试平台：面向分布式存储系统的 **IO 性能压测、长稳测试、基线对比与故障观察** 一体化平台。

- **后端**：Python Flask + MySQL（可切 SQLite/ClickHouse 数据湖后端）
- **前端**：Vue 3 + Vite + Element Plus + ECharts
- **执行层**：Paramiko SSH/SFTP 远程下发 FIO，支持跳板机（jump host）级联
- **部署**：Docker Compose（backend + frontend/nginx）
- **AI 集成**：内置 MCP Server（HTTP+SSE），可被 LLM Agent 直接调用完成全流程测试

---

## 一、平台实现了什么功能

### 1. 节点与连接管理
- 测试节点 CRUD、批量删除、连通性测试（单个/批量）
- SSH 认证：密码 / 密钥；root 提权（none/sudo/su）；ssh2nano 兼容模式
- **跳板机级联**：目标节点不可直连时经 jump host 中转（VPN 环境）
- FIO 自动安装：架构检测（x86_64/aarch64）→ 静态二进制上传 → libaio 依赖 → ioengine 可用性实测验证
- 节点健康检查（watchdog 独立 systemd 进程持续巡检）

### 2. 场景管理
- IO 场景 CRUD：bs / rw / iodepth / numjobs / runtime / extra_opts
- **矩阵场景**：多 bs × 多 rw × 多 iodepth 笛卡尔积展开，展开预览（组合数 + 预估时长）
- **平台场景库**：预置标准场景（全量单卷性能写/读/读写、单节点/存储池场景，含 7k/11k/117k/1025k 特征块大小、1D+128D 双队列、场景级 precondition 预写语义）
- 场景级 precondition（初始化顺序覆盖写）配置

### 3. 任务管理
- 任务创建：简单模式（选场景+节点+设备）/ 高级模式（手动子任务 JSON）/ 矩阵场景自动展开
- 子任务级 FIO 参数覆盖（fio_bs/fio_rw/fio_iodepth）
- 执行模型：exec_order 分组串行、组内并行；串行失败跳过（partial_failed）
- 任务控制：暂停 / 恢复 / 停止 / 取消 / 强停（SIGTERM 优雅终止 + 数据完整落盘）
- 子任务断点复跑（失败子任务单独重跑，不重跑已完成部分）
- 任务克隆、批量删除、搜索筛选分页
- **设备锁**：DB TTL 锁（90s 过期 + 30s 心跳续租，原子 SQL），防止同节点同设备并发冲突；stale check 覆盖终态与过渡态

### 4. 流水线编排
- 多任务/脚本执行串成 DAG：serial 边（上游完成才执行）/ parallel 边（上游 running 即解锁）
- **race 语义**：组内任一节点成功即取消其余（背景卷压满 + 观察卷完成的经典组合）
- 流水线暂停 / 恢复 / 取消 / 克隆 / 定时启动（scheduled_at）
- 失败策略：abort / skip / retry；下游级联跳过标记（aborted_upstream）+ resume 重臂

### 5. FIO 执行引擎（数据口径对齐 FIO 官方语义）
- **实时监控**：`--status-interval` 周期 JSON → 秒级 IOPS/BW/延迟实时图表（运行中可见）
- **精确采集**（任务完成后）：FIO 官方 log 直读
  - IOPS ← `iops.1.log`（FIO 原生每秒输出）
  - BW ← `bw.1.log`（KiB/s → MiB/s）
  - lat_avg ← `clat.1.log`（log_avg_msec=1000，ns → µs）
  - P99/P99.9/P99.99 ← `clat_hist.1.log` 直方图桶计数，百分位算法从 FIO 源码 stat.h `plat_idx_to_val` 移植，官方工具 fio-histo-log-pctiles.py 交叉验证
  - lat_max ← clat 6 列格式直读
  - 汇总 ← JSON summary（`--output-format=json`）
- **性能门禁**：每秒采样 P99/max 时延阈值判定（默认 100ms，超时 FAIL + 超标明细）
- iostat 侧采集（设备级吞吐对照）、系统信息采集
- 数据质量检查：任务完成后自动运行，结果入库

### 6. 存储操控与故障注入（自定义脚本体系，37+ 个）
- 创卷挂载 / 删卷 / 快照 / bitmap 卷 / 热迁移（含极速热迁移开关）
- 杀 OSD / 杀 idx、GC/双 die 开关、立即删卷开关
- 池容量查询、dt 池参数下发（带人工审核门禁：失败参数由发布者决策跳过/重试/中止）
- bin 文件替换（换 bin 功能）、环境参数（env_param）注入
- 脚本执行状态查询 + 日志回读（卷名/挂载点/池容量等从日志提取）

### 7. 基线与对比
- 基线设置 / 激活 / 停用 / 删除
- 自动匹配同场景基线，IOPS/延迟/P99 差异百分比对比（warn/fail 双阈值）
- 基线数据管理（硬件信息采集入库）

### 8. 结果展示与导出
- 任务详情：性能总结卡片（IOPS CV/P99 比值/综合评价）、子任务明细、趋势图（IOPS/延迟/BW，绝对时间轴）
- CSV 导出（含 BOM）、Excel 导出（3 Sheet）、降采样（毛刺保留算法）
- 大数据量流式导出（SSDictCursor 服务端游标，4500 万行不 OOM）

### 9. MCP Server（AI Agent 集成）
HTTP+SSE transport（MCP 2024-11-05 协议），15 个工具：
- IO 任务：run_io_task（场景模式/矩阵模式）、run_background_io、get_task_status、get_task_perf、check_latency_threshold、pause/resume/stop
- 脚本执行：list_scripts、run_script、query_execution（存储操控/故障注入统一入口）
- QoS：associate/disassociate（经平台节点 curl 到 FSM）
- 流水线：create_pipeline、run_scenario、list_nodes

LLM Agent 可通过 MCP 完成端到端测试：建任务 → 编排流水线 → 下发执行 → 门禁判定 → 结果汇总。

### 10. 运维保障
- 版本一致性门禁：`/api/version` 对比启动时与当前磁盘代码 hash（防"改了代码没重启"）
- Watchdog 独立 systemd unit（卡死任务检测、设备锁 stale 清理）
- StartupRecovery 重启恢复（中断任务状态收敛）
- 日志截断保护（progress_log 50KB 上限，RIGHT 取最新）

---

## 二、整体流程

### 2.1 端到端测试流程（用户视角）

```mermaid
flowchart TD
    A[注册测试节点<br/>SSH/跳板机/FIO 安装] --> B[创建 IO 场景<br/>或使用平台场景库]
    B --> C[创建任务<br/>简单/高级/矩阵模式]
    C --> D{编排方式}
    D -->|单任务| E[直接执行]
    D -->|多任务依赖| F[创建流水线 DAG<br/>serial/parallel/race 边]
    F --> E
    E --> G[前置检查<br/>SSH/FIO版本/设备存在性]
    G --> H[设备锁 acquire<br/>DB TTL 锁]
    H --> I[precondition 预写<br/>可选]
    I --> J[下发 FIO<br/>runner.sh + status-interval]
    J --> K[实时监控<br/>秒级图表]
    K --> L[FIO 退出<br/>collector 采集 log/JSON]
    L --> M[数据入库<br/>latency_samples + sub_tasks]
    M --> N[质量门禁<br/>P99/max 阈值判定]
    N --> O[结果展示/导出<br/>基线对比]
    O --> P[设备锁 release]
```

### 2.2 单个任务的执行时序（技术视角）

```mermaid
sequenceDiagram
    participant U as 用户/流水线
    participant API as Flask API
    participant ORC as Orchestrator<br/>(task_engine)
    participant SSH as SSHService<br/>(跳板机级联)
    participant RN as 远端节点
    participant DB as MySQL

    U->>API: POST /api/tasks（创建任务）
    API->>DB: tasks + sub_tasks 落库
    U->>API: 启动任务
    API->>ORC: 提交执行线程
    ORC->>DB: 设备锁 acquire（TTL 90s）
    loop 每个子任务组（exec_order）
        ORC->>SSH: 下发 runner.sh（jobfile + FIO 命令）
        SSH->>RN: nohup 启动 FIO
        loop 运行中（每 30s）
            RN-->>SSH: --status-interval 周期 JSON
            SSH-->>DB: 增量采样入库（秒级图表）
            ORC->>DB: 设备锁 renew（心跳续租）
        end
        RN-->>SSH: FIO 退出，log/JSON flush 落盘
        SSH->>RN: SFTP 拉取 log 文件 + JSON 汇总
        SSH-->>DB: FioV3Collector 解析入库<br/>（iops/bw/clat/hist → latency_samples）
    end
    ORC->>DB: 汇总层入库 + 质量检查
    ORC->>DB: 设备锁 release
    ORC-->>U: 任务完成，结果可查
```

### 2.3 数据流架构

```
FIO --status-interval=5 → stdout → status_interval.log（实时 flush）
                                      ↓
                        监控循环每 30 秒读取增量
                                      ↓
                        解析 JSON 块 → 差分计算瞬时值
                                      ↓
                        INSERT INTO latency_samples（5s 粒度，前端实时图表）

FIO 退出 → runner awk 提取最终 JSON → fio_json.txt
         → FioV3Collector 读 fio_log_*.log
         → DELETE + INSERT 每秒精确数据（覆盖实时粗粒度数据）
```

**关键约束**（踩坑沉淀，详见 Issues）：
- `--output` 与 `--status-interval` 不能共存（--output 吞掉 status 输出）
- FIO 运行期间 log 文件不落盘（stdio buffer），实时数据只能靠 status-interval
- 终止 FIO 必须 SIGTERM（flush 数据），SIGKILL 什么都不写

### 2.4 流水线编排示例

背景卷压测 + 快照删除观察 + 单卷性能的经典组合：

```
nodes: [初始化写, 背景卷(长时), 快照删1, 快照删4, 快照删8, 快照删16, 单卷性能]
edges:
  初始化写 → 背景卷        (serial)
  初始化写 → 快照删1       (serial)
  快照删1 → 快照删4 → 快照删8 → 快照删16   (serial 链)
  快照删16 → 单卷性能      (serial)
  快照删16 → 背景卷        (race：快照删完成即取消背景卷)
```

### 2.5 MCP Agent 调用流程

```
LLM Agent（如 Claude/Relay）
    ↓ MCP HTTP+SSE
list_nodes → 确认测试节点
    ↓
run_io_task（场景模式，auto_start=false）→ task_id
    ↓
create_pipeline（引用 task_id，edges 定义依赖）
    ↓
get_task_status / get_task_perf → 轮询结果
    ↓
check_latency_threshold → P99 门禁判定
```

---

## 三、快速开始

### 3.1 Docker 部署（推荐）

```bash
# 1. 准备 MySQL（或使用环境变量指向已有实例）
# 2. 启动
docker-compose up -d --build

# backend:  http://<host>:5000
# frontend: http://<host>:80
```

环境变量（docker-compose.yml 可覆盖）：

| 变量 | 默认值 | 说明 |
|---|---|---|
| MYSQL_HOST | host.docker.internal | MySQL 地址 |
| MYSQL_USER / MYSQL_PASSWORD | root / 123456 | 数据库凭证 |
| MYSQL_DATABASE | fio_perf | 库名 |
| STORAGE_BACKEND | mysql | mysql / sqlite / clickhouse |
| FIO_POLL_INTERVAL | 10 | 任务轮询间隔（秒） |
| FIO_LOG_LEVEL | - | quiet 时静默 SSH 噪音日志 |

### 3.2 本地开发

```bash
# 后端
pip install -r requirements.txt
python app.py            # Flask debug 模式

# 前端
cd frontend
npm install
npm run dev              # 开发服务器
npm run build            # 构建到 frontend/dist（Flask 托管）
```

### 3.3 测试

```bash
# 单元测试（护栏测试，每个历史 bug 对应一个测试文件）
python -m pytest tests/unit/ -v

# E2E（需要真实测试节点）
python -m tests.e2e_accuracy_test --mode all
```

---

## 四、目录结构

```
├── app.py                  # Flask 入口（版本一致性门禁）
├── config.py              # 全局配置（MySQL/ClickHouse/存储后端选择）
├── database.py            # DB 连接池（DBUtils PooledDB + MySQL 适配层）
├── orchestrator.py        # 任务编排入口
├── routes/                # API 路由
│   ├── tasks/             # 任务 CRUD/状态/日志/导出
│   ├── mcp/               # MCP Server（HTTP+SSE，15 工具）
│   ├── pipelines.py       # 流水线 API
│   ├── nodes.py           # 节点管理
│   ├── scenarios.py       # 场景管理
│   ├── custom_scripts.py  # 自定义脚本执行
│   └── ...
├── services/
│   ├── task_engine/       # 任务引擎核心
│   │   ├── orchestrator.py    # 执行编排（分组串行/组内并行）
│   │   ├── executor.py        # 子任务执行
│   │   ├── control.py         # 暂停/停止/取消（SIGTERM 优雅终止）
│   │   ├── fio_command.py     # FIO 命令/runner.sh 生成（含 SIGTERM trap）
│   │   ├── fio_log_collector.py   # FioV3Collector（官方 log 直读）
│   │   ├── incremental_collector.py  # status-interval 增量采集
│   │   ├── cancellation.py    # 进程内 Event 暂停/取消信号
│   │   ├── ssh_pool.py        # 任务级 SSH 连接池
│   │   └── ...
│   ├── pipeline_engine/   # 流水线 DAG 引擎（race/serial/parallel）
│   ├── monitoring/       # 设备锁(DB TTL)/iostat/watchdog/健康检查
│   ├── ssh/              # SSHService（跳板机级联/连接池）
│   ├── fio/              # FIO 安装/部署缓存/解析器
│   ├── analytics/        # 报告/对比/场景展开
│   └── custom_script/    # 自定义脚本体系
├── models/                # 数据模型（30 个）
├── frontend/              # Vue 3 前端
│   └── src/views/        # 20+ 页面（任务/流水线/节点/场景/基线...）
├── tests/                 # 测试
│   └── unit/             # 护栏测试（每个历史 bug 一个文件）
├── tools/                 # 运维/诊断脚本
├── deploy/                 # systemd unit（fio-watchdog）
└── docs/                  # 文档（API/特性树/数据库同步指南）
```

---

## 五、数据口径（FIO 官方语义对齐）

平台第一原则：**凡是 FIO 能直接输出的，平台不自创计算；必须平台计算的，算法来自 FIO 官方文档/源码/官方工具，并用官方工具交叉验证。**

| 指标 | 数据来源 | FIO 官方依据 | 平台处理 |
|---|---|---|---|
| IOPS | iops.1.log | --write_iops_log | 直读，read/write 按 direction 分行 |
| BW | bw.1.log | --write_bw_log | 直读，÷1024 转 MiB/s |
| lat_avg | clat.1.log | --write_lat_log + log_avg_msec=1000 | 直读，÷1000 转 µs |
| P99/P999/P9999 | clat_hist.1.log | --write_hist_log + stat.h 算法 | 桶分布计算百分位（plat_idx_to_val 移植） |
| lat_max | clat.1.log 6列 | log_window_value=both | 直读 max(read,write) |
| summary | JSON | --output-format=json | json.loads 直读 |

---

## 六、Issues（历史问题知识库）

本仓库的 [Issues](https://github.com/Mrsuperding/diskbench_max/issues) 是项目开发过程中踩坑的完整知识库（67 个），每个 issue 包含：**现象 → 定位过程 → 根因 → 影响 → 修复方案（结合代码）→ 护栏测试**。

标签体系：`lesson`（历史教训）、`bug`、`unresolved`、`mysql`、`ssh`、`fio`、`pipeline`、`device-lock`、`frontend`、`infra`、`testing`、`process`、`data-parsing` 等。

每个历史 bug 都有对应的护栏测试（`tests/unit/` 下同名文件），防止回归。

---

## 七、相关文档

- [API 文档](docs/API_DOCUMENT.md) — 全部 REST 接口
- [特性树](docs/FEATURE_TREE.md) — 功能清单与 E2E 覆盖映射
- [数据库同步指南](docs/DATABASE_SYNC_GUIDE.md)
- [Jenkins CI/CD 指南](docs/JENKINS_CICD_GUIDE.md)
