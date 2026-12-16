# 数据库同步操作手册

> 将本地 MySQL 8.0 数据库同步到远程节点 10.83.51.108 上的 MariaDB 5.5.68

---

## 1. 环境信息

| 项目 | 本地（开发机） | 远程（生产节点） |
|------|---------------|-----------------|
| 数据库 | MySQL 8.0.44 | MariaDB 5.5.68 |
| 地址 | 127.0.0.1:3306 | 10.83.51.108:3306 |
| 用户/密码 | root / 123456 | root / 123456 |
| 数据库名 | fio_perf | fio_perf |
| 表数量 | 35 | 35 |
| 数据量 | ~2,891,597 行（~97MB） | 同步后一致 |

### SSH 连接信息

| 项目 | 值 |
|------|-----|
| 节点 IP | 10.83.51.108 |
| SSH 用户 | root |
| SSH 密码 | Block@1234 |
| SSH 端口 | 22 |

---

## 2. 前置条件检查

### 2.1 确认本地 MySQL 可连接

```bash
# 在开发机（Windows）上执行
cd D:\sofot\fio_perf_platform\fio_perf_platform
.venv\Scripts\python.exe -c "
import pymysql
conn = pymysql.connect(host='127.0.0.1', port=3306, user='root', password='123456', db='fio_perf')
cur = conn.cursor()
cur.execute('SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=\"fio_perf\"')
print(f'Tables: {cur.fetchone()[0]}')
cur.execute('SELECT SUM(table_rows) FROM information_schema.tables WHERE table_schema=\"fio_perf\"')
print(f'Total rows: {cur.fetchone()[0]:,}')
conn.close()
"
```

预期输出：`Tables: 35`，`Total rows: 2,891,597`（或更多）

### 2.2 确认远程 MariaDB 可连接

```bash
# 通过 SSH 在节点上执行
ssh root@10.83.51.108 "mysql -u root -p123456 -e \"SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='fio_perf'\""
```

预期输出：35

### 2.3 确认 MariaDB 兼容性配置

```bash
ssh root@10.83.51.108 "mysql -u root -p123456 -e \"SHOW VARIABLES LIKE 'innodb_large_prefix'; SHOW VARIABLES LIKE 'innodb_file_format';\""
```

预期：`innodb_large_prefix=ON`，`innodb_file_format=Barracuda`

如果不符合，执行：
```bash
ssh root@10.83.51.108 "cat > /etc/my.cnf.d/innodb_compat.cnf << 'EOF'
[mysqld]
innodb_file_format = Barracuda
innodb_large_prefix = ON
innodb_file_per_table = ON
EOF
systemctl restart mariadb"
```

### 2.4 确认 root 远程授权

```bash
ssh root@10.83.51.108 "mysql -u root -p123456 -e \"GRANT ALL PRIVILEGES ON *.* TO 'root'@'%' IDENTIFIED BY '123456' WITH GRANT OPTION; FLUSH PRIVILEGES;\""
```

---

## 3. 表结构同步

### 3.1 初始化表结构（首次部署）

如果远程数据库表不存在，需要先初始化：

```bash
# 在开发机上执行
cd D:\sofot\fio_perf_platform\fio_perf_platform

# 1. 生成 MariaDB 5.5 兼容的初始化脚本
.venv\Scripts\python.exe patch_init_db.py
# 输出: init_db_mysql_patched.py

# 2. 上传到节点
.venv\Scripts\python.exe -c "
from services.ssh.service import SSHService
ssh = SSHService(host='10.83.51.108', port=22, username='root', password='Block@1234')
ssh._ensure_connected()
ssh.upload_file('init_db_mysql_patched.py', '/tmp/init_db_mysql_patched.py')
ssh.run_command(\"sed -i 's/\r$//' /tmp/init_db_mysql_patched.py\")
ssh.close()
print('Uploaded')
"

# 3. 在 Docker 容器中执行初始化
ssh root@10.83.51.108 "docker run --rm --network host -v /tmp/init_db_mysql_patched.py:/app/init_db_mysql_patched.py fio-backend python -c \"
import sys; sys.path.insert(0, '/app')
import init_db_mysql_patched as init
init.init_database()
\""
```

### 3.2 修复表结构差异（增量同步）

本地 MySQL 8.0 可能比远程 MariaDB 多列，需要补齐：

```bash
# 在开发机上执行
cd D:\sofot\fio_perf_platform\fio_perf_platform
PYTHONPATH=. .venv\Scripts\python.exe data\jenkins-plugins\fix_schema_diff.py
```

该脚本会：
- 对比本地和远程所有表的列
- 自动生成 ALTER TABLE 语句补齐缺失列
- 执行 ALTER TABLE

---

## 4. 数据同步

### 4.1 全量同步（32 个大表 + 中小表）

```bash
cd D:\sofot\fio_perf_platform\fio_perf_platform
PYTHONPATH=. .venv\Scripts\python.exe data\jenkins-plugins\sync_mysql_via_tunnel.py
```

**脚本工作原理**：
1. 通过 paramiko 创建 SSH 隧道（本地 13306 → 远程 3306）
2. 连接本地 MySQL（127.0.0.1:3306）和远程 MariaDB（127.0.0.1:13306）
3. `SET FOREIGN_KEY_CHECKS=0` 禁用外键检查
4. 按字母序逐表同步，每批 1000 行 INSERT
5. 进度显示（百分比 + 速度）

**预期结果**：32/35 表成功，`tasks` 表可能因 `max_allowed_packet` 超限失败

