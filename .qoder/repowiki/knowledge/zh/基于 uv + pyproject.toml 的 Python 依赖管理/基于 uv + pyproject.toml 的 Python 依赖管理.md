---
kind: dependency_management
name: 基于 uv + pyproject.toml 的 Python 依赖管理
slug: dependency_management
category: dependency_management
scope:
    - '**'
---

## 1. 使用的工具与体系

本项目使用 **uv**（Rust 实现的高性能 Python 包管理器）作为唯一的依赖管理与构建工具，配合 PEP 621 风格的 `pyproject.toml` 声明依赖、`uv.lock` 锁定解析结果。

- 依赖声明：`pyproject.toml` 的 `[project]` / `[project.dependencies]` 段
- 版本锁定：`uv.lock`（PEP 751 lockfile，含每个包的 sdist/wheel URL 与 sha256 hash）
- 构建后端：`[build-system].requires = ["uv_build>=0.13.13,<0.14.0"]`，`build-backend = "uv_build"`
- Python 版本约束：`requires-python = ">=3.13"`，同时 `.python-version` 固定为 `3.13`
- 入口脚本：`[project.scripts]` 暴露 `mcp-server`、`mcp-server-sse`、`mcp-client`、`mcp-client-sse`、`web-chat` 五个 CLI

## 2. 关键文件

| 文件 | 作用 |
| --- | --- |
| `pyproject.toml` | 项目元数据、运行时依赖、CLI 入口、构建系统配置 |
| `uv.lock` | 完整解析树（含所有传递依赖）+ 哈希校验，保证可复现安装 |
| `.python-version` | 指定开发/运行 Python 版本为 `3.13` |
| `.env.example` | 环境变量模板（LLM_API_KEY、LLM_MODEL、LLM_BASE_URL、CARBONE_* 等），不纳入版本库 |

## 3. 架构与约定

### 3.1 依赖声明风格
- 直接依赖以 `>=` 下限形式声明，例如 `langgraph>=1.3.6`、`mcp[cli]>=2.3.0`、`openai>=3.66.0`；部分未加版本约束的依赖如 `python-dotenv`、`starlette`、`uvicorn` 由 uv 在生成 lockfile 时取当前最新兼容版本。
- 可选依赖通过 extras 语法引入，如 `mcp[cli]`。
- 构建期依赖与运行时依赖分离：`uv_build` 仅在 `[build-system]` 中声明，不参与运行时。

### 3.2 锁定与可复现性
- `uv.lock` 记录 `version = 1`、`revision = 5`、`requires-python = ">=3.13"` 以及 `resolution-markers`（按 python_full_version 与 PyPy 平台划分解析分支），并逐条列出每个包的 `source.registry`（默认 `https://pypi.org/simple`）、sdist/wheel 的 URL 与 `sha256` 哈希。
- 这意味着安装过程是确定性的：只要 `uv.lock` 不变，任何环境都能得到完全相同的二进制产物。

### 3.3 源码组织与依赖边界
- 业务代码位于 `src/mcp_server/`（server、client、SSE/stdio 客户端、LLM loop、web chat）与 `src/lang_graph/`（joke_demo、order_carbone 示例）。
- 依赖仅集中在 `pyproject.toml`，源码内无 `pip install` 或硬编码的第三方包路径，符合“单一来源”原则。

### 3.4 外部服务与私有化支持
- `.env.example` 明确说明 LLM 调用走 OpenAI 兼容协议，可通过 `LLM_BASE_URL` 切换到 Azure OpenAI、阿里云百炼、本地 Ollama、自建 vLLM 等任意兼容端点；换模型只改 `LLM_MODEL`，换服务商只改 `LLM_BASE_URL` + `LLM_API_KEY`，代码无需改动。
- Carbone 导出工具通过 `npx` 拉起外部 `carbone-mcp`，其 API Key 与 Base URL 通过 `CARBONE_API_KEY` / `CARBONE_BASE_URL` 注入，默认指向 `https://api.carbone.io`，也可指向私有化实例。

## 4. 约定与约束

- **Python 版本**：`pyproject.toml` 要求 `>=3.13`，`.python-version` 固定 `3.13`，两者保持一致。
- **依赖变更流程**：新增/升级依赖应修改 `pyproject.toml` 后重新生成 `uv.lock`，保持二者同步提交。
- **锁文件即真相**：`uv.lock` 中的 `sha256` 哈希用于校验下载包完整性，不得手工编辑。
- **注册源**：当前所有包的 `source.registry` 均为 `https://pypi.org/simple`，未见私有 PyPI 镜像或 `uv` 配置文件（如 `uv.toml`、`UV_INDEX_URL`）；如需接入私有仓库，应在 uv 配置层统一设置而非散落在各文件中。
- **敏感信息隔离**：`.env` 已被 `.gitignore` 忽略，仅 `.env.example` 入仓，API Key 等凭据不进入版本库。
- **构建后端版本区间**：`uv_build>=0.13.13,<0.14.0` 使用半开区间限制，避免跨主版本破坏构建。