---
kind: build_system
name: 基于 uv + pyproject.toml 的 Python 包构建与容器化部署
slug: build_system
category: build_system
scope:
    - '**'
---

## 1. 构建系统概览

本项目是一个 Python MCP Server，采用 **uv**（Astral 提供的现代 Python 包管理与构建工具）作为唯一的依赖解析、虚拟环境创建和包构建入口。没有 Makefile、setup.py、tox.ini、noxfile、CI 配置文件（如 `.github/workflows`、`Jenkinsfile`）或仓库内 `Dockerfile`/`docker-compose.yml`——这些内容仅以示例形式出现在 `docs/MCP智能助手技术方案与部署文档.md` 中。

- 包元数据：`pyproject.toml`
- 依赖锁定：`uv.lock`（含 `requires-python = ">=3.13"` 及多平台 wheel 哈希）
- Python 版本约束：`.python-version` 固定为 `3.13`
- 构建后端：`[build-system] requires = ["uv_build>=0.13.13,<0.14.0"]`，`build-backend = "uv_build"`
- 可执行命令通过 `[project.scripts]` 暴露：`mcp-server`、`mcp-server-sse`、`mcp-client`、`mcp-client-sse`、`web-chat`

## 2. 关键文件

- `pyproject.toml`：项目名 `mcp-server`、版本 `0.1.0`、Python `>=3.13`、运行时依赖（langgraph、mcp[cli]、openai、python-dotenv、starlette、uvicorn）、entry points。
- `uv.lock`：确定性依赖快照，包含 `resolution-markers` 针对 Python 3.13/3.14/3.15 与 PyPy 的多平台解析标记。
- `.python-version`：声明 `3.13`。
- `.env.example`：环境变量模板（LLM_API_KEY、LLM_MODEL、LLM_BASE_URL、CUAS_API_BASE、WEB_CHAT_HOST/PORT、MCP_*、CARBONE_*），注释说明 `.env` 已被 `.gitignore` 忽略。
- `docs/MCP智能助手技术方案与部署文档.md`：集中描述两种部署方式（Docker Compose 与 systemd 裸机）的完整配置片段。

## 3. 架构与约定

### 3.1 依赖与构建流程

- 开发/安装：`uv sync --frozen`（冻结到 `uv.lock`，不升级依赖）。
- 构建分两步（镜像缓存优化）：先 `COPY pyproject.toml uv.lock` 并 `uv sync --frozen --no-dev --no-install-project` 安装纯依赖；再 `COPY src ./src` 并 `uv sync --frozen --no-dev` 安装项目本身。
- 构建产物：`uv build` 会调用 `uv_build` 后端生成 sdist/wheel（由 `pyproject.toml` 的 `[build-system]` 指定）。
- 运行：`uv run <script-name>` 或 `python -m mcp_server.<module>`，二者等价（见文档第 679 行注释）。

### 3.2 容器化（文档示例）

- 基础镜像：`ghcr.io/astral-sh/uv:python3.13-bookworm-slim`，设置 `UV_COMPILE_BYTECODE=1`、`UV_LINK_MODE=copy`。
- 暴露端口：8000（SSE server）、8001（web-chat）。
- 默认启动命令：`python -m mcp_server.server_sse`。
- Compose 定义两个服务：`mcp-server-sse`（`server_sse`）与 `web-chat`（`web_chat`），共享同一镜像，仅启动命令不同。
- `web-chat` 使用 healthcheck 探测 `/health` 端点。

### 3.3 裸机部署（systemd）

文档给出 `mcp-server-sse.service` 与 `web-chat.service` 的 systemd unit 模板，以独立用户 `cuas` 运行，`EnvironmentFile=/opt/mcp-server/.env`，`ExecStart` 指向 `.venv/bin/python -m ...`。

### 3.4 前端构建（Vite）

文档指出前端构建命令为 `pnpm install && pnpm run build-only`（即 `vite build`，默认 `mode=production`），且 `VITE_APP_CHAT_API` 在构建期被内联进 JS，修改后必须重新构建。

## 4. 约定与约束

- **Python 版本**：`pyproject.toml` 要求 `>=3.13`，`.python-version` 固定 `3.13`，Docker 基础镜像亦为 `python3.13`，三者保持一致。
- **依赖锁定**：所有依赖必须通过 `uv.lock` 管理，部署时使用 `--frozen` 禁止自动更新。
- **环境变量隔离**：`.env` 已在 `.gitignore` 中排除，生产配置通过 `docker compose env_file` 或 systemd `EnvironmentFile` 注入；`.env.example` 仅作模板。
- **单 worker 约束**：`web-chat` 会话历史保存在进程内存 `_sessions` 中，必须以单 worker 运行，多副本会导致上下文丢失（文档明确说明）。
- **健康检查**：`web-chat` 提供 `/health` 端点，Compose healthcheck 通过 `urllib.request.urlopen('http://127.0.0.1:8001/health')` 探测。
- **构建后端锁定**：`uv_build` 版本范围严格限定为 `>=0.13.13,<0.14.0`。
- **无 CI / 无仓库内 Dockerfile**：当前仓库未包含 `.github/workflows`、`Jenkinsfile`、`Dockerfile`、`docker-compose.yml`、`Makefile`、`tox.ini`、`pytest.ini` 等文件；相关构建/部署脚本仅在 `docs/MCP智能助手技术方案与部署文档.md` 中以代码块形式给出，属于部署指南而非仓库内可执行构建脚本。

## 5. 结论

该项目的构建体系围绕 **uv + pyproject.toml + uv.lock** 展开，职责边界清晰：`pyproject.toml` 声明元数据与 entry points，`uv.lock` 锁定依赖，`uv_build` 负责打包，容器化与 systemd 部署方案以文档示例形式提供，仓库本身不包含 CI 流水线、Dockerfile 或 Makefile。