### 4.2 剩余表同步（tasks 等大行表）

```bash
cd D:\sofot\fio_perf_platform\fio_perf_platform
PYTHONPATH=. .venv\Scripts\python.exe data\jenkins-plugins\sync_remaining_tables.py
```

**脚本特点**：
- 专为 `tasks`、`test_cases`、`test_host_configs`、`workspaces` 4 个表设计
- `BATCH_SIZE = 1`（逐行 INSERT，避免 packet 超限）
- `SET GLOBAL max_allowed_packet=67108864`（64MB）
- 重连以使 GLOBAL 参数生效
- 先 DELETE 清空已有数据再插入

**预期结果**：4 表全部成功（~15 秒）

### 4.3 验证同步完整性

```bash
cd D:\sofot\fio_perf_platform\fio_perf_platform
PYTHONPATH=. .venv\Scripts\python.exe data\jenkins-plugins\verify_sync.py
```

**验证逻辑**：
- 对比本地和远程每个表的行数
- 全部 35 表行数一致 = 同步成功

**预期输出**：
```
Table                          Local       Remote Match
-----------------------------------------------------------------
baseline_categories                8            8 YES
baseline_environments            150          150 YES
...
latency_samples             1,866,303    1,866,303 YES
iostat_samples                963,193      963,193 YES
...
workspaces                         6            6 YES
-----------------------------------------------------------------

All 35 tables match: YES
```

---

## 5. 增量同步（日常使用）

如果后续本地数据库有新数据，只需重新执行步骤 4.1 + 4.2 + 4.3 即可。
脚本会先 DELETE 远程表数据再 INSERT，所以是全量覆盖式同步。

**注意**：如果只同步部分表，可以修改 `sync_mysql_via_tunnel.py` 中的 `TABLES` 列表。

---

## 6. 常见问题排查

### 6.1 `max_allowed_packet` 超限

**错误**：`pymysql.err.OperationalError: (1153, "Got a packet bigger than 'max_allowed_packet' bytes")`

**原因**：`tasks` 表某些行数据超过 MariaDB 默认 packet 限制（通常 1MB）

**解决**：使用 `sync_remaining_tables.py`（batch_size=1 + SET GLOBAL max_allowed_packet=64MB）

### 6.2 SSH 隧道连接失败

**错误**：`ConnectionRefusedError: [WinError 10061]`

**原因**：SSH 隧道端口被占用或 SSH 连接失败

**解决**：
```bash
# 检查端口是否被占用
netstat -ano | findstr :13306
# 杀掉占用进程
taskkill /PID <PID> /F
# 重新执行同步脚本
```

### 6.3 MariaDB 5.5 DDL 不兼容

| 错误码 | 原因 | 解决 |
|--------|------|------|
| 1067 | `DATETIME DEFAULT CURRENT_TIMESTAMP` 不支持 | 改用 `TIMESTAMP DEFAULT CURRENT_TIMESTAMP` |
| 1293 | 每表只允许一个 TIMESTAMP 用 CURRENT_TIMESTAMP | `updated_at` 改用 `DATETIME DEFAULT NULL` |
| 1071 | utf8mb4 索引超 767 字节 | 添加 `ROW_FORMAT=DYNAMIC` + `innodb_large_prefix=ON` |
| 1146 | INDEXES_SQL 在不存在的表上创建索引 | `except Exception` 替代 `except OperationalError` |

### 6.4 表结构不一致

**症状**：同步时报 `Unknown column` 或数据错位

**解决**：重新执行 `fix_schema_diff.py` 补齐缺失列

### 6.5 外键约束错误

**错误**：`Cannot add or update a child row: a foreign key constraint fails`

**解决**：同步脚本已包含 `SET FOREIGN_KEY_CHECKS=0`，如果仍报错检查脚本是否修改

---

## 7. 脚本文件清单

| 脚本 | 用途 | 位置 |
|------|------|------|
| `patch_init_db.py` | 生成 MariaDB 5.5 兼容的初始化脚本 | 项目根目录 |
| `fix_schema_diff.py` | 对比并修复表结构差异 | `data/jenkins-plugins/` |
| `sync_mysql_via_tunnel.py` | 全量数据同步（32 表，batch=1000） | `data/jenkins-plugins/` |
| `sync_remaining_tables.py` | 剩余表同步（4 表，batch=1） | `data/jenkins-plugins/` |
| `verify_sync.py` | 验证同步完整性（35 表行数对比） | `data/jenkins-plugins/` |
| `check_local_mysql.py` | 检查本地 MySQL 数据量 | `data/jenkins-plugins/` |

---

## 8. 快速操作（一键同步）

如果所有前置条件已满足（表结构已初始化、兼容性配置已设置），只需执行 3 条命令：

```bash
cd D:\sofot\fio_perf_platform\fio_perf_platform

# 1. 全量同步（32 表）
PYTHONPATH=. .venv\Scripts\python.exe data\jenkins-plugins\sync_mysql_via_tunnel.py

# 2. 剩余表同步（4 表）
PYTHONPATH=. .venv\Scripts\python.exe data\jenkins-plugins\sync_remaining_tables.py

# 3. 验证
PYTHONPATH=. .venv\Scripts\python.exe data\jenkins-plugins\verify_sync.py
```

**预计耗时**：
- 全量同步：~5-10 分钟（取决于网络，含 280 万行数据）
- 剩余表：~15 秒
- 验证：~30 秒
