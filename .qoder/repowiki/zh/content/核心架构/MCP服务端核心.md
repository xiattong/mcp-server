# MCP服务端核心

<cite>
**本文引用的文件**   
- [server.py](file://src/mcp_server/server.py)
- [__init__.py](file://src/mcp_server/__init__.py)
- [__main__.py](file://src/mcp_server/__main__.py)
- [server_stdio.py](file://src/mcp_server/server_stdio.py)
- [server_sse.py](file://src/mcp_server/server_sse.py)
- [chat_session.py](file://src/mcp_server/chat_session.py)
- [llm_loop.py](file://src/mcp_server/llm_loop.py)
- [web_chat.py](file://src/mcp_server/web_chat.py)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [关键组件详解](#关键组件详解)
6. [依赖关系分析](#依赖关系分析)
7. [性能与可靠性考虑](#性能与可靠性考虑)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：扩展指南](#附录扩展指南)

## 简介

本仓库的 `mcp-server` 是一个基于 `mcp.server.mcpserver.MCPServer` 的示例式 MCP 服务端。它把“能力定义”和“传输方式”解耦：工具、资源、鉴权、业务接口调用都集中在模块级 `MCPServer` 实例上，而 stdio 与 SSE 两种启动方式只负责选择传输层。

当前服务暴露的能力包括：

- 基础算术与问候工具。
- 无人机入侵驱离演示控制工具：启动、停止、查询状态。
- 一个字符串类型的模板资源。
- 通过浏览器登录令牌透传，调用后端 quan-cuas-server 业务接口。

文档重点说明：

- `MCPServer` 实例如何初始化。
- `@mcp.tool()` 装饰器的工作原理，以及结构化输出与非结构化输出的区别。
- 业务工具的鉴权机制：Authorization 头提取、Bearer 令牌处理、错误提示。
- 无人机演示工具的参数验证、API 调用与响应格式化。
- 工具调用的上下文管理、错误回滚与日志记录。
- 如何添加新工具和自定义资源。

## 项目结构

```mermaid
graph TB
A["src/mcp_server"] --> B["server.py<br/>MCPServer 实例、工具、资源、鉴权"]
A --> C["server_stdio.py<br/>stdio 传输入口"]
A --> D["server_sse.py<br/>SSE 传输入口"]
A --> E["__init__.py<br/>导出 main 与 mcp"]
A --> F["__main__.py<br/>python -m 入口"]
A --> G["chat_session.py<br/>多轮对话会话"]
A --> H["llm_loop.py<br/>LLM 配置、工具转换、直连演示"]
A --> I["web_chat.py<br/>浏览器聊天桥"]
```

**图表来源**

- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)
- [server_stdio.py:1-19](file://src/mcp_server/server_stdio.py#L1-L19)
- [server_sse.py:1-37](file://src/mcp_server/server_sse.py#L1-L37)
- [__init__.py:1-11](file://src/mcp_server/__init__.py#L1-L11)
- [__main__.py:1-7](file://src/mcp_server/__main__.py#L1-L7)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)
- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)

### 职责划分

| 文件 | 主要职责 |
|---|---|
| `server.py` | 定义 `MCPServer` 实例、工具、资源、鉴权、业务接口请求封装 |
| `server_stdio.py` | 以 stdio 传输启动 `MCPServer` |
| `server_sse.py` | 以 SSE 传输启动 `MCPServer` |
| `__init__.py` | 对外导出 `main` 和 `mcp` |
| `__main__.py` | 支持 `python -m mcp_server` 启动 |
| `chat_session.py` | 维护一次连接上的多轮对话历史、工具调用循环、失败回滚 |
| `llm_loop.py` | LLM 配置、MCP 工具转 OpenAI schema、直连演示、工具结果文本化 |
| `web_chat.py` | 浏览器聊天 HTTP 桥，转发请求并透传 Authorization 头 |

**章节来源**

- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)
- [server_stdio.py:1-19](file://src/mcp_server/server_stdio.py#L1-L19)
- [server_sse.py:1-37](file://src/mcp_server/server_sse.py#L1-L37)
- [__init__.py:1-11](file://src/mcp_server/__init__.py#L1-L11)
- [__main__.py:1-7](file://src/mcp_server/__main__.py#L1-L7)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)
- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)

## 核心组件

### MCPServer 实例初始化

模块级 `MCPServer` 在导入 `server.py` 时创建，名称为 `mcpserver-demo`。所有工具和资源都注册在这个实例上。

- 实例名用于客户端握手时显示服务端名称。
- 工具使用 `@mcp.tool()` 注册。
- 资源使用 `@mcp.resource("greeting://{name}")` 注册。
- 环境变量 `CUAS_API_BASE` 可覆盖业务服务根地址。

**章节来源**

- [server.py:27-31](file://src/mcp_server/server.py#L27-L31)
- [server.py:39-41](file://src/mcp_server/server.py#L39-L41)
- [server.py:128-196](file://src/mcp_server/server.py#L128-L196)

### 工具注册机制

工具通过函数装饰器注册到 `mcp` 实例。当前代码中同时存在两类工具：

| 工具 | 装饰器行为 | 返回值类型 | 用途 |
|---|---|---|---|
| `add` | 默认结构化输出 | `float` | 加法 |
| `sub` | 默认结构化输出 | `float` | 减法 |
| `multiply` | 默认结构化输出 | `float` | 乘法 |
| `say_hello` | 默认结构化输出 | `str` | 问候 |
| `start_drone_simulation` | `structured_output=False` | `str` | 启动无人机演示 |
| `stop_drone_simulation` | `structured_output=False` | `str` | 停止无人机演示 |
| `get_drone_simulation_status` | `structured_output=False` | `str` | 查询无人机演示状态 |

**章节来源**

- [server.py:128-196](file://src/mcp_server/server.py#L128-L196)

### 资源定义

当前只定义了一个字符串资源：

- 资源路径模板：`greeting://{name}`
- 返回内容：根据传入的 `name` 生成问候语
- 该资源可通过 MCP 客户端读取

**章节来源**

- [server.py:192-196](file://src/mcp_server/server.py#L192-L196)

## 架构总览

```mermaid
graph TB
subgraph "浏览器"
Browser["quan-cuas-web 聊天框"]
end
subgraph "Web 聊天桥"
WebChat["web_chat.py<br/>Starlette 应用"]
ChatSession["chat_session.py<br/>多轮对话会话"]
LLMLoop["llm_loop.py<br/>LLM 配置与工具转换"]
end
subgraph "MCP 服务端"
ServerSSE["server_sse.py<br/>SSE 传输"]
ServerStdio["server_stdio.py<br/>stdio 传输"]
ServerCore["server.py<br/>MCPServer、工具、资源、鉴权"]
end
subgraph "业务服务"
CUAS["quan-cuas-server<br/>无人机模拟接口"]
end
Browser --> |"POST /chat<br/>Authorization: Bearer"| WebChat
WebChat --> |"SSE 连接<br/>透传 Authorization"| ServerSSE
WebChat --> |"SSE 连接<br/>透传 Authorization"| ServerStdio
ServerSSE --> ServerCore
ServerStdio --> ServerCore
ServerCore --> |"HTTP 调用"| CUAS
ChatSession --> |"调用 MCP 工具"| ServerCore
LLMLoop --> |"OpenAI 兼容调用"| ChatSession
```

**图表来源**

- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)
- [server_sse.py:1-37](file://src/mcp_server/server_sse.py#L1-L37)
- [server_stdio.py:1-19](file://src/mcp_server/server_stdio.py#L1-L19)
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)

## 关键组件详解

### @mcp.tool() 装饰器工作原理

`@mcp.tool()` 会把 Python 函数注册为 MCP 工具。框架会根据函数签名、类型注解和 docstring 生成工具名称、描述和输入 Schema。

#### 结构化输出

默认情况下，`@mcp.tool()` 使用结构化输出。例如：

- `add(a: float, b: float) -> float`
- `sub(a: float, b: float) -> float`
- `multiply(a: float, b: float) -> float`
- `say_hello(name: str) -> str`

这类工具返回 Python 值后，由 MCP 框架序列化为结构化结果。客户端侧 `result_to_text` 会优先使用 `structured_content`；如果没有结构化内容，再拼接文本块。

#### 非结构化输出

无人机演示工具使用 `@mcp.tool(structured_output=False)`：

- `start_drone_simulation(ctx, zone_code=None, speed=None) -> str`
- `stop_drone_simulation(ctx) -> str`
- `get_drone_simulation_status(ctx) -> str`

这些工具直接返回字符串，适合向模型展示人类可读的业务结果。

#### 结构化与非结构化的差异

| 维度 | 结构化输出 | 非结构化输出 |
|---|---|---|
| 装饰器写法 | `@mcp.tool()` | `@mcp.tool(structured_output=False)` |
| 返回值 | Python 值，如 `float`、`str` | 字符串 |
| 客户端读取 | 优先使用 `structured_content` | 拼接文本块 |
| 适用场景 | 数值、对象、需要被下游程序解析的结果 | 面向模型的人类可读说明 |
| 当前示例 | `add`、`sub`、`multiply`、`say_hello` | 无人机演示相关工具 |

**章节来源**

- [server.py:128-196](file://src/mcp_server/server.py#L128-L196)
- [llm_loop.py:75-88](file://src/mcp_server/llm_loop.py#L75-L88)

### 业务工具鉴权机制

业务工具不保存 token，也不写配置文件。token 由浏览器通过 HTTP 请求头逐次透传。

#### Authorization 头提取流程

```mermaid
flowchart TD
Start(["进入 _extract_authorization"]) --> CheckHeaders["检查 ctx.headers"]
CheckHeaders --> TryAuthorization["尝试读取 authorization"]
TryAuthorization --> TryXCuasAuth["尝试读取 x-cuas-authorization"]
TryXCuasAuth --> TryXCuasToken["尝试读取 x-cuas-token"]
TryXCuasToken --> HasRaw{"是否拿到原始值？"}
HasRaw --> |否| ReturnNone["返回 None"]
HasRaw --> |是| Strip["去除首尾空白"]
Strip --> IsBearer{"是否以 Bearer 开头？"}
IsBearer --> |是| ReturnBearer["返回原始 Bearer 值"]
IsBearer --> |否| WrapBearer["包装成 Bearer 形式"]
WrapBearer --> ReturnWrapped["返回包装后的值"]
```

**图表来源**

- [server.py:44-70](file://src/mcp_server/server.py#L44-L70)

#### 支持的头部字段

| 头部字段 | 大小写敏感 | 说明 |
|---|---|---|
| `authorization` | 否 | 标准 HTTP Authorization 头 |
| `x-cuas-authorization` | 否 | 业务自定义透传头 |
| `x-cuas-token` | 否 | 业务自定义 token 头 |

#### Bearer 令牌处理

- 如果原始值已经是 `Bearer <token>`，则原样返回。
- 如果原始值不是 `Bearer` 开头，则自动补全为 `Bearer <token>`。
- 如果没有任何可用头部，则返回 `None`。

#### 缺少令牌的错误提示

当 `_request_cuas` 发现没有 Authorization 时，不会调用业务接口，而是直接返回失败文本，提示用户：

- 缺少登录凭证。
- 请确认已通过浏览器登录。
- 聊天请求需通过 SSE 或 HTTP 传输并携带 Authorization。
- stdio 传输无法透传请求头。

**章节来源**

- [server.py:44-70](file://src/mcp_server/server.py#L44-L70)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)

### 无人机演示控制工具

#### 工具列表

| 工具 | 方法 | 路径 | 参数 | 副作用 |
|---|---|---|---|---|
| `start_drone_simulation` | POST | `/quan-cuas-server/drone/simulation/start` | `zone_code`、`speed` | 启动演示 |
| `stop_drone_simulation` | POST | `/quan-cuas-server/drone/simulation/stop` | 无 | 停止演示 |
| `get_drone_simulation_status` | GET | `/quan-cuas-server/drone/simulation/status` | 无 | 只读查询 |

#### 参数验证规则

- `zone_code` 可选；只有显式传入时才放入请求体。
- `speed` 可选；只有显式传入时才放入请求体。
- 如果用户没有指定参数，不要编造默认值。
- 演示进行中重复启动会被后端幂等忽略。

#### API 调用流程

```mermaid
sequenceDiagram
participant Client as "MCP 客户端"
participant Tool as "start_drone_simulation"
participant Request as "_request_cuas"
participant Auth as "_extract_authorization"
participant CUAS as "quan-cuas-server"
Client->>Tool : 调用无人机启动工具
Tool->>Request : 构造 body 并发起请求
Request->>Auth : 提取 Authorization
Auth-->>Request : 返回 Bearer 令牌或 None
alt 缺少令牌
Request-->>Tool : 返回失败文本
Tool-->>Client : 返回鉴权错误提示
else 有令牌
Request->>CUAS : POST /drone/simulation/start
CUAS-->>Request : HTTP 响应
Request->>Request : 判断 401、403、其他错误
Request->>Request : 解析 JSON 并格式化
Request-->>Tool : 返回成功或失败文本
Tool-->>Client : 返回最终结果
end
```

**图表来源**

- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)
- [server.py:152-189](file://src/mcp_server/server.py#L152-L189)

#### 响应格式化

业务接口返回的是 RObject 结构，`_format_cuas_payload` 会把它整理成模型可读文本：

- 成功时返回 `(True, 文本)`。
- 失败时返回 `(False, 文本)`。
- 成功且包含 data 时，会把 data 转为 JSON 追加到文本。
- 失败时会带上 code 和消息。

**章节来源**

- [server.py:73-86](file://src/mcp_server/server.py#L73-L86)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)
- [server.py:152-189](file://src/mcp_server/server.py#L152-L189)

### 工具调用的上下文管理、错误回滚与日志记录

#### 上下文管理

- 业务工具接收 `ctx: Context`。
- `ctx.headers` 来自 SSE 或 HTTP 类传输。
- stdio 传输没有 HTTP 请求头，因此业务工具会提示缺少登录凭证。
- web_chat 在每个 `/chat` 请求内建立 MCP SSE 连接，并在任务结束后关闭。

#### 错误回滚

`ChatSession.ask` 在执行一轮提问前保存消息快照。如果工具调用过程中抛出异常，会把历史回滚到快照状态，避免半截 tool_call 污染下一轮对话。

#### 日志记录

- `ChatSession` 支持 `verbose` 开关。
- 命令行模式默认打印工具调用和返回。
- web_chat 使用 `verbose=False`，不在控制台刷中间输出。
- 工具执行失败时，`call_tool` 会在结果前加上 `[工具执行失败]` 前缀。

**章节来源**

- [chat_session.py:36-131](file://src/mcp_server/chat_session.py#L36-L131)
- [llm_loop.py:75-88](file://src/mcp_server/llm_loop.py#L75-L88)
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)

### 浏览器聊天桥与令牌透传

```mermaid
sequenceDiagram
participant Browser as "浏览器"
participant WebChat as "web_chat.py"
participant SSE as "MCP SSE 客户端"
participant Server as "mcp-server-sse"
participant Tool as "无人机演示工具"
Browser->>WebChat : POST /chat + Authorization
WebChat->>WebChat : 校验请求体与 question
WebChat->>WebChat : 校验 Authorization
WebChat->>SSE : 建立 SSE 连接并透传 Authorization
SSE->>Server : MCP 握手与工具调用
Server->>Tool : 调用 start_drone_simulation
Tool->>Tool : 从 ctx.headers 提取 Authorization
Tool->>Tool : 调用 quan-cuas-server
Tool-->>Server : 返回格式化文本
Server-->>SSE : 工具结果
SSE-->>WebChat : 最终回答
WebChat-->>Browser : session_id、answer、model
```

**图表来源**

- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)
- [server.py:54-70](file://src/mcp_server/server.py#L54-L70)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)

**章节来源**

- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)

## 依赖关系分析

```mermaid
graph LR
Init["__init__.py"] --> Stdio["server_stdio.py"]
Init --> Srv["server.py"]
Main["__main__.py"] --> Init
Stdio --> Srv
SSE["server_sse.py"] --> Srv
WebChat["web_chat.py"] --> Chat["chat_session.py"]
WebChat --> LLM["llm_loop.py"]
Chat --> LLM
LLM --> Srv
```

**图表来源**

- [__init__.py:1-11](file://src/mcp_server/__init__.py#L1-L11)
- [__main__.py:1-7](file://src/mcp_server/__main__.py#L1-L7)
- [server_stdio.py:1-19](file://src/mcp_server/server_stdio.py#L1-L19)
- [server_sse.py:1-37](file://src/mcp_server/server_sse.py#L1-L37)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)
- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)

### 耦合与内聚

- `server.py` 是高内聚的核心：工具、资源、鉴权、业务请求都在同一模块。
- `server_stdio.py` 和 `server_sse.py` 低耦合，只负责传输层启动。
- `chat_session.py` 和 `llm_loop.py` 属于客户端侧逻辑，但被 `web_chat.py` 复用。
- 工具与资源只在 `server.py` 定义一次，保证两种传输暴露的能力一致。

### 外部依赖

| 依赖 | 用途 |
|---|---|
| `httpx2` | 异步 HTTP 调用 quan-cuas-server |
| `dotenv` | 加载 `.env` 环境变量 |
| `mcp.server.mcpserver.Context`、`MCPServer` | MCP 协议上下文与服务端实例 |
| `openai.AsyncOpenAI` | LLM 调用（客户端侧） |
| `uvicorn`、`starlette` | web_chat 的 HTTP 服务 |

**章节来源**

- [server.py:18-31](file://src/mcp_server/server.py#L18-L31)
- [llm_loop.py:18-35](file://src/mcp_server/llm_loop.py#L18-L35)
- [web_chat.py:33-54](file://src/mcp_server/web_chat.py#L33-L54)

## 性能与可靠性考虑

### 超时设置

- 业务接口调用使用 `httpx2.AsyncClient(timeout=15.0)`。
- SSE 客户端连接使用 `timeout=10.0` 和 `sse_read_timeout=300.0`。
- MCP 客户端使用 `read_timeout_seconds=60`。

### 最大工具调用轮数

`MAX_STEPS = 8`，防止模型陷入无限工具调用循环。

### 会话内存限制

- `MAX_SESSIONS = 100`，超过时淘汰最久未使用的会话。
- `MAX_TURNS = 10`，按完整 user 轮次裁剪历史。

### 错误分类

| 错误来源 | 处理方式 |
|---|---|
| 缺少 Authorization | 直接返回失败文本，不调用业务接口 |
| HTTP 401 | 提示登录凭证无效或已过期 |
| HTTP 403 | 提示当前账号无权执行操作 |
| HTTP 4xx | 返回状态码与响应片段 |
| 非 JSON 响应 | 返回非 JSON 内容提示 |
| 网络异常 | 返回异常类型与消息 |
| 工具调用失败 | 结果前加 `[工具执行失败]` |
| 对话异常 | 回滚本轮历史，继续会话 |

**章节来源**

- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)
- [llm_loop.py:34-35](file://src/mcp_server/llm_loop.py#L34-L35)
- [web_chat.py:56-60](file://src/mcp_server/web_chat.py#L56-L60)
- [web_chat.py:96-101](file://src/mcp_server/web_chat.py#L96-L101)
- [chat_session.py:74-84](file://src/mcp_server/chat_session.py#L74-L84)

## 故障排查指南

### 常见问题

| 现象 | 可能原因 | 排查建议 |
|---|---|---|
| 无人机工具提示缺少登录凭证 | 使用了 stdio 传输，或未透传 Authorization | 改用 SSE 传输，并确保浏览器登录后透传 `Authorization: Bearer <accessToken>` |
| 返回 HTTP 401 | 令牌无效或已过期 | 重新登录后再试 |
| 返回 HTTP 403 | 当前账号无权限 | 检查账号权限 |
| 业务接口返回非 JSON | 后端返回了 HTML 或其他格式 | 查看响应片段，确认接口地址与网关配置 |
| 对话中断 | 工具调用抛异常 | 查看 `[本轮失败]` 输出，确认 MCP 服务端与 LLM 配置 |
| 历史被污染 | 半截 tool_call 留在消息中 | 依赖 `ChatSession.ask` 的回滚机制，确保异常未被吞掉 |

### 健康检查

`web_chat.py` 提供 `/health` 接口，返回：

- `status`
- `mcp_url`
- `model`
- `llm_base_url`

可用于快速确认 MCP SSE 地址、模型与 LLM 端点配置。

**章节来源**

- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)
- [chat_session.py:74-84](file://src/mcp_server/chat_session.py#L74-L84)
- [web_chat.py:103-112](file://src/mcp_server/web_chat.py#L103-L112)

## 结论

`mcp-server` 采用清晰的分层设计：

- `server.py` 集中定义 MCP 能力。
- `server_stdio.py` 与 `server_sse.py` 只负责传输。
- `chat_session.py` 与 `llm_loop.py` 负责客户端侧对话与工具调用循环。
- `web_chat.py` 作为浏览器聊天桥，完成令牌透传与会话管理。

结构化输出适合程序化结果，非结构化输出适合面向模型的人类可读说明。业务鉴权通过 Authorization 头透传，不落盘、不写日志，符合最小权限与安全原则。无人机演示工具提供了参数可选、错误明确、响应格式化的完整链路。

## 附录：扩展指南

### 添加新工具

推荐步骤：

1. 在 `server.py` 中新增函数。
2. 使用 `@mcp.tool()` 或 `@mcp.tool(structured_output=False)` 装饰。
3. 为函数编写清晰 docstring，作为工具描述。
4. 使用类型注解声明参数与返回值。
5. 如需调用业务接口，复用 `_request_cuas`。
6. 如需读取当前请求头，使用 `ctx.headers`。
7. 如需结构化结果，返回 Python 值；如需人类可读文本，返回字符串。

参考现有工具位置：

- 结构化工具：`add`、`sub`、`multiply`、`say_hello`
- 非结构化业务工具：`start_drone_simulation`、`stop_drone_simulation`、`get_drone_simulation_status`

**章节来源**

- [server.py:128-196](file://src/mcp_server/server.py#L128-L196)

### 添加自定义资源

推荐步骤：

1. 在 `server.py` 中使用 `@mcp.resource("路径模板")` 装饰函数。
2. 路径模板可使用 `{name}` 等占位符。
3. 函数参数对应路径中的占位符。
4. 返回字符串或资源内容。
5. 客户端通过 `read_resource("greeting://Alice")` 读取。

参考现有资源：

- 资源路径模板：`greeting://{name}`
- 读取示例：`greeting://Alice`

**章节来源**

- [server.py:192-196](file://src/mcp_server/server.py#L192-L196)
- [llm_loop.py:114-117](file://src/mcp_server/llm_loop.py#L114-L117)

### 启动方式对比

| 启动方式 | 命令 | 适用场景 | 是否支持 Authorization 透传 |
|---|---|---|---|
| stdio | `python -m mcp_server` | 子进程拉起、本地调试 | 不支持 HTTP 请求头 |
| SSE | `uv run mcp-server-sse` | 浏览器聊天、长连接 | 支持，需通过 web_chat 透传 |

**章节来源**

- [server_stdio.py:1-19](file://src/mcp_server/server_stdio.py#L1-L19)
- [server_sse.py:1-37](file://src/mcp_server/server_sse.py#L1-L37)
- [web_chat.py:17-31](file://src/mcp_server/web_chat.py#L17-L31)