# Xixi · AI 原生科研工作台（首版 · 方案 A）

Xixi 首版采用 **「实验室服务器跑核心数据与重解析 + 自己电脑跑前端交互与本机 Codex 订阅」** 的跨端协同架构（详见仓内实施设计 [docs/2026-12-31-xixi-v1-implementation-design.zh-CN.md](docs/2026-12-31-xixi-v1-implementation-design.zh-CN.md) 与设计仓 `../ResearchAgentDesign/docs/`）：

- **实验室服务器（`backend/` + `infra/compose.yaml`）**：
  - Python 3.12 + FastAPI + Pydantic v2 + **PostgreSQL 17 唯一状态真源**（复合延迟外键、`NUMERIC(16,6)` 零浮点误差指标、`tsvector` + `pg_trgm` 全文检索、`pgvector` 二期扩展预留、原生 `FOR UPDATE SKIP LOCKED` 解析队列与 `WITH RECURSIVE` 依赖传播）+ SHA-256 本地 `BlobStore` + 可插拔 `PaperParser`（MinerU / Docling，不可用时自动降级 `pypdfium2` 按页文本）。
  - **零 Redis、零 Celery、零 MinIO**；不存放任何个人 ChatGPT / Codex 订阅凭据；默认仅监听 `127.0.0.1:8000` 并强制验证个人 Bearer Token（SHA-256 恒定时间校验）。
- **自己电脑桌面客户端（`client/`）**：
  - Electron + TypeScript + React 19 + Vite + Tailwind v4 + PDF.js。
  - Renderer 强制开启 `sandbox: true` 与 `contextIsolation: true`；Electron 主进程**不建本地业务数据库**，仅提供 `connection:*`（`safeStorage` 钥匙串加密令牌）、`localProviders:*`（只读复用本机 `~/.codex` 登录态与两阶段模型发现）与 `localChat:*`（跨端三步租约问答、20s 心跳续期、`turn/interrupt` 停止解锁）。

## 快速启动

### 1. 部署实验室服务器（Linux + Docker Compose）

```bash
cp .env.example .env
chmod 600 .env
# 在 .env 中填写 POSTGRES_PASSWORD 与 XIXI_SERVER_TOKEN_SHA256（或 XIXI_SERVER_TOKEN）

docker compose -p xixi-lab -f infra/compose.yaml up -d --build
```

在自己电脑通过 SSH 端口转发连上实验室服务器（或改用个人 Tailscale 私网地址）：

```bash
ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 <user>@<lab-server>
```

### 2. 启动本机桌面客户端（Windows / macOS / Linux）

先确认本机 Codex 登录态（只读零 PII，不修改 `~/.codex/config.toml`）：

```bash
python scripts/check_codex_login.py --json
```

构建并启动桌面客户端：

```bash
cd client
pnpm install
pnpm run build
pnpm run start:electron
```

首次打开在「连接与模型」中填入 `http://127.0.0.1:8000` 与个人 Bearer Token（加密保存至系统钥匙串）即可接续默认研究空间。

## 一致性备份与恢复校验

Linux 实验室服务器：

```bash
./scripts/backup.sh /path/to/backups/xixi-2026-12-31 xixi-lab
./scripts/restore.sh /path/to/backups/xixi-2026-12-31 xixi-lab --confirm-data-loss
```

备份仅包含 `pg_dump -Fc`、`blobs/` PDF 原件与 SHA-256 `manifest.json`，明确排除 `.env`、Bearer Token 与一切个人凭据。

## 验证命令

```powershell
# 后端检查与测试
Set-Location backend
uv sync --locked --group dev
uv run --no-sync ruff check .
uv run --no-sync pyright src
uv run --no-sync pytest -q tests/unit tests/contract -m "not integration"

# 导出 OpenAPI 契约
uv run --no-sync python ..\scripts\export_openapi.py

# 客户端类型检查、单测与构建
Set-Location ..\client
pnpm install --frozen-lockfile
pnpm run typecheck
pnpm test
pnpm run build
```
