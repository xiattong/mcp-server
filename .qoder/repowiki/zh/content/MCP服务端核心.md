# MCP服务端核心

<cite>
**本文引用的文件**
- [src/mcp_server/server.py](file://src\mcp_server\server.py)
- [src/mcp_server/server_stdio.py](file://src\mcp_server\server_stdio.py)
- [src/mcp_server/server_sse.py](file://src\mcp_server\server_sse.py)
- [src/mcp_server/__init__.py](file://src\mcp_server\__init__.py)
- [src/mcp_server/llm_loop.py](file://src\mcp_server\llm_loop.py)
- [src/mcp_server/chat_session.py](file://src\mcp_server/chat_session.py)
- [src/mcp_server/client_stdio.py](file://src\mcp_server/client_stdio.py)
- [src/mcp_server/client_sse.py](file://src\mcp_server/client_sse.py)
- [src/mcp_server/web_chat.py](file://src\mcp_server/web_chat.py)
- [pyproject.toml](file://pyproject.toml)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [关键组件详解](#关键组件详解)
6. [依赖关系分析](#依赖关系分析)
7. [性能与扩展建议](#性能与扩展建议)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介

本仓库是一个基于 `mcp` 2.x 的 MCP 服务端示例，围绕“能力定义”和“传输方式”解耦的设计展开。工具与资源在模块级 `MCPServer` 实例上注册，stdio 与 SSE 两种传输各自只负责启动方式；对话层、LLM 配置、工具调用循环由客户端侧代码复用。该设计让新增工具或切换传输时改动面最小。

本项目暴露的能力包括：

- 基础算术与问候工具。
- 无人机入侵驱离演示的启动、停止与状态查询工具。
- 一个按模板路径读取的问候资源。
- 通过 SSE 透传浏览器登录令牌，并在工具中转发给业务接口。

## 项目结构

```mermaid
graph TB
A["pyproject.toml<br/>命令入口"] --> B["mcp_server.__init__<br/>导出 mcp 与 main"]
B --> C["server.py<br/>MCPServer 实例、工具、资源"]
C --> D["server_stdio.py<br/>stdio 传输启动"]
C --> E["server_sse.py<br/>SSE 传输启动"]
F["client_stdio.py<br/>子进程连接"] --> G["chat_session.py<br/>多轮对话会话"]
H["client_sse.py<br/>HTTP SSE 连接"] --> G
G --> I["llm_loop.py<br/>LLM 配置、工具 schema 转换、直连演示"]
J["web_chat.py<br/>浏览器聊天桥"] --> H
J --> G
```

**图示来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)
- [src/mcp_server/__init__.py:1-10](file://src\mcp_server\__init__.py#L1-L10)
- [src/mcp_server/server.py:1-196](file://src\mcp_server\server.py#L1-L196)
- [src/mcp_server/server_stdio.py:1-18](file://src\mcp_server\server_stdio.py#L1-L18)
- [src/mcp_server/server_sse.py:1-37](file://src\mcp_server\server_sse.py#L1-L37)
- [src/mcp_server/client_stdio.py:1-58](file://src\mcp_server/client_stdio.py#L1-L58)
- [src/mcp_server/client_sse.py:1-79](file://src\mcp_server/client_sse.py#L1-L79)
- [src/mcp_server/chat_session.py:1-179](file://src\mcp_server/chat_session.py#L1-L179)
- [src/mcp_server/llm_loop.py:1-125](file://src\mcp_server/llm_loop.py#L1-L125)
- [src/mcp_server/web_chat.py:1-222](file://src\mcp_server/web_chat.py#L1-L222)

### 分层职责

| 层级 | 主要文件 | 职责 |
|---|---|---|
| 工程入口 | [pyproject.toml](file://pyproject.toml) | 声明依赖、控制台脚本入口 |
| 包入口 | [src/mcp_server/__init__.py](file://src\mcp_server\__init__.py) | 导出 `mcp` 与默认 `main` |
| 能力定义 | [src/mcp_server/server.py](file://src\mcp_server\server.py) | 注册工具与资源，处理鉴权透传和业务请求 |
| stdio 传输 | [src/mcp_server/server_stdio.py](file://src\mcp_server\server_stdio.py) | 以 stdio 启动 `MCPServer` |
| SSE 传输 | [src/mcp_server/server_sse.py](file://src\mcp_server\server_sse.py) | 以 SSE 启动 `MCPServer` |
| stdio 客户端 | [src/mcp_server/client_stdio.py](file://src\mcp_server/client_stdio.py) | 拉起子进程并复用对话逻辑 |
| SSE 客户端 | [src/mcp_server/client_sse.py](file://src\mcp_server/client_sse.py) | 连接常驻 SSE 服务并复用对话逻辑 |
| 对话层 | [src/mcp_server/chat_session.py](file://src\mcp_server/chat_session.py) | 维护消息历史、工具调用循环 |
| LLM 底层 | [src/mcp_server/llm_loop.py](file://src\mcp_server/llm_loop.py) | LLM 配置、schema 转换、直连演示 |
| 浏览器桥 | [src/mcp_server/web_chat.py](file://src\mcp_server/web_chat.py) | HTTP 接口、会话内存、令牌透传 |

**章节来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)
- [src/mcp_server/__init__.py:1-10](file://src\mcp_server\__init__.py#L1-L10)
- [src/mcp_server/server.py:1-196](file://src\mcp_server\server.py#L1-L196)
- [src/mcp_server/server_stdio.py:1-18](file://src\mcp_server\server_stdio.py#L1-L18)
- [src/mcp_server/server_sse.py:1-37](file://src\mcp_server\server_sse.py#L1-L37)
- [src/mcp_server/client_stdio.py:1-58](file://src\mcp_server/client_stdio.py#L1-L58)
- [src/mcp_server/client_sse.py:1-79](file://d:\caffeine\Tong\mq\mcp-server\src\mcp_server/client_sse.py#L1-L79)
- [src/mcp_server/chat_session.py:1-179](file://src\mcp_server/chat_session.py#L1-L179)
- [src/mcp_server/llm_loop.py:1-125](file://src\mcp_server/llm_loop.py#L1-L125)
- [src/mcp_server/web_chat.py:1-222](file://src\mcp_server/web_chat.py#L1-L222)

## 核心组件

### MCPServer 实例与能力边界

`server.py` 创建模块级 `MCPServer("mcpserver-demo")`，所有工具与资源都注册在该实例上。传输层文件不重复声明能力，保证 stdio 与 SSE 暴露的工具列表一致。

- 工具注册使用 `@mcp.tool()`。
- 结构化输出关闭时使用 `@mcp.tool(structured_output=False)`。
- 资源使用 `@mcp.resource("greeting://{name}")` 定义模板路径。

**章节来源**
- [src/mcp_server/server.py:1-196](file://src\mcp_server\server.py#L1-L196)

### 传输启动

- stdio 传输：[src/mcp_server/server_stdio.py](file://src\mcp_server\server_stdio.py) 调用 `mcp.run(transport="stdio")`。
- SSE 传输：[src/mcp_server/server_sse.py](file://src\mcp_server\server_sse.py) 从环境变量读取 host、port、sse_path，再调用 `mcp.run(transport="sse", ...)`。

**章节来源**
- [src/mcp_server/server_stdio.py:1-18](file://src\mcp_server\server_stdio.py#L1-L18)
- [src/mcp_server/server_sse.py:1-37](file://src\mcp_server\server_sse.py#L1-L37)

### 客户端与对话层

- stdio 客户端：[src/mcp_server/client_stdio.py](file://src\mcp_server/client_stdio.py) 构造 `StdioServerParameters`，拉起子进程。
- SSE 客户端：[src/mcp_server/client_sse.py](file://src\mcp_server/client_sse.py) 拼接 URL，TCP 预探测后使用 `sse_client(url)`。
- 对话层：[src/mcp_server/chat_session.py](file://src\mcp_server/chat_session.py) 维护消息历史、工具调用循环、失败回滚。
- LLM 底层：[src/mcp_server/llm_loop.py](file://src\mcp_server/llm_loop.py) 提供模型配置、MCP 工具转 OpenAI schema、直连演示。

**章节来源**
- [src/mcp_server/client_stdio.py:1-58](file://src\mcp_server/client_stdio.py#L1-L58)
- [src/mcp_server/client_sse.py:1-79](file://src\mcp_server/client_sse.py#L1-L79)
- [src/mcp_server/chat_session.py:1-179](file://src\mcp_server/chat_session.py#L1-L179)
- [src/mcp_server/llm_loop.py:1-125](file://src\mcp_server/llm_loop.py#L1-L125)

### 浏览器聊天桥

[src/mcp_server/web_chat.py](file://src\mcp_server/web_chat.py) 提供 `/health`、`/chat`、`/reset` 三个接口，把浏览器请求中的 `Authorization` 透传给 SSE 客户端，再由 MCP 服务端工具读取并转发到业务接口。

**章节来源**
- [src/mcp_server/web_chat.py:1-222](file://src\mcp_server/web_chat.py#L1-L222)

## 架构总览

```mermaid
sequenceDiagram
participant Browser as "浏览器"
participant WebChat as "web_chat.py"
participant ClientSSE as "client_sse.py"
participant ServerSSE as "server_sse.py"
participant ServerCore as "server.py"
participant Business as "quan-cuas-server"
Browser->>WebChat : "POST /chat 携带 Authorization"
WebChat->>ClientSSE : "构建 SSE 地址并透传 Authorization"
ClientSSE->>ServerSSE : "建立 SSE 连接"
ServerSSE->>ServerCore : "mcp.run(transport='sse')"
WebChat->>ServerCore : "list_tools / call_tool / read_resource"
ServerCore->>Business : "带 Authorization 的业务请求"
Business-->>ServerCore : "JSON 结果"
ServerCore-->>WebChat : "文本化结果"
WebChat-->>Browser : "最终回答"
```

**图示来源**
- [src/mcp_server/web_chat.py:1-222](file://src\mcp_server/web_chat.py#L1-L222)
- [src/mcp_server/client_sse.py:1-79](file://src\mcp_server/client_sse.py#L1-L79)
- [src/mcp_server/server_sse.py:1-37](file://src\mcp_server/server_sse.py#L1-L37)
- [src/mcp_server/server.py:1-196](file://src\mcp_server/server.py#L1-L196)

## 关键组件详解

### MCP 协议基础

MCP 在本项目中体现为三层协作：

1. **能力层**：`MCPServer` 实例注册工具与资源，对外暴露名称、描述、输入 schema 和资源 URI 模板。
2. **传输层**：stdio 作为子进程管道，SSE 作为 HTTP 长连接。两者都通过 `mcp.run(...)` 启动同一能力实例。
3. **客户端层**：`Client` 负责握手、`list_tools`、`call_tool`、`read_resource`；对话层负责把 LLM 的工具调用意图翻译成 MCP 工具调用。

```mermaid
flowchart TD
Start(["客户端连接"]) --> Handshake["握手与协议版本协商"]
Handshake --> ListTools["获取工具列表"]
ListTools --> CallTool["调用工具"]
CallTool --> Result["返回结构化或文本内容"]
Result --> ReadResource["按需读取资源"]
ReadResource --> End(["结束或继续多轮对话"])
```

**图示来源**
- [src/mcp_server/chat_session.py:1-179](file://src\mcp_server/chat_session.py#L1-L179)
- [src/mcp_server/llm_loop.py:1-125](file://src\mcp_server/llm_loop.py#L1-L125)

### 工具注册机制

工具通过装饰器注册到模块级 `mcp` 实例：

- 普通同步工具：`add`、`sub`、`multiply`、`say_hello`。
- 异步业务工具：`start_drone_simulation`、`stop_drone_simulation`、`get_drone_simulation_status`。
- 需要关闭结构化输出的工具使用 `structured_output=False`，以便返回人类可读文本。

```mermaid
classDiagram
class MCPServer {
+tool()
+resource()
+run()
}
class Tools {
+add(a, b) float
+sub(a, b) float
+multiply(a, b) float
+say_hello(name) str
+start_drone_simulation(ctx, zone_code, speed) str
+stop_drone_simulation(ctx) str
+get_drone_simulation_status(ctx) str
}
class Resources {
+get_greeting(name) str
}
MCPServer --> Tools : "注册"
MCPServer --> Resources : "注册"
```

**图示来源**
- [src/mcp_server/server.py:128-196](file://src\mcp_server/server.py#L128-L196)

#### 参数验证与返回值处理

- 参数类型由 Python 函数签名表达，例如 `a: float, b: float`。
- 可选参数使用 `str | None = None` 或 `float | None = None`。
- 返回值统一为字符串，便于模型消费；结构化输出关闭时返回自然语言结果。
- 业务工具内部先校验鉴权，再发起网络请求，最后格式化业务响应。

**章节来源**
- [src/mcp_server/server.py:128-196](file://src\mcp_server/server.py#L128-L196)

### 资源定义

资源使用 `@mcp.resource("greeting://{name}")` 定义模板路径，客户端可通过 `read_resource("greeting://Alice")` 读取。

```mermaid
flowchart TD
Define["定义资源模板 greeting://{name}"] --> Register["注册到 MCPServer"]
Register --> ClientRead["客户端 read_resource('greeting://Alice')"]
ClientRead --> Resolve["解析 name 参数"]
Resolve --> Return["返回 Hello, Alice!"]
```

**图示来源**
- [src/mcp_server/server.py:192-196](file://src\mcp_server/server.py#L192-L196)
- [src/mcp_server/llm_loop.py:114-117](file://src\mcp_server/llm_loop.py#L114-L117)

**章节来源**
- [src/mcp_server/server.py:192-196](file://src\mcp_server/server.py#L192-L196)
- [src/mcp_server/llm_loop.py:114-117](file://src\mcp_server/llm_loop.py#L114-L117)

### 上下文管理与鉴权透传

SSE 场景下，浏览器把 `Authorization` 请求头透传到 `web_chat.py`，再由 `sse_client(headers=...)` 传给 MCP SSE 服务端。服务端工具从 `ctx.headers` 读取令牌，并统一成 `Bearer <token>` 形式。

```mermaid
sequenceDiagram
participant Browser as "浏览器"
participant WebChat as "web_chat.py"
participant SSE as "SSE 客户端"
participant Tool as "server.py 工具"
Browser->>WebChat : "Authorization : Bearer token"
WebChat->>SSE : "headers={'Authorization' : token}"
SSE->>Tool : "ctx.headers 包含 Authorization"
Tool->>Tool : "提取并统一为 Bearer 形式"
Tool->>Business : "转发 Authorization 到业务接口"
```

**图示来源**
- [src/mcp_server/web_chat.py:115-177](file://src\mcp_server/web_chat.py#L115-L177)
- [src/mcp_server/server.py:44-71](file://src\mcp_server/server.py#L44-L71)

**章节来源**
- [src/mcp_server/server.py:44-71](file://src\mcp_server/server.py#L44-L71)
- [src/mcp_server/web_chat.py:115-177](file://src\mcp_server/web_chat.py#L115-L177)

### 工具调用循环

对话层把 LLM 的工具调用意图转换为 MCP 工具调用，最多允许固定轮数，防止模型陷入死循环。

```mermaid
flowchart TD
Ask(["用户提问"]) --> EnsureTools["缓存工具 schema"]
EnsureTools --> LLMCall["调用 LLM 生成 assistant 消息"]
LLMCall --> HasTool{"是否包含 tool_calls"}
HasTool --> |否| ReturnAnswer["返回最终答案"]
HasTool --> |是| LoopTools["逐个执行工具调用"]
LoopTools --> AppendTool["回填 tool 消息"]
AppendTool --> NextStep{"达到最大轮数？"}
NextStep --> |否| LLMCall
NextStep --> |是| StopLoop["放弃并返回空结果"]
```

**图示来源**
- [src/mcp_server/chat_session.py:74-127](file://src\mcp_server/chat_session.py#L74-L127)
- [src/mcp_server/llm_loop.py:56-88](file://src\mcp_server/llm_loop.py#L56-L88)

**章节来源**
- [src/mcp_server/chat_session.py:74-127](file://src\mcp_server/chat_session.py#L74-L127)
- [src/mcp_server/llm_loop.py:56-88](file://src\mcp_server/llm_loop.py#L56-L88)

### 错误处理策略

- 业务接口调用失败时，区分网络异常、HTTP 401、HTTP 403、其他 4xx，以及非 JSON 响应。
- 缺少登录凭证时返回明确提示，说明 stdio 无法透传请求头。
- 对话层对半截工具调用消息进行回滚，避免污染历史。
- 浏览器桥展平 `ExceptionGroup`，给出可读错误文本。

```mermaid
flowchart TD
Request["发起业务请求"] --> AuthCheck{"是否有 Authorization"}
AuthCheck --> |否| NoAuth["返回缺少登录凭证"]
AuthCheck --> |是| HttpCall["发起 HTTP 请求"]
HttpCall --> NetworkError{"网络异常？"}
NetworkError --> |是| NetFail["返回网络错误"]
NetworkError --> |否| StatusCode{"HTTP 状态码"}
StatusCode --> |401| Unauthorized["返回未授权"]
StatusCode --> |403| Forbidden["返回无权限"]
StatusCode --> |>=400| OtherError["返回业务错误"]
StatusCode --> |2xx| ParseJson["解析 JSON"]
ParseJson --> Format["格式化为人类可读文本"]
```

**图示来源**
- [src/mcp_server/server.py:89-126](file://src\mcp_server/server.py#L89-L126)
- [src/mcp_server/chat_session.py:74-127](file://src\mcp_server/chat_session.py#L74-L127)
- [src/mcp_server/web_chat.py:96-101](file://src\mcp_server/web_chat.py#L96-L101)

**章节来源**
- [src/mcp_server/server.py:89-126](file://src\mcp_server/server.py#L89-L126)
- [src/mcp_server/chat_session.py:74-127](file://src\mcp_server/chat_session.py#L74-L127)
- [src/mcp_server/web_chat.py:96-101](file://src\mcp_server/web_chat.py#L96-L101)

### 日志记录与调试技巧

- 直连模式可用于确认连接本身是否通畅，不调用有副作用的工具。
- 交互模式支持 `/reset` 清空历史、`/exit` 退出。
- SSE 客户端在连接前进行 TCP 预探测，给出更清晰的启动提示。
- 浏览器桥提供 `/health` 接口，暴露当前 MCP 地址、模型与 LLM 端点。

**章节来源**
- [src/mcp_server/llm_loop.py:91-125](file://src\mcp_server/llm_loop.py#L91-L125)
- [src/mcp_server/client_sse.py:45-57](file://src\mcp_server/client_sse.py#L45-L57)
- [src/mcp_server/web_chat.py:103-112](file://src\mcp_server/web_chat.py#L103-L112)

### 扩展开发最佳实践

- 新增工具时只在 `server.py` 中添加 `@mcp.tool()` 装饰函数，不要在其他传输文件中重复声明。
- 需要返回人类可读文本的业务工具使用 `structured_output=False`。
- 可选参数使用 `None` 默认值，避免模型编造参数。
- 鉴权相关逻辑集中在 `server.py` 的 `_extract_authorization` 与 `_request_cuas`。
- 浏览器场景必须使用 SSE 传输，因为 stdio 无法透传请求头。

**章节来源**
- [src/mcp_server/server.py:128-196](file://src\mcp_server/server.py#L128-L196)
- [src/mcp_server/server.py:44-71](file://src\mcp_server/server.py#L44-L71)

### 性能优化建议

- 工具 schema 在首次提问时拉取并缓存，避免每次请求重复 `list_tools`。
- 对话历史按完整 user 轮次裁剪，避免超长上下文导致模型报错。
- 会话内存设置上限并按最近使用时间淘汰旧会话。
- 工具调用最多允许固定轮数，防止模型陷入无限循环。
- SSE 客户端连接超时与读超时分开配置，避免长连接阻塞。

**章节来源**
- [src/mcp_server/chat_session.py:64-72](file://src\mcp_server/chat_session.py#L64-L72)
- [src/mcp_server/chat_session.py:86-127](file://src\mcp_server/chat_session.py#L86-L127)
- [src/mcp_server/web_chat.py:56-94](file://src\mcp_server/web_chat.py#L56-L94)
- [src/mcp_server/client_sse.py:60-68](file://src\mcp_server/client_sse.py#L60-L68)

## 依赖关系分析

```mermaid
graph LR
PyProject["pyproject.toml"] --> Init["mcp_server.__init__"]
Init --> ServerCore["server.py"]
ServerCore --> Stdio["server_stdio.py"]
ServerCore --> Sse["server_sse.py"]
ClientStdio["client_stdio.py"] --> ChatSession["chat_session.py"]
ClientSse["client_sse.py"] --> ChatSession
ChatSession --> LlmLoop["llm_loop.py"]
WebChat["web_chat.py"] --> ClientSse
WebChat --> ChatSession
```

**图示来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)
- [src/mcp_server/__init__.py:1-10](file://src\mcp_server\__init__.py#L1-L10)
- [src/mcp_server/server.py:1-196](file://src\mcp_server/server.py#L1-L196)
- [src/mcp_server/server_stdio.py:1-18](file://src\mcp_server\server_stdio.py#L1-L18)
- [src/mcp_server/server_sse.py:1-37](file://src\mcp_server\server_sse.py#L1-L37)
- [src/mcp_server/client_stdio.py:1-58](file://src\mcp_server/client_stdio.py#L1-L58)
- [src/mcp_server/client_sse.py:1-79](file://src\mcp_server/client_sse.py#L1-L79)
- [src/mcp_server/chat_session.py:1-179](file://src\mcp_server/chat_session.py#L1-L179)
- [src/mcp_server/llm_loop.py:1-125](file://src\mcp_server/llm_loop.py#L1-L125)
- [src/mcp_server/web_chat.py:1-222](file://src\mcp_server/web_chat.py#L1-L222)

### 耦合与内聚

- 能力定义高度内聚于 `server.py`，传输层仅负责启动方式。
- 客户端与对话层解耦传输细节，`chat_session.py` 只关心已连接的 `Client`。
- 浏览器桥复用 `client_sse.py` 的地址构建逻辑，避免重复配置。

### 外部依赖

- `mcp` 提供 `MCPServer`、`Context`、`Client`、`StdioServerParameters`、`sse_client`。
- `openai` 用于 LLM 对话与 function-calling。
- `starlette` 与 `uvicorn` 用于浏览器聊天桥。
- `httpx2` 用于业务接口请求。

**章节来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)
- [src/mcp_server/server.py:18-31](file://src\mcp_server/server.py#L18-L31)
- [src/mcp_server/chat_session.py:16-31](file://src\mcp_server/chat_session.py#L16-L31)
- [src/mcp_server/web_chat.py:33-51](file://src\mcp_server/web_chat.py#L33-L51)

## 性能与扩展建议

- 新增工具时保持描述清晰，模型更容易做出正确调用决策。
- 对副作用较大的工具增加前置校验与幂等提示。
- 对高频工具考虑结果缓存，但需结合业务语义决定是否可缓存。
- 对长耗时工具设置合理超时，避免阻塞事件循环。
- 对浏览器桥的会话数量与历史长度做容量规划，避免内存增长。

[本节为通用指导，不直接分析具体文件]

## 故障排查指南

| 现象 | 可能原因 | 排查步骤 |
|---|---|---|
| 工具调用失败且提示缺少登录凭证 | 使用 stdio 或未透传 `Authorization` | 改用 SSE 传输，并确保浏览器发送 `Authorization: Bearer <token>` |
| HTTP 401 | 令牌无效或过期 | 重新登录后再试 |
| HTTP 403 | 账号无权执行操作 | 检查账号权限 |
| 非 JSON 响应 | 业务接口返回异常内容 | 查看响应体前 500 字符 |
| 连接不上 SSE | 服务端未启动或端口不通 | 先启动 `mcp-server-sse`，再用 TCP 预探测确认 |
| 对话历史异常 | 半截工具调用消息残留 | 使用 `/reset` 清空历史 |
| 模型反复调用工具 | 超过最大轮数 | 检查工具描述与系统提示词 |

**章节来源**
- [src/mcp_server/server.py:89-126](file://src\mcp_server/server.py#L89-L126)
- [src/mcp_server/client_sse.py:45-57](file://src\mcp_server/client_sse.py#L45-L57)
- [src/mcp_server/chat_session.py:74-127](file://src\mcp_server/chat_session.py#L74-L127)
- [src/mcp_server/web_chat.py:115-177](file://src\mcp_server/web_chat.py#L115-L177)

## 结论

该项目以 `MCPServer` 为核心，将“能力定义”与“传输方式”清晰分离。工具与资源集中在 `server.py`，stdio 与 SSE 各自只负责启动；对话层与 LLM 配置复用，浏览器桥负责令牌透传与会话管理。通过装饰器注册工具、模板路径定义资源、上下文透传鉴权、结构化输出开关与错误分类处理，项目提供了可扩展、易调试、可运维的 MCP 服务端实现。