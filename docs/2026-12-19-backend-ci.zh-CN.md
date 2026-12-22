# 后端持续集成

目标是让 GitHub Actions 自动运行 pytest、Ruff 和 Pyright。首版只验证后端，不发布、不部署，也不需要私有论文、模型密钥或本地数据库。

## 首版设计

- 通过 `.github/workflows/ci.yml` 在拉取请求、推送到 `main` / `dev` 和手动触发时执行。只授予仓库内容读取权限，不保留检出凭据。
- 一个 Ubuntu 作业共享一次依赖安装。在 `backend` 使用 `.python-version` 指定的 Python 和 `uv sync --locked --group dev`。依赖声明与锁文件不一致时停止，修正声明或更新锁文件后重跑。
- 将三项检查分成独立步骤。安装成功后，即使一项失败，其他检查也继续执行，任一失败使作业失败。取消作业时停止后续检查。
- Ruff 检查整个后端的 lint 规则。Pyright 检查 `src` 下的应用代码。pytest 执行单元测试和未标记为 `integration` 的契约测试，避免启动 Docker 服务。

## 本地复现

从仓库根目录执行以下命令。首次同步会安装锁定的依赖。

```powershell
Set-Location backend
uv sync --locked --group dev
uv run --no-sync ruff check .
uv run --no-sync pyright src
uv run --no-sync pytest -q tests/unit tests/contract -m "not integration"
```

## 验证与边界

三条检查命令应分别返回 0。首次拉取请求还需确认 Linux 上的依赖安装和三个步骤的结果。远端只验证提交中的文件，未跟踪的测试不会自动加入。

本次本地全量 Pyright 检查在测试文件中发现 42 个错误，Ruff 格式检查有 5 个文件需要调整。建议分别清理后再扩大类型检查范围、增加格式检查。需要 PostgreSQL 等服务的集成测试另行规划。
