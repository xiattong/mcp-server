# Web聊天桥接服务

<cite>
**本文引用的文件**   
- [web_chat.py](file://src/mcp_server/web_chat.py)
- [server.py](file://src/mcp_server/server.py)
- [server_sse.py](file://src/mcp_server/server_sse.py)
- [chat_session.py](file://src/mcp_server/chat_session.py)
- [llm_loop.py](file://src/mcp_server/llm_loop.py)
- [pyproject.toml](file://pyproject.toml)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [接口详解](#接口详解)
6. [依赖与数据流分析](#依赖与数据流分析)
7. [性能与容量规划](#性能与容量规划)
8. [安全与鉴权](#安全与鉴权)
9. [前端集成最佳实践](#前端集成最佳实践)
10. [故障排查](#故障排查)
11. [版本与兼容性策略](#版本与兼容性策略)
12. [结论](#结论)

## 简介
Web聊天桥接服务是一个基于 Starlette 的 HTTP 桥，用于把浏览器聊天请求转发给 LLM 与 MCP SSE 服务端。它提供健康检查、多轮对话和会话重置能力，并通过 Authorization 头透传登录令牌，使下游业务接口具备用户身份上下文。

该服务默认监听本地地址与端口，支持通过环境变量调整监听地址、端口以及 MCP 客户端连接参数。CORS 已开启以方便前端开发服务器联调。

## 项目结构
本仓库中与 Web 聊天桥相关的主要代码位于 `src/mcp_server`：
- `web_chat.py`：HTTP 路由、CORS、会话内存管理、SSE 客户端连接与错误处理。
- `chat_session.py`：对话层会话，维护消息历史、工具调用循环与失败回滚。
- `llm_loop.py`：LLM 配置、系统提示词、工具 schema 转换与直连演示。
- `server.py`：MCP 服务端工具与资源定义，包含业务接口鉴权与调用封装。
- `server_sse.py`：MCP SSE 传输启动入口。
- `pyproject.toml`：脚本入口与依赖声明。

```mermaid
graph TB
FE["浏览器前端"] --> WB["web_chat.py<br/>HTTP 桥Starlette"]
WB --> CS["chat_session.py<br/>对话层会话"]
CS --> LL["llm_loop.py<br/>LLM 配置与工具转换"]
WB --> MCPSSE["server_sse.py<br/>MCP SSE 传输"]
MCPSSE --> SRV["server.py<br/>MCP 工具与资源"]
SRV --> API["quan-cuas-server 业务接口"]
```

**图表来源**
- [web_chat.py:193-208](file://src/mcp_server/web_chat.py#L193-L208)
- [chat_session.py:36-131](file://src/mcp_server/chat_session.py#L36-L131)
- [llm_loop.py:27-53](file://src/mcp_server/llm_loop.py#L27-L53)
- [server_sse.py:25-32](file://src/mcp_server/server_sse.py#L25-L32)
- [server.py:128-189](file://src/mcp_server/server.py#L128-L189)

**章节来源**
- [web_chat.py:1-31](file://src/mcp_server/web_chat.py#L1-L31)
- [pyproject.toml:19-24](file://pyproject.toml#L19-L24)

## 核心组件
- HTTP 桥与路由：提供 `/health`、`/chat`、`/reset` 三个端点，启用 CORS 中间件。
- 会话状态：进程内字典保存每个 `session_id` 的消息历史与最近使用时间，按最大会话数与最大轮次裁剪。
- 对话层：复用 `ChatSession`，在单次 HTTP 请求生命周期内建立 MCP SSE 连接，执行 LLM 与工具调用循环。
- LLM 配置：从环境变量读取模型、基地址与密钥；系统提示词约束工具使用行为。
- MCP 服务端：注册算术、问候与无人机演示工具，统一从请求头提取 Authorization 并转发到业务接口。

**章节来源**
- [web_chat.py:56-85](file://src/mcp_server/web_chat.py#L56-L85)
- [web_chat.py:103-190](file://src/mcp_server/web_chat.py#L103-L190)
- [chat_session.py:36-131](file://src/mcp_server/chat_session.py#L36-L131)
- [llm_loop.py:27-53](file://src/mcp_server/llm_loop.py#L27-L53)
- [server.py:128-189](file://src/mcp_server/server.py#L128-L189)

## 架构总览
Web 聊天桥作为 HTTP 网关，将浏览器请求转换为 MCP SSE 调用，并在同一请求任务内完成一轮或多轮工具调用，最终返回 LLM 的最终回答。

```mermaid
sequenceDiagram
participant Browser as "浏览器"
participant Bridge as "web_chat.py"
participant Session as "chat_session.ChatSession"
participant LLM as "OpenAI 兼容 LLM"
participant MCP as "MCP SSE 服务端"
participant Tools as "server.py 工具"
participant Biz as "quan-cuas-server 业务接口"
Browser->>Bridge : "POST /chat {session_id, question}<br/>Authorization : Bearer <token>"
Bridge->>Bridge : "校验 JSON 与 question<br/>解析 session_id"
Bridge->>Session : "构造 ChatSession(client, history)"
Session->>LLM : "创建补全含 tools"
LLM-->>Session : "assistant 消息或 tool_calls"
Session->>MCP : "call_tool(name, arguments)"
MCP->>Tools : "执行工具"
Tools->>Biz : "带 Authorization 的业务请求"
Biz-->>Tools : "JSON 结果"
Tools-->>MCP : "文本结果"
MCP-->>Session : "tool 输出"
Session->>LLM : "继续生成直到无 tool_calls"
LLM-->>Session : "最终回答"
Session-->>Bridge : "answer"
Bridge-->>Browser : "{session_id, answer, model}"
```

**图表来源**
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)
- [chat_session.py:74-127](file://src/mcp_server/chat_session.py#L74-L127)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)

## 接口详解

### 通用说明
- 内容类型：请求体为 JSON 对象。
- 认证：所有写操作需携带 `Authorization: Bearer <accessToken>` 请求头。
- 跨域：服务启用 CORS，允许任意来源、方法与头部，便于前端开发联调。
- 会话：通过 `session_id` 标识一次浏览器会话；未提供时服务端自动生成。

**章节来源**
- [web_chat.py:193-208](file://src/mcp_server/web_chat.py#L193-L208)
- [web_chat.py:115-140](file://src/mcp_server/web_chat.py#L115-L140)

### GET /health
- 用途：健康检查，返回当前连接配置信息。
- 请求：
  - 方法：GET
  - URL：`/health`
  - 认证：不需要
- 响应：
  - 成功：`{ status, mcp_url, model, llm_base_url }`
  - 错误：无（正常返回 ok）

示例请求
```text
GET http://127.0.0.1:8001/health
```

示例响应
```json
{
  "status": "ok",
  "mcp_url": "http://127.0.0.1:8000/sse",
  "model": "gpt-6-sol",
  "llm_base_url": "https://api.openai.com/v1"
}
```

**章节来源**
- [web_chat.py:103-112](file://src/mcp_server/web_chat.py#L103-L112)

### POST /chat
- 用途：提交问题，执行 LLM 与 MCP 工具调用，返回最终回答。
- 请求：
  - 方法：POST
  - URL：`/chat`
  - 认证：需要 `Authorization: Bearer <accessToken>`
  - 请求体：
    - `session_id`：可选字符串，用于多轮对话；未提供则服务端生成
    - `question`：必填字符串，用户问题
- 响应：
  - 成功：`{ session_id, answer, model }`
  - 错误：
    - 400：请求体非 JSON、缺少 question
    - 401：缺少 Authorization 请求头
    - 502：对话失败（MCP 未启动、LLM 配置无效等），附带 hint

请求示例
```text
POST http://127.0.0.1:8001/chat
Authorization: Bearer eyJhbGciOiJIUzI1NiIs...
Content-Type: application/json

{
  "session_id": "a1b2c3d4",
  "question": "帮我启动无人机入侵驱离演示"
}
```

成功响应示例
```json
{
  "session_id": "a1b2c3d4",
  "answer": "演示已启动...",
  "model": "gpt-6-sol"
}
```

错误响应示例
```json
{
  "error": "对话失败：ConnectionError: ...",
  "hint": "请确认 MCP SSE 服务端已启动（uv run mcp-server-sse），当前地址 http://127.0.0.1:8000/sse；同时确认 .env 里的 LLM_API_KEY 等配置有效。"
}
```

**章节来源**
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)

### POST /reset
- 用途：清空指定 `session_id` 的对话历史。
- 请求：
  - 方法：POST
  - URL：`/reset`
  - 认证：不需要
  - 请求体：
    - `session_id`：必填字符串
- 响应：
  - 成功：`{ ok: true, session_id }`
  - 错误：
    - 400：缺少或为空 `session_id`

请求示例
```text
POST http://127.0.0.1:8001/reset
Content-Type: application/json

{
  "session_id": "a1b2c3d4"
}
```

成功响应示例
```json
{
  "ok": true,
  "session_id": "a1b2c3d4"
}
```

**章节来源**
- [web_chat.py:180-190](file://src/mcp_server/web_chat.py#L180-L190)

### 错误码汇总
- 400：请求体格式错误或必填字段缺失
- 401：缺少 Authorization 请求头
- 502：对话失败（MCP 连接、LLM 配置或工具调用异常）

**章节来源**
- [web_chat.py:115-190](file://src/mcp_server/web_chat.py#L115-L190)

## 依赖与数据流分析

### 组件关系
- `web_chat.py` 负责 HTTP 路由、CORS、会话状态与 SSE 客户端连接。
- `chat_session.py` 负责对话历史、工具调用循环与失败回滚。
- `llm_loop.py` 提供 LLM 配置、系统提示词与工具 schema 转换。
- `server.py` 注册 MCP 工具与资源，统一提取 Authorization 并调用业务接口。
- `server_sse.py` 提供 MCP SSE 传输启动方式。

```mermaid
classDiagram
class WebChat {
+create_app()
+health(request)
+chat(request)
+reset(request)
}
class ChatSession {
+ask(question) str
+reset() void
-_run_loop(tools) str
-_ensure_tools() list
}
class LLMConfig {
+MODEL string
+BASE_URL string
+API_KEY string
+SYSTEM_PROMPT string
+mcp_tools_to_openai(mcp_tools) list
+call_tool(client, name, arguments) str
}
class MCPServer {
+start_drone_simulation(ctx, zone_code, speed) str
+stop_drone_simulation(ctx) str
+get_drone_simulation_status(ctx) str
+add(a,b) float
+sub(a,b) float
+multiply(a,b) float
+say_hello(name) str
}
WebChat --> ChatSession : "创建并调用"
ChatSession --> LLMConfig : "使用 LLM 与工具转换"
WebChat --> MCPServer : "通过 SSE 客户端调用工具"
```

**图表来源**
- [web_chat.py:193-208](file://src/mcp_server/web_chat.py#L193-L208)
- [chat_session.py:36-131](file://src/mcp_server/chat_session.py#L36-L131)
- [llm_loop.py:56-88](file://src/mcp_server/llm_loop.py#L56-L88)
- [server.py:128-189](file://src/mcp_server/server.py#L128-L189)

### 数据流
- 浏览器发送 `/chat`，携带 `Authorization` 与 `session_id`。
- 桥服务校验请求，获取或创建会话状态，建立 MCP SSE 连接。
- 对话层追加 user 消息，调用 LLM 生成 assistant 或 tool_calls。
- 工具调用经 MCP 服务端转发到业务接口，携带 Authorization。
- 业务接口返回 JSON，工具层格式化后回填至对话历史。
- LLM 继续生成直至给出最终回答，桥服务返回 `{ session_id, answer, model }`。

**章节来源**
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)
- [chat_session.py:74-127](file://src/mcp_server/chat_session.py#L74-L127)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)

## 性能与容量规划
- 会话上限：进程内最多保留固定数量的会话，超出时淘汰最久未使用的会话。
- 历史裁剪：每个会话最多保留若干完整 user 轮次，避免超长上下文影响性能。
- 超时设置：SSE 客户端连接与读取超时、LLM 工具调用步数限制，防止长时间阻塞。
- 并发模型：Starlette + Uvicorn 异步 I/O，适合高并发短请求场景。

建议：
- 根据实际负载调整会话上限与历史轮次。
- 监控 MCP SSE 连接与 LLM 调用耗时，必要时增加重试与熔断。
- 在生产环境关闭宽松 CORS，仅放行可信域名。

**章节来源**
- [web_chat.py:56-85](file://src/mcp_server/web_chat.py#L56-L85)
- [web_chat.py:145-177](file://src/mcp_server/web_chat.py#L145-L177)
- [chat_session.py:86-127](file://src/mcp_server/chat_session.py#L86-L127)

## 安全与鉴权
- Authorization 透传：浏览器登录后 accessToken 通过 `Authorization: Bearer <token>` 传入桥服务，再原样传给 MCP SSE 客户端，最终由工具层转发到业务接口。
- 不落盘不写日志：令牌仅在请求期间存在于内存，避免泄露风险。
- 业务接口鉴权：工具层统一提取 Authorization，若缺失则返回明确错误提示。
- CORS：默认允许任意来源与方法，仅适用于开发联调；生产应严格限制。

**章节来源**
- [web_chat.py:131-139](file://src/mcp_server/web_chat.py#L131-L139)
- [server.py:54-71](file://src/mcp_server/server.py#L54-L71)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)
- [web_chat.py:202-207](file://src/mcp_server/web_chat.py#L202-L207)

## 前端集成最佳实践
- 请求头：每次 `/chat` 请求必须携带 `Authorization: Bearer <accessToken>`。
- 会话管理：前端维护 `session_id`，首次可让服务端生成，后续复用以保持多轮上下文。
- 错误处理：对 400、401、502 分别提示“请求格式错误”“未登录或令牌失效”“服务不可用或配置错误”。
- 用户体验：长耗时请求显示加载态；失败时提供重试按钮；展示模型名称以便排障。
- 安全：不要在页面日志中打印 accessToken；HTTPS 传输令牌。

**章节来源**
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)

## 故障排查
常见问题与定位步骤：
- 401 缺少 Authorization：确认浏览器登录后正确透传 accessToken。
- 502 对话失败：检查 MCP SSE 服务端是否启动、URL 是否正确、`.env` 中 `LLM_API_KEY` 是否有效。
- 业务接口 401/403：令牌过期或权限不足，引导用户重新登录或联系管理员。
- 工具调用失败：查看 hint 中的 MCP 地址与 LLM 配置提示。

**章节来源**
- [web_chat.py:161-169](file://src/mcp_server/web_chat.py#L161-L169)
- [server.py:98-125](file://src/mcp_server/server.py#L98-L125)

## 版本与兼容性策略
- 协议兼容：LLM 层采用 OpenAI 兼容协议，更换服务商只需调整 `LLM_BASE_URL` 与 `LLM_API_KEY`。
- 向后兼容：
  - `/chat` 请求体新增字段时应保持旧字段可用，并提供默认值。
  - 响应结构变更需保留旧字段，逐步废弃而非直接删除。
- 版本化建议：
  - 在 URL 前缀引入版本，如 `/v1/chat`，便于平滑升级。
  - 在响应中加入 `version` 字段，供前端判断能力。
- 当前实现：
  - 路由未显式版本化，但可通过扩展 `create_app` 添加版本前缀。
  - 错误响应包含 `hint` 字段，便于前端提示与排障。

**章节来源**
- [llm_loop.py:27-32](file://src/mcp_server/llm_loop.py#L27-L32)
- [web_chat.py:193-208](file://src/mcp_server/web_chat.py#L193-L208)

## 结论
Web聊天桥接服务以简洁的 HTTP 接口对接浏览器，结合 MCP SSE 与 LLM 工具调用，实现了多轮对话与业务操作一体化。通过 Authorization 透传与严格的错误提示，既保证了安全性又提升了可维护性。建议在上线前收紧 CORS、引入 URL 版本化与更完善的监控告警，以提升稳定性与可观测性。