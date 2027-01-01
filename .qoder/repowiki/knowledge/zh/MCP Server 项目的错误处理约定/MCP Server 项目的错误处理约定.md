---
kind: error_handling
name: MCP Server 项目的错误处理约定
slug: error_handling
category: error_handling
scope:
    - '**'
---

## 1. 使用的系统/方法

本项目没有自定义的错误类型体系，也没有统一的异常基类或错误码枚举。错误处理主要依赖 Python 标准异常（`RuntimeError`、`ValueError`、`json.JSONDecodeError`、`OSError`、`BaseExceptionGroup`）与 MCP SDK 的 `CallToolResult.is_error` 标记；HTTP 层通过 Starlette 返回带 `error` 字段的 JSON 响应。

## 2. 关键文件

- `src/mcp_server/server.py`：工具实现与业务接口调用，使用 `try/except Exception` 捕获网络层错误并转为 `(False, text)` 元组。
- `src/mcp_server/chat_session.py`：对话会话层，负责历史回滚与交互式输入异常。
- `src/mcp_server/web_chat.py`：Web 聊天桥，集中捕获异常并统一返回 502 JSON 错误。
- `src/mcp_server/client_sse.py`：SSE 客户端连接失败时转 `SystemExit`。
- `src/mcp_server/llm_loop.py`：工具调用结果包装，依据 `result.is_error` 前缀 `[工具执行失败]`。

## 3. 架构与约定

### 3.1 工具层：返回值而非抛出异常
`server.py` 中的 `_request_cuas` 不抛异常，而是返回 `(bool, str)` 元组：成功时 `ok=True`，失败时 `ok=False` 且文本包含原因（缺少凭证、HTTP 401/403、非 JSON 响应等）。上层 `start_drone_simulation` / `stop_drone_simulation` / `get_drone_simulation_status` 根据 `ok` 决定返回给模型的提示文案。这是该模块内“业务错误”的统一表达形式。

### 3.2 网络层：宽泛捕获 + 可读文本
`_request_cuas` 用 `except Exception as exc` 捕获 DNS/TLS/超时等网络错误，返回形如 `"调用业务接口失败（{type(exc).__name__}）：{exc}"` 的文本，避免异常向上传播到 MCP 工具调用框架。

### 3.3 LLM 工具调用：基于 `is_error` 标记
`llm_loop.py` 的 `call_tool` 在 `result.is_error` 为真时返回 `f"[工具执行失败] {text}"`，由 `chat_session.py` 追加进 tool 消息内容，最终由模型自行解读。这是一种“把错误信息作为普通文本传给模型”的策略，而非让异常中断循环。

### 3.4 会话层：历史回滚 + 单轮容错
`ChatSession.ask` 在追加 user 消息后进入 try 块，`except BaseException` 时把 `self.messages` 回滚到快照，保证半截的工具调用消息不会污染下一轮。`run_interactive` 中 `session.ask` 被 `except Exception` 包裹，打印 `[本轮失败] ...` 后继续循环，单轮失败不退出会话。

### 3.5 初始化配置缺失：`RuntimeError` + `SystemExit`
`ChatSession.__init__` 在 `API_KEY` 为空时 `raise RuntimeError("未检测到 LLM_API_KEY...\n...")`；`run_interactive` 和 `run_client` 捕获该 `RuntimeError` 后 `raise SystemExit(str(exc)) from exc`，使 CLI 以非零退出码结束并输出帮助性提示。

### 3.6 Web 层：统一 502 JSON 错误
`web_chat.py` 的 `chat` 路由在 `async with Client(...)` 块外捕获 `(Exception, BaseExceptionGroup, SystemExit)`，调用 `_error_text` 展平 `BaseExceptionGroup`，返回 `{"error": ..., "hint": ...}` 且 `status_code=502`。请求体解析失败、`question` 为空、缺少 `Authorization` 头分别返回 400/401 的 JSON 错误。

### 3.7 进程入口：`SystemExit` 作为终止信号
`client_sse.py` 在连接失败时 `raise SystemExit(\"无法连接到 MCP SSE 服务端...\")`；`chat_session.py` 多处将 `RuntimeError` 转换为 `SystemExit`。顶层不再捕获，交由 Python 解释器输出 traceback 并返回非零退出码。

## 4. 约定与约束

- **工具函数不向上抛业务异常**：`server.py` 中所有对外暴露的 `@mcp.tool()` 函数均通过 `(ok, text)` 或字符串返回值表达失败，异常仅在内部网络调用处被捕获并转文本。
- **LLM 工具失败走 `is_error` 路径**：`llm_loop.call_tool` 依据 `result.is_error` 决定是否加 `[工具执行失败]` 前缀，调用方不应再单独判断异常。
- **会话历史必须可回滚**：`ChatSession.ask` 对 `BaseException` 做快照回滚，任何新增逻辑都应遵循“先快照、再修改、失败即回滚”的模式。
- **CLI 配置缺失用 `RuntimeError` + `SystemExit`**：`ChatSession.__init__` 与两个 run_* 入口共同构成该模式，新入口应复用此方式。
- **Web 错误统一 502 JSON**：`web_chat.chat` 是唯一的异常出口，新增 HTTP 端点应在此 try 块内运行，以便获得一致的 `{error, hint}` 响应格式。
- **`BaseExceptionGroup` 需显式展平**：`web_chat._error_text` 递归展开 `BaseExceptionGroup.exceptions`，捕获处同时匹配 `BaseExceptionGroup`，避免嵌套结构泄露到前端。
- **不记录敏感信息**：`server.py` 注释明确 Authorization 令牌“不落盘、不写日志”，错误文本中只包含 `type(exc).__name__` 与 `str(exc)`，不含 token 内容。
- **无全局错误类型/错误码**：项目未定义自定义异常类或错误码常量，错误语义由文本字段承载，因此新增错误场景时应保持上述文本风格（含原因 + 建议），便于模型理解与用户排查。