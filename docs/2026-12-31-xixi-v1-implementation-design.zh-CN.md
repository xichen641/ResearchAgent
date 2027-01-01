# Xixi 首版（方案 A）工程实施设计

> **日期**：2026-12-31  
> **状态**：已确认实施（依据 `../ResearchAgentDesign/docs/` 2026-12-31 定稿设计在 `dev` 分支落地首版）  
> **上游权威设计**：
> - `../ResearchAgentDesign/docs/Xixi本机首版.md`
> - `../ResearchAgentDesign/docs/Xixi首版数据模型与接口契约.md`
> - `../ResearchAgentDesign/docs/Xixi本地Codex订阅运行时.md`
> - `../ResearchAgentDesign/docs/Xixi工作台与核心页面设计.md`
> - `../ResearchAgentDesign/docs/Xixi重构方案.md`
> - `../ResearchAgentDesign/docs/Xixi整体评测改进方案.md`

---

## 1. 目标与非目标

### 1.1 已确认的目标（首版产出范围）

1. **实验室服务器核心服务（`backend/`）**：
   - Python 3.12 + FastAPI + Pydantic v2 + PostgreSQL 17（`psycopg 3` + Alembic）+ 本地内容寻址 `BlobStore` + 独立 `worker-ingest` 进程。
   - 默认仅绑定 `127.0.0.1:8000`（配合 SSH 端口转发或 Tailscale），所有 `/api/v1/*` 接口强制 Bearer Token（仅存储/比对 SHA-256 摘要，无有效令牌返回 `401`）。
   - PostgreSQL 17 作为唯一状态真源：落库 16 张核心物理表、`pg_trgm` 与 `pgvector` 扩展、复合延迟外键、`NUMERIC(16,6)` 精确数值、`FOR UPDATE SKIP LOCKED` 解析队列与 `WITH RECURSIVE` 依赖传播。
   - 论文导入与结构化阅读：上传 PDF 按 SHA-256 落 `BlobStore`，支持 HTTP `Range`（`200`/`206`）流式回读；异步调用可插拔 `PaperParser`（MinerU / Docling），不可用时自动降级 `pypdfium2` 按页文本（`fallback_to_pages=true`），扫描件无文字层明确标为 `no_text_layer`；支持高清页 PNG 渲染缓存、整表原子读取、PG 全文词法检索（明确返回 `mode="pg_lexical_only"`）与软删除保留原件。
   - 实验方案、单次运行、追加式结果修订与纯确定性对比：`operation_id` + `request_hash` 幂等、`expected_revision` 乐观锁（冲突返 `409`）、未填条件保持 `NULL` 严禁默认值回填、`Decimal`/`NUMERIC` 精确百分点差值、百分数与小数拒绝静默换算、`comparable / incomparable / incomplete` 三态判定。
   - 跨端三步问答协同与外层科研 Harness：`runs/preview`、`runs/prepare`（单事务回收过期租约、写用户消息、锁定 `LockedEvidenceBundle`、签发 `execution_generation` 与 90s `lease_expires_at`、导出 Pydantic v2 `output_json_schema`）、`runs/heartbeat`、`runs/complete`（代次硬校验、引文 NFKC + 跨行连字符规范化核验、`basis_refs` 记录、AI 变更建议强制降级为 `research_draft`）、`runs/fail`、`runs/cancel`（原子递增代次并置 `cancelled` 立即释放单会话活跃约束）。
   - 研究判断（`research_note`）、对象与依赖级草稿确认（依赖失效返 `409 STALE_DEPENDENCY`）、`WITH RECURSIVE` 待复核推导及历史消息 `stale_basis` 自动检测。
   - 一键服务器一致性备份与校验恢复脚本（`pg_dump -Fc` + `blobs/` SHA-256 清单，不包含任何 Token 或凭据）。

2. **自己电脑轻量客户端（`client/`）**：
   - Electron + TypeScript + React 19 + Vite + Tailwind v4 + `pdfjs-dist` + TanStack Query + Zustand。
   - Renderer 严格启用 `sandbox: true`、`contextIsolation: true`、`nodeIntegration: false`；Electron 主进程**不建本地业务数据库**，仅暴露 `connection:*`、`localProviders:*`、`localChat:*` 三组本机专属 IPC。
   - 系统钥匙串（Electron `safeStorage`）加密保存服务器地址与 Bearer Token。
   - `CodexAppServerAdapter` 与实测 `codex-cli 0.169.0` 协议对齐：优先定位本机原生 `codex.exe`/`codex`，只读复用默认 `~/.codex` 绝不修改 `~/.codex/config.toml`，隔离空临时 `cwd`，剥离 API Key 环境变量，`account/read` + `account/rateLimits/read` 双协议协商与零 PII 脱敏诊断（落本机 `provider_probe.jsonl`），两阶段模型发现（`model/list` + 无科研资料最小推理探针），受控运行（`ephemeral: true`、`sandbox: "read-only"`、`approvalPolicy: "never"`、`sandboxPolicy: { type: "readOnly", networkAccess: false }`），自动拒绝所有服务端反向审批请求；配合 `ResearchToolGuard` 实现 20s 心跳续期、预算上限与版本白名单校验。
   - 三栏科研工作台（忠实遵循 `Xixi工作台与核心页面设计.md`）：左栏资源导航、中栏多视图（PDF.js 阅读器含目录/整表/选区划词/引文高亮跳页、实验方案与运行及修订账本、确定性运行对比表、待处理草稿与依赖复核）、右栏 Codex 助手（统一模型选择器与计费徽标、发送前范围预览、流式渲染与停止重发、依据已变化徽标、无 Codex/断外网降级保护）。

