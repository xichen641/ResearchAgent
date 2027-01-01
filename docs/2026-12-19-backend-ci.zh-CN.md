# 持续集成与实验室双环境持续部署（CI/CD）

> **更新日期**：2027-01-01  
> **状态**：已确认实施（依据实验室 `lab-cloud` 跳板 + `cvlab2025` 双环境隔离部署方案）

---

## 1. 目标与非目标

### 1.1 目标
- **持续集成（CI，`.github/workflows/ci.yml`）**：
  - 在推送到 `dev` / `main`、发起 PR 或手动触发时，在 GitHub 官方托管机自动验证：
    1. `backend`：Python 3.12 + `uv 0.11.28` 锁定依赖、Ruff、Pyright、单测与契约门禁（`tests/unit` + `tests/contract`）。
    2. `backend-pg17`：挂载 `pgvector/pgvector:pg17` 服务容器，验证真实 PostgreSQL 17 `alembic upgrade head` 迁移及 `tests/integration/test_pg17_integration.py`。
    3. `client`：Node 22 + `pnpm 10.19.0` 锁定依赖、Renderer + Electron 主进程双 `tsconfig` 类型检查、Vitest 单测及完整打包构建。
- **持续部署（CD，`.github/workflows/deploy.yml`）**：
  - 在实验室主机 `cvlab2025` 上维护完全隔离的 **`prod`（`main` 分支）** 与 **`dev`（`dev` 分支）** 两套容器栈，通过公网跳板机 `lab-cloud` 经 Tailscale 转发到 `cvlab2025` 触发受控部署（主机地址与端口均存于 GitHub Actions Secrets，不写入公开仓库）。
  - **触发策略**：
    - `prod`：`main` 分支推送且 `CI` 全绿后自动部署（`workflow_run`），同时支持在 `main` 分支手动 `workflow_dispatch`（强制拦截非 `main` 分支误发 `prod`）。
    - `dev`：仅允许手动 `workflow_dispatch` 触发（先运行复用 `ci.yml` 门禁，通过后再部署 `dev` 精确 SHA），避免开发期频繁 push 误打断联调。

### 1.2 非目标
- 不在 `lab-cloud`（2 核 / 1.9G 内存 / 无 GPU）部署业务服务或数据库；`lab-cloud` 仅作受限 SSH 跳板。
- 不在 `cvlab2025` 安装常驻 GitHub Self-Hosted Runner，避免公开仓库误触发任意命令风险。
- 不在 Git 仓库或 GitHub Secrets 中存放业务 `.env`、PostgreSQL 密码、Xixi Bearer Token 或个人 `~/.codex` 凭据。
- 不自动把实验室 `API` 或 `PG17` 暴露到公网或局域网（两套环境均仅绑定 `127.0.0.1`）。

---

## 2. 双环境隔离拓扑（`cvlab2025`）

| 维度 | `prod`（`main` 分支） | `dev`（`dev` 分支） |
| --- | --- | --- |
| Compose 项目名 | `xixi-lab` | `xixi-dev` |
| 服务器部署目录 | `/home/xixi/ResearchAgent` | `/home/xixi/ResearchAgent-dev` |
| Docker 后端镜像标签 | `xixi-backend:prod` | `xixi-backend:dev` |
| PG17 独立数据卷 / 端口 | `xixi-lab_xixi_pgdata` / `127.0.0.1:5432` | `xixi-dev_xixi_pgdata` / `127.0.0.1:5433` |
| API 回环端口 | `127.0.0.1:8000` | `127.0.0.1:8001` |
| BlobStore 目录 | `/home/xixi/ResearchAgent/data/xixi-blobs`（`700`） | `/home/xixi/ResearchAgent-dev/data/xixi-blobs`（`700`） |
| 备份目录 | `/home/xixi/ResearchAgent/backups`（`700`） | `/home/xixi/ResearchAgent-dev/backups`（`700`） |
| 个人 Bearer Token | 正式独立令牌（`.env` 仅存 SHA-256） | 测试独立令牌（`.env` 仅存 SHA-256） |
| 本机 SSH 转发命令 | `ssh -L 8000:127.0.0.1:8000 xixi-server` | `ssh -L 8001:127.0.0.1:8001 xixi-server` |

为避免两个环境共用同一本地镜像名导致互相覆盖，`infra/compose.yaml` 通过 `XIXI_BACKEND_IMAGE` 参数化镜像标签（默认 `xixi-backend:local`，服务器 `.env` 分别设置为 `xixi-backend:prod` 与 `xixi-backend:dev`）。

---

## 3. 安全边界与最小权限跳板设计

1. **专用部署密钥对**：生成独立 `ed25519` 部署密钥（不复用个人 `id_rsa`），私钥仅存于 GitHub Actions Secret `XIXI_DEPLOY_SSH_KEY`。
2. **公网跳板机（`lab-cloud`）限制**：在 `ubuntu` 用户的 `~/.ssh/authorized_keys` 为该部署公钥强制绑定：
   ```text
   restrict,port-forwarding,permitopen="<cvlab2025-tailscale-ip>:22",command="/bin/false" ssh-ed25519 ...
   ```
   仅允许 TCP 转发到 `cvlab2025` 的 Tailscale SSH 端口，禁止在 `lab-cloud` 打开 shell、PTY 或转发至其他地址。
