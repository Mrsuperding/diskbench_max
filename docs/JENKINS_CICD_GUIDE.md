# Jenkins CI/CD 配置说明 — FIO 性能测试平台

## 一、环境概览

| 组件 | 版本/路径 |
|------|----------|
| 节点 IP | 10.83.51.108 |
| OS | CentOS 7.9.2009 |
| Jenkins | 2.452.4 (LTS), port 8080 |
| Docker CE | 26.1.4 |
| Docker Compose | v2.6.0 |
| MariaDB | 5.5.68 (host 安装, port 3306) |
| Git | 1.8.3.1 |
| Java | OpenJDK 11.0.23 |

## 二、Jenkins 安装步骤（已完成）

### 2.1 离线安装 RPM 包

```bash
# 安装 Java 11
rpm -ivh java-11-openjdk-headless-11.0.23.0.9-2.el7_9.x86_64.rpm

# 安装 Jenkins
rpm -ivh jenkins-2.452.4-1.1.noarch.rpm

# 安装 Git
yum install -y git-1.8.3.1-25.el7_9.x86_64
```

### 2.2 启动 Jenkins

```bash
systemctl start jenkins
systemctl enable jenkins
```

### 2.3 安装插件

58 个插件通过 .jpi 文件离线安装到 `/var/lib/jenkins/plugins/`，包括：
- git (5.5.2) — Git SCM 支持
- credentials-binding — 凭证管理
- workflow-aggregator — Pipeline 支持
- matrix-auth — 权限管理

### 2.4 Admin 账号

- 用户名: `admin`
- 密码: `Block@1234`

## 三、Jenkins Job 配置

### 3.1 Job 基本信息

| 配置项 | 值 |
|--------|-----|
| Job 名称 | `first_test` |
| 类型 | Freestyle Project |
| 描述 | FIO Performance Platform - Docker CI/CD Deploy |
| 自定义 Workspace | `/opt/fio_perf` |
| 并发构建 | 否 |

### 3.2 Source Code Management (Git)

| 配置项 | 值 |
|--------|-----|
| Repository URL | `https://codehub-dg-g.huawei.com/d30036693/fio_perf_platform.git` |
| Credentials | `d30036693` + Personal Access Token (ID: `a0cf9fc9-dc13-401e-a7dd-c2626ec87e12`) |
| Branch Specifier | `*/master` |
| Git 插件版本 | 5.5.2 |

### 3.3 Build Triggers

| 配置项 | 值 |
|--------|-----|
| Poll SCM | ✅ 启用 |
| Schedule | `H/5 * * * *` (每 5 分钟检查一次代码变更) |

> 节点无法接收 Webhook（完全离线），只能用 Poll SCM 轮询。

### 3.4 Build Step (Execute Shell)

```bash
#!/bin/bash
set -e
cd /opt/fio_perf

echo "=== Step 1: Stage Docker deployment files ==="
STAGE=/opt/fio_platform
cp -f $STAGE/Dockerfile.backend .
cp -f $STAGE/Dockerfile.frontend .
cp -f $STAGE/docker-compose.yml .
cp -f $STAGE/nginx.conf .
cp -f $STAGE/run_docker.py .
cp -f $STAGE/requirements-docker.txt .
cp -f $STAGE/.dockerignore .
mkdir -p data/pip-wheels
cp -f $STAGE/data/pip-wheels/*.whl data/pip-wheels/ 2>/dev/null || true
mkdir -p frontend/dist
cp -rf $STAGE/frontend/dist/* frontend/dist/ 2>/dev/null || true
cp -f $STAGE/init_db_mysql_patched.py init_db_mysql.py 2>/dev/null || true
cp -f $STAGE/models/node_device.py models/node_device.py 2>/dev/null || true
cp -f $STAGE/models/task_scenario.py models/task_scenario.py 2>/dev/null || true
echo "Staging complete."

echo "=== Step 2: Build Docker images ==="
docker compose build

echo "=== Step 3: Stop and remove old containers ==="
docker rm -f fio-backend fio-frontend 2>/dev/null || true
docker compose down 2>/dev/null || true

echo "=== Step 4: Start containers ==="
docker compose up -d

echo "=== Step 5: Wait for containers ==="
sleep 10

echo "=== Step 6: Container status ==="
docker ps --format "{{.Names}}: {{.Status}}"

echo "=== Step 7: Health check ==="
curl -s -o /dev/null -w "Backend: %{http_code}\n" http://localhost:5000/api/version
curl -s -o /dev/null -w "Frontend: %{http_code}\n" http://localhost:80/

echo "=== Deploy complete ==="
```

### 3.5 构建流程说明

```
Jenkins Poll SCM (每5分钟)
    ↓ 检测到代码变更
Git fetch + checkout (master 分支)
    ↓
Stage 部署文件 (从 /opt/fio_platform 复制 gitignored 文件)
    ↓
docker compose build (构建后端+前端镜像)
    ↓
docker rm -f + docker compose up -d (重启容器)
    ↓
等待 10 秒 + 健康检查
    ↓
构建成功/失败
```

## 四、Docker 部署架构

### 4.1 容器拓扑