3. **工程化、部署与质量门禁**：
   - 替换旧 `backend/`、`frontend/`、`infra/`，保留 `evaluation/` 回归基线数据集及所有 `.gitignore` 覆盖的本地私有目录（`data/`、`datasets/`、`backups/`、`.env`、`opendesign-projects/`）。
   - 提供零 Redis / 零 Celery / 零 MinIO 的实验室服务器 `infra/compose.yaml`（PostgreSQL 17 + `pgvector`、FastAPI API、`worker-ingest` 及可选解析服务 profile）。
   - 更新 `.github/workflows/ci.yml`，同时覆盖后端（Ruff + Pyright + pytest）与客户端（TypeScript typecheck + Vitest + Vite/Electron build）。

### 1.2 非目标（二期及以后，不在首版范围）

- 多租户团队权限与账号体系。
- 客户端本地业务数据库与双库双向离线同步。
- 聊天混合指令前置自动直写实验数据（首版实验数据在面板保存，AI 变更建议仅产生 `research_draft` 经用户确认后生效）。
- `api_key`、`local_model`（`execution_mode = 'server_managed'`）、独立 `embedding`/`rerank` 向量写入与多空间切换 UI（后端与表结构已原生预留扩展位，但不启用静默切换）。
- 远程实验代码自动提交与算力调度。

---

## 2. 仓库目录与模块职责

```text
ResearchAgent/
├── backend/                        # 实验室服务器核心服务 (Python 3.12 + uv)
│   ├── migrations/                 # Alembic 迁移 (0001_xixi_v1_schema.py)
│   ├── src/xixi_server/
│   │   ├── config.py               # 环境变量与安全边界配置
│   │   ├── security.py             # Bearer Token SHA-256 校验、UUIDv7、request_hash
│   │   ├── schemas/                # Pydantic v2 单一契约真源 (HTTP + Harness outputSchema)
│   │   ├── domain/                 # 纯确定性领域逻辑
│   │   │   ├── text_norm.py        # NFKC + 英文跨行连字符规范化 + 引文匹配
│   │   │   ├── comparison.py       # Decimal 确定性运行对比与三态可比性判定
│   │   │   ├── dependency.py       # 依赖失效传播与 stale_basis 推导
│   │   │   └── harness.py          # 外层科研 Harness (证据包组装、引文核验、草稿降级)
│   │   ├── storage/                # 持久化边界
│   │   │   ├── blob_store.py       # SHA-256 本地 BlobStore + HTTP Range + 页图缓存
│   │   │   ├── repository.py       # XixiRepository 协议与领域异常定义
│   │   │   └── pg_repository.py    # PostgreSQL 17 生产实现 (psycopg 3 + SKIP LOCKED + WITH RECURSIVE)
│   │   ├── parsing/                # 可插拔文档解析与独立 worker-ingest
│   │   │   ├── protocol.py         # PaperParser 协议与统一结构树输出
│   │   │   ├── mineru_parser.py    # MinerU 适配器
│   │   │   ├── docling_parser.py   # Docling 适配器
│   │   │   ├── pypdfium2_parser.py # pypdfium2 按页回退 + 扫描件识别 + 高清页 PNG 渲染
│   │   │   └── worker.py           # SKIP LOCKED + LISTEN/NOTIFY 异步解析 Worker
│   │   ├── api/                    # FastAPI 路由层 (/api/v1/*)
│   │   └── main.py                 # 应用入口与生命周期
│   └── tests/
│       ├── helpers/                # 内存严格不变量 Repository 替身 (仅限测试)
│       ├── unit/                   # 领域核验、对比、规范化、BlobStore、解析降级单测
│       ├── contract/               # 全接口 HTTP 契约、租约/代次并发、C1/C2/D1/F1 门禁场景测试
│       └── integration/            # 真实 PostgreSQL 17 集成测试 (@pytest.mark.integration)
├── client/                         # 自己电脑轻量桌面客户端 (Electron + TS + React 19 + Vite)
│   ├── electron/                   # Electron 主进程与 preload (零业务 DB)
│   │   ├── main.ts
│   │   ├── preload.ts
│   │   ├── ipcHandlers.ts          # connection:* / localProviders:* / localChat:*
│   │   ├── connectionStore.ts      # safeStorage 加密保存连接与令牌
│   │   ├── codexExecutable.ts      # 可信 codex 二进制解析
│   │   ├── codexTransport.ts       # stdio JSON-RPC 受控子进程传输与进程树回收
│   │   ├── codexAdapter.ts         # CodexAppServerAdapter (0.169.0 协议对齐)
│   │   ├── researchToolGuard.ts    # 20s 租约心跳、调用预算、版本白名单守门
│   │   └── localChatOrchestrator.ts# 跨端三步问答协同与退出清理
│   ├── shared/                     # 主进程与渲染进程共享类型与 OpenAPI 生成 SDK
│   └── src/                        # React 19 + Vite + Tailwind v4 + PDF.js 三栏工作台
│       ├── api/                    # 强类型 REST/Range 客户端封装
│       ├── stores/                 # Zustand 工作台状态与 view-state 同步
│       └── components/             # 三栏骨架、PDF 阅读器、实验管理、运行对比、待处理、Codex 助手、设置
├── infra/                          # 实验室服务器 Docker Compose (PG17 + API + worker-ingest)
├── scripts/                        # 备份恢复脚本、OpenAPI 导出脚本、本机 Codex 登录探针
├── evaluation/                     # 保留的历史 ReID 回归基线资产
└── docs/                           # 仓内实施与 CI 说明文档
```