3. **目标服务器（`cvlab2025`）白名单分发**：在 `xixi` 用户的 `~/.ssh/authorized_keys` 为该部署公钥强制绑定：
   ```text
   restrict,command="/home/xixi/bin/xixi-deploy-dispatch.sh" ssh-ed25519 ...
   ```
   分发脚本校验 `$SSH_ORIGINAL_COMMAND` 严格匹配 `deploy (prod|dev) <[0-9a-f]{40}>`，拒绝一切其他命令或路径穿越；校验通过后调用对应目录的 `scripts/deploy-local.sh <env> <sha>`。
4. **主机指纹固定**：GitHub Actions 通过 Secret `XIXI_DEPLOY_KNOWN_HOSTS` 固定 `lab-cloud` 与 `cvlab2025` 的主机公钥，启用 `StrictHostKeyChecking=yes`，禁止跳过主机验证。
5. **公开仓库防注入**：`deploy.yml` 仅允许 `workflow_run`（限定 `event == 'push'`、`head_branch == 'main'`、`conclusion == 'success'`）与 `workflow_dispatch` 触发，严禁响应 `pull_request` / `pull_request_target`。

---

## 4. 部署流程、失败处理与回滚

`scripts/deploy-local.sh <env> <commit_sha>` 按固定顺序执行并加文件锁（`flock`）防并发发布：

1. **前置校验**：校验 `.env` 存在、参数合法、仓库远端可拉取目标 `<commit_sha>`。
2. **部署前自动快照备份**：若目标 PG17 容器已运行且存在 `research_space` 表，先调用 `scripts/backup.sh backups/pre-deploy-<timestamp>-<short_sha> <project>` 落盘（排除 `.env` 与所有令牌），并只保留最近 10 份自动发布备份防止磁盘膨胀。
3. **代码精确切换（`git bundle` 优先 + `origin` 回退）**：GitHub Actions 将精确提交打包为自包含 `git bundle` 经受限 SSH 标准输入直传，`deploy-local.sh` 通过 `git bundle verify` 与 `FETCH_HEAD == <commit_sha>` 强校验后 `git checkout --force <commit_sha>`（彻底规避实验室服务器出站直连 GitHub 的网络波动；本地手动运行时仍支持 `git fetch origin` 超时重试回退；且绝不清理被 `.gitignore` 保护的 `.env`、`data/`、`backups/`）。
4. **构建、迁移与滚动重启**：
   - `docker compose -p <project> -f infra/compose.yaml --env-file .env build api`
   - `docker compose -p <project> -f infra/compose.yaml --env-file .env up -d`（自动先执行 `migrate` 容器 `alembic upgrade head`，迁移失败则中止，不启动新 `api`/`worker-ingest`）。
5. **健康探活**：轮询 `http://127.0.0.1:<port>/health`（最多 60s）确认返回 `200` 且服务为 `xixi-server`；超时则打印 `migrate`/`api`/`worker-ingest` 最近日志并以非零码退出。
6. **回滚路径**：
   - 若仅代码异常且无不可逆结构变更：重新触发 `workflow_dispatch` 指定上一稳定提交或回退分支即可。
   - 若涉及数据库迁移异常：在 `cvlab2025` 使用部署前生成的快照目录执行 `scripts/restore.sh backups/pre-deploy-... <project> --confirm-data-loss`，再切回上一稳定 SHA 重建容器。

---

## 5. 本地复现与验证方式

### 本地 CI 复现
```powershell
Set-Location backend
uv sync --locked --group dev
uv run --no-sync ruff check .
uv run --no-sync pyright src
uv run --no-sync pytest -q tests/unit tests/contract -m "not integration"

Set-Location ..\client
pnpm install --frozen-lockfile
pnpm run typecheck
pnpm test
pnpm run build
```

### 首次 CI/CD 端到端验收项
1. 本机验证受限部署私钥：
   - 直接登录 `lab-cloud` 执行命令被拒绝；
   - 经 `lab-cloud` 跳板连 `cvlab2025` 执行非白名单命令（如 `whoami`）被 `xixi-deploy-dispatch.sh` 拒绝。
2. 推送 `dev` 分支至 `origin/dev`，确认 GitHub Actions `CI` 三个作业（`backend`、`backend-pg17`、`client`）全部通过。
3. 手动触发 `Deploy` 工作流（`environment=dev`，分支 `dev`），确认经 `lab-cloud` 自动部署 `cvlab2025` 的 `xixi-dev`（`127.0.0.1:8001`）且 `/health` 与 Bearer Token 鉴权通过，同时 `xixi-lab`（`127.0.0.1:8000`）不受任何影响。