```
节点 10.83.51.108
├── MariaDB 5.5.68 (host, port 3306)
│   └── root@% 已授权, fio_perf 库 (35 表)
├── fio-backend (python:3.13-slim, port 5000)
│   ├── MYSQL_HOST=host.docker.internal
│   ├── pip install from /app/pip-wheels/ (21 wheels, 18MB)
│   ├── CMD: python run_docker.py
│   └── Volume: app-data → /app/data
├── fio-frontend (nginx:alpine, port 80, privileged: true)
│   ├── /usr/share/nginx/html (Vue dist)
│   └── nginx.conf: proxy /api → backend:5000
└── Jenkins (port 8080)
    └── Job: first_test (Poll SCM H/5 * * * *)
```

### 4.2 docker-compose.yml

```yaml
version: '3.8'

services:
  backend:
    build:
      context: .
      dockerfile: Dockerfile.backend
    container_name: fio-backend
    ports:
      - "5000:5000"
    environment:
      - MYSQL_HOST=host.docker.internal
      - MYSQL_PORT=3306
      - MYSQL_USER=root
      - MYSQL_PASSWORD=123456
      - MYSQL_DATABASE=fio_perf
      - STORAGE_BACKEND=mysql
    extra_hosts:
      - "host.docker.internal:host-gateway"
    volumes:
      - app-data:/app/data
    restart: unless-stopped

  frontend:
    build:
      context: .
      dockerfile: Dockerfile.frontend
    container_name: fio-frontend
    ports:
      - "80:80"
    depends_on:
      - backend
    privileged: true
    restart: unless-stopped

volumes:
  app-data:
```

### 4.3 Staging Area (/opt/fio_platform)

部分文件不在 Git 仓库中（被 .gitignore 排除或本地生成），存放在 staging area：

| 文件 | 说明 |
|------|------|
| `Dockerfile.backend` | 后端 Docker 镜像构建文件 |
| `Dockerfile.frontend` | 前端 Docker 镜像构建文件 |
| `docker-compose.yml` | Docker Compose 编排文件 |
| `nginx.conf` | Nginx 反向代理配置 |
| `run_docker.py` | Flask 入口 (debug=False, use_reloader=False) |
| `requirements-docker.txt` | Python 依赖清单 |
| `.dockerignore` | Docker 构建排除规则 |
| `data/pip-wheels/*.whl` | 21 个离线 pip wheels (18MB) |
| `frontend/dist/` | Vue 前端构建产物 (被 .gitignore 排除) |
| `init_db_mysql_patched.py` | MariaDB 5.5 兼容性补丁版 init_db |
| `models/node_device.py` | MariaDB 5.5 兼容性修复版 |
| `models/task_scenario.py` | MariaDB 5.5 兼容性修复版 |

## 五、关键配置

### 5.1 Git 凭证

```bash
# Jenkins .gitconfig (/var/lib/jenkins/.gitconfig)
[http]
    sslVerify = false
[credential]
    helper = store
```

CodeHub 使用华为内部 CA，必须 `sslVerify=false`。

### 5.2 Jenkins 用户 Docker 权限

```bash
usermod -aG docker jenkins
systemctl restart jenkins
```

### 5.3 MariaDB 5.5 兼容性配置

```ini
# /etc/my.cnf.d/innodb_compat.cnf
[mysqld]
innodb_file_format = Barracuda
innodb_large_prefix = ON
innodb_file_per_table = ON
```

### 5.4 MariaDB 用户授权

```sql
GRANT ALL PRIVILEGES ON *.* TO 'root'@'%' IDENTIFIED BY '123456' WITH GRANT OPTION;
FLUSH PRIVILEGES;
```

### 5.5 nginx:alpine EPERM 修复

CentOS 7.9 kernel 3.10 上 nginx:alpine 有 `/run/nginx.pid` EPERM 问题，通过 `privileged: true` 解决。

## 六、访问方式

### SSH 隧道

```bash
ssh -L 8080:localhost:8080 -L 80:localhost:80 -L 5000:localhost:5000 root@10.83.51.108
# 密码: Block@1234
```

### 浏览器访问

| 服务 | URL | 凭证 |
|------|-----|------|
| Jenkins | http://localhost:8080 | admin / Block@1234 |
| 前端 | http://localhost:80/ | - |
| 后端 API | http://localhost:5000/api/version | - |

## 七、运维操作

### 手动触发构建

```bash
# 通过 Jenkins API
curl -s -X POST -u admin:Block@1234 \
  -H "Jenkins-Crumb: <crumb>" \
  http://localhost:8080/job/first_test/build
```

### 查看构建历史

```bash
# Jenkins UI
http://localhost:8080/job/first_test/

# API
curl -s -u admin:Block@1234 \
  http://localhost:8080/job/first_test/api/json
```

### 手动重启容器

```bash
cd /opt/fio_perf
docker compose down
docker compose up -d
```

### 查看容器日志

```bash
docker logs fio-backend --tail 50
docker logs fio-frontend --tail 50
```

## 八、构建验证记录

| Build # | 结果 | 耗时 | 说明 |
|---------|------|------|------|
| #12 | FAILURE | - | 分支名错误 (main → master) |
| #13 | FAILURE | - | jenkins 用户无 Docker 权限 |
| #14 | FAILURE | - | 容器名冲突 (旧容器未移除) |
| #15 | ✅ SUCCESS | 13s | 完整 CI/CD 流程通过 |