---

## 3. 关键流程与并发不变量

### 3.1 跨端三步问答与代次/租约保护

1. **预览 (`POST /api/v1/sessions/{session_id}/runs/preview`)**：纯只读计算并回显确切外发清单（摘录字数、选中文档块、运行快照、空间 `records_revision` 及 `retrieval_mode="pg_lexical_only"`）。
2. **锁包与签发租约 (`POST /api/v1/sessions/{session_id}/runs/prepare`)**：在单事务内先将过期租约（`status='running' AND lease_expires_at < now()`）原子递增 `execution_generation` 并收口为 `failed`（`error_code='CLIENT_LEASE_EXPIRED'`）；再按 `(session_id, client_request_id)` 幂等去重；随后写入用户消息、组装 `LockedEvidenceBundle` 与 Pydantic v2 `output_json_schema`，写入 `chat_run(status='running', execution_generation=1, lease_expires_at=now()+90s)` 并写入 `route_locked` 事件。
3. **本机受控流式推理 + 心跳**：客户端拉起受控 `codex app-server`，本地零延迟流式推送 `item/agentMessage/delta` 到 UI，每 20s 调用 `POST /api/v1/runs/{run_id}/heartbeat` 校验代次并续租 90s。
4. **核验落库 (`POST /api/v1/runs/{run_id}/complete`)**：服务器在单事务内执行 `WHERE id=:run_id AND status='running' AND execution_generation=:expected_gen`；若不匹配直接返回 `409 STALE_GENERATION`。通过后用同一 Pydantic v2 模型校验结构化输出、执行引文规范化原文匹配（无法验证的引文标出告警并移除无依据锚点）、记录 `basis_refs`、将候选建议落为 `research_draft`（禁止直写实验结果），写入 `chat_message` 并置 `succeeded`。
5. **停止即解锁 (`POST /api/v1/runs/{run_id}/cancel`)**：服务器单事务递增 `execution_generation` 并置 `cancelled`，立即释放 `idx_chat_run_single_active` 部分唯一索引允许重发；客户端同步对子进程调用 `turn/interrupt`。

### 3.2 实验修订幂等与对象级依赖复核

- 新增/更正指标 (`POST /api/v1/experiment-runs/{run_id}/results`) 与撤回 (`POST /api/v1/experiment-results/{result_id}/withdraw`) 强制校验 `(space_id, operation_id)`：相同 `operation_id` + 相同 `request_hash` 幂等返回原回执；相同 `operation_id` + 不同 `request_hash` 返回 `409 IDEMPOTENCY_CONFLICT`；`expected_revision` 不一致返回 `409 REVISION_CONFLICT` 并附带当前最新修订。
- 草稿确认 (`POST /api/v1/drafts/{draft_id}/confirm`) 仅锁定并复核目标对象及 `dependency_snapshot` 及其上游传递依赖（对象级而非空间全局水位），确认一条草稿不会使同轮无关草稿过期；若任一 `depends_on` 目标已被更正或撤回，返回 `409 STALE_DEPENDENCY` 与完整失效路径。

---

## 4. 数据迁移、兼容与安全边界

- **新旧数据边界**：依据用户明确指令与 `Xixi重构方案.md`，新模型在 `dev` 分支独立起步，不与旧 V1/V2 表双写；仓库内 `evaluation/` 与 `.gitignore` 中的本地数据目录完整保留不动。
- **凭据隔离**：实验室服务器仅保存 `XIXI_SERVER_TOKEN_SHA256`（或启动时对 `XIXI_SERVER_TOKEN` 内存哈希后使用恒定时间比对），绝不存储 `~/.codex` 凭据；备份脚本显式排除 `.env` 与全部令牌。
- **本机 Codex 隔离**：强制只读使用用户默认 `~/.codex`（绝不写 `config.toml`），强制剥离 `OPENAI_API_KEY`/`CODEX_API_KEY`/`CODEX_ACCESS_TOKEN`，绝不静默跨计费源切换。

---

## 5. 验证计划与尚待真实环境验收项

### 5.1 自动化与本机可立即验证项

- **后端静态检查与测试**：`uv run ruff check .`、`uv run pyright src`、`uv run pytest -q tests/unit tests/contract -m "not integration"`，覆盖：
  - 全部 REST 契约与 `401` 鉴权门禁；
  - PDF 上传 SHA-256 副本 + 删除源文件后 HTTP `Range`（`200`/`206`）回读 + MinerU/Docling 不可用自动降级 `pypdfium2` + 扫描件 `no_text_layer`；
  - C1/C2 确定性对比（`incomparable` / `incomplete` / `comparable`，`71.2% - 70.5% = +0.7` 百分点，拒绝百分数小数静默换算）；
  - D1 条件句禁写与草稿降级、F1 依赖失效传播与 `409 STALE_DEPENDENCY`、历史消息 `stale_basis` 标示；
  - 跨端三步问答：幂等 `prepare`、90s 租约超时自动回收 `CLIENT_LEASE_EXPIRED`、`cancel` 即时解锁与旧代次 `409 STALE_GENERATION` 硬拦截、引文核验。
- **客户端静态检查、测试与构建**：`pnpm typecheck`、`pnpm test`（覆盖 `CodexAppServerAdapter` 协议交互、审批请求硬拒绝、`ResearchToolGuard` 预算与白名单、`connectionStore`、核心工作台组件）、`pnpm build`（Electron Main + Preload + React Vite Renderer）。
- **本机真实 Codex 只读探针与型号发现联调**：在当前 Windows 环境使用 `codex-cli 0.169.0` 实测只读登录检测与 `model/list`（零 PII、不改 `~/.codex/config.toml`）。

### 5.2 实验室服务器真实环境验收状态（明确标注）

- **已于 2027-01-01 在实验室 Linux 服务器 `cvlab2025`（`xixi-server`，Ubuntu 22.04.5 LTS / Docker 29.4.0 / Compose v5.1.3）完成真实部署与验证**：
  - `infra/compose.yaml` 启动 `pgvector/pgvector:pg17`（PostgreSQL 17.12，`pg_trgm` 1.6 + `vector` 1.0.0）、`alembic upgrade head`、`api`（`127.0.0.1:8000` 仅回环绑定 + 非 root UID `1000:1000`）与独立 `worker-ingest`；
  - 验证 `/health`（`200`）、未带令牌 `/api/v1/system/info`（`401`）、有效 Bearer Token（仅以 `XIXI_SERVER_TOKEN_SHA256` 存放于 `chmod 600 .env`）鉴权通过（`200`）；
  - 在隔离临时库 `xixi_test` 跑通 `tests/integration/test_pg17_integration.py` 与全部 3 组契约验收门禁（含 C1/C2/D1/F1、90s 租约回收、`cancel` 即时解锁、`409 STALE_GENERATION`、`409 STALE_DEPENDENCY`、`WITH RECURSIVE` 与 `stale_basis`）；
  - 实测独立 `worker-ingest` 异步消费 `parse_now=false` PDF 任务并完成 `pypdfium2_fallback` 解析、HTTP `Range 206` 分片回读、宿主机 BlobStore 文件属主为 `xixi:xixi` (`0600`)，以及 `scripts/backup.sh` 与 `scripts/restore.sh`（含缺少 `--confirm-data-loss` 拒执行、SHA-256 校验、`pg_restore` 与行数核验）。
- **尚待验收项**：
  - 实验室服务器当前两张 RTX 3060 处于 `NVML Driver/library version mismatch (580.196)` 状态，需重启主机恢复 GPU 驱动后再部署真实 MinerU / Docling 服务并跑通 `cs-pilot-v1` 的 3 对跨方向成对题与个人真实论文闭环走查；
  - Windows 安装包环境下 Electron `safeStorage`、无外网仅 SSH 隧道连实验室服务器、以及真实跨设备接续手工验收。
