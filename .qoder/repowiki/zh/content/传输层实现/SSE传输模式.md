# SSE传输模式

<cite>
**本文引用的文件**   
- [server_sse.py](file://src/mcp_server/server_sse.py)
- [client_sse.py](file://src/mcp_server/client_sse.py)
- [server.py](file://src/mcp_server/server.py)
- [web_chat.py](file://src/mcp_server/web_chat.py)
- [pyproject.toml](file://pyproject.toml)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与并发](#性能与并发)
8. [网络调试与故障排除](#网络调试与故障排除)
9. [结论](#结论)

## 简介

SSE传输模式基于Server-Sent Events，把MCP服务暴露为HTTP长连接。浏览器或后端服务向服务端发起一次HTTP请求后，服务端可以持续推送事件；客户端通过该连接接收工具调用结果、状态更新和实时消息。相比stdio管道，SSE支持携带HTTP请求头，适合需要鉴权、跨进程、多客户端接入的场景。

在本项目中：

- `server_sse.py`负责以SSE方式启动MCP服务端，监听地址、端口和SSE路径由环境变量控制。
- `client_sse.py`是命令行SSE客户端，先探测TCP连通性，再使用`sse_client`建立SSE连接，并复用对话逻辑。
- `web_chat.py`是浏览器聊天桥，接收前端请求，透传Authorization令牌到MCP SSE服务端，并在每个请求内新建SSE连接完成一轮对话。
- `server.py`集中定义工具和资源，不关心传输层，因此SSE和stdio暴露的能力保持一致。

SSE的核心特点包括：

- 单向实时推送：服务端可以向已连接的客户端持续发送事件流。
- HTTP长连接：一次握手后保持连接，适合状态更新、告警推送、演示回放等场景。
- 支持HTTP请求头：可在建连时携带Authorization等头部，便于鉴权透传。
- 浏览器原生支持：现代浏览器可直接使用`EventSource`或SDK封装的SSE客户端。

## 项目结构

SSE相关代码集中在`src/mcp_server`目录下，主要涉及四个文件：

| 文件 | 职责 |
|---|---|
| `server_sse.py` | 以SSE传输启动MCP服务端，读取`MCP_HOST`、`MCP_PORT`、`MCP_SSE_PATH`并调用`mcp.run` |
| `client_sse.py` | 构建SSE端点URL，探测TCP可达性，创建SSE客户端并进入对话流程 |
| `web_chat.py` | Starlette聊天桥，处理`/health`、`/chat`、`/reset`，透传Authorization并复用SSE客户端 |
| `server.py` | 注册MCP工具和资源，解析业务接口返回，提取Authorization请求头 |

```mermaid
graph TB
Browser["浏览器"] --> WebChat["web_chat.py<br/>Starlette聊天桥"]
WebChat --> ClientSSE["client_sse.py<br/>SSE客户端封装"]
ClientSSE --> ServerSSE["server_sse.py<br/>SSE服务端入口"]
ServerSSE --> ServerCore["server.py<br/>MCP工具与资源"]
ServerCore --> BusinessAPI["外部业务接口"]
```

**图表来源**   
- [server_sse.py:25-32](file://src/mcp_server/server_sse.py#L25-L32)
- [client_sse.py:32-68](file://src/mcp_server/client_sse.py#L32-L68)
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)
- [server.py:128-195](file://src/mcp_server/server.py#L128-L195)

**章节来源**   
- [server_sse.py:1-36](file://src/mcp_server/server_sse.py#L1-L36)
- [client_sse.py:1-79](file://src/mcp_server/client_sse.py#L1-L79)
- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)

## 核心组件

### SSE服务端启动

SSE服务端入口从环境变量读取监听地址、端口和SSE路径，然后调用MCP实例的`run`方法，指定传输方式为`sse`。默认监听地址为`127.0.0.1`，默认端口为`8000`，默认SSE路径为`/sse`。

关键行为：

- 使用`os.getenv`读取配置，避免硬编码。
- 打印启动信息，方便确认实际监听地址。
- 通过`transport="sse"`选择SSE传输，而不是stdio或streamable-http。

**章节来源**   
- [server_sse.py:25-32](file://src/mcp_server/server_sse.py#L25-L32)

### SSE客户端连接

SSE客户端负责拼出完整URL、探测TCP可达性，并使用`sse_client`创建Transport对象。注意不能直接把URL字符串传给`Client`，否则会走streamable-http而不是SSE。

关键行为：

- `build_url`优先使用`MCP_URL`，否则组合`MCP_HOST`、`MCP_PORT`、`MCP_SSE_PATH`。
- `ensure_reachable`使用socket提前探测TCP端口，给出更清晰的错误提示。
- 使用`Client(sse_client(url), read_timeout_seconds=15)`建立SSE连接。
- 连接成功后复用对话模块执行问答或工具调用。

**章节来源**   
- [client_sse.py:32-68](file://src/mcp_server/client_sse.py#L32-L68)

### 浏览器聊天桥

`web_chat.py`提供三个HTTP接口：健康检查、聊天和重置会话。它从请求头取出Authorization令牌，并通过`sse_client(headers=...)`透传到MCP SSE服务端。

关键行为：

- `/health`返回当前MCP URL、模型名称和LLM基础地址，便于排查。
- `/chat`校验请求体、校验Authorization、获取会话状态、新建SSE连接并完成一轮对话。
- `/reset`按session_id清理内存中的对话历史。
- 每个请求内新建SSE连接并在协程任务内关闭，避免跨任务取消作用域问题。

**章节来源**   
- [web_chat.py:103-177](file://src/mcp_server/web_chat.py#L103-L177)
- [web_chat.py:180-217](file://src/mcp_server/web_chat.py#L180-L217)

### MCP工具与资源

`server.py`集中定义MCP工具和资源，不关心传输层。SSE和stdio共享同一份能力定义，保证两种传输暴露的功能一致。

关键行为：

- 使用装饰器注册数学计算、问候语等工具。
- 使用装饰器注册资源模板。
- 从`ctx.headers`提取Authorization，支持大小写无关的请求头匹配。
- 调用外部业务接口，统一格式化返回结果，区分成功、失败、鉴权失败、权限不足等情况。

**章节来源**   
- [server.py:39-125](file://src/mcp_server/server.py#L39-L125)
- [server.py:128-195](file://src/mcp_server/server.py#L128-L195)

## 架构总览

SSE传输的整体流程如下：

```mermaid
sequenceDiagram
participant Browser as "浏览器"
participant WebChat as "web_chat.py"
participant ClientSSE as "client_sse.py"
participant ServerSSE as "server_sse.py"
participant ServerCore as "server.py"
participant Business as "外部业务接口"
Browser->>WebChat : "POST /chat"
WebChat->>WebChat : "校验请求体和Authorization"
WebChat->>ClientSSE : "构建MCP SSE URL"
ClientSSE->>ServerSSE : "GET /sseSSE握手"
ServerSSE->>ServerCore : "注册工具与资源"
WebChat->>ServerCore : "携带Authorization调用工具"
ServerCore->>Business : "调用业务接口"
Business-->>ServerCore : "返回结果"
ServerCore-->>WebChat : "格式化后的回答"
WebChat-->>Browser : "返回答案和会话ID"
```

**图表来源**   
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)
- [client_sse.py:60-68](file://src/mcp_server/client_sse.py#L60-L68)
- [server_sse.py:25-32](file://src/mcp_server/server_sse.py#L25-L32)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)

## 详细组件分析

### SSE服务端启动配置

SSE服务端启动依赖以下环境变量：

| 变量 | 用途 | 默认值 | 说明 |
|---|---|---|---|
| `MCP_HOST` | 监听地址 | `127.0.0.1` | 本地开发建议使用回环地址 |
| `MCP_PORT` | 监听端口 | `8000` | 避免与其他服务冲突 |
| `MCP_SSE_PATH` | SSE路径 | `/sse` | 客户端必须使用相同路径 |

启动命令可通过控制台脚本`mcp-server-sse`运行，也可通过模块方式运行。启动后会打印完整访问地址，方便客户端直接复制。

**章节来源**   
- [server_sse.py:25-32](file://src/mcp_server/server_sse.py#L25-L32)
- [pyproject.toml:19-24](file://pyproject.toml#L19-L24)

### SSE客户端连接流程

SSE客户端连接分为三步：

1. 构建URL：优先使用`MCP_URL`，否则组合主机、端口和路径。
2. TCP探测：使用socket提前检查端口是否可连接，失败时给出明确提示。
3. 建立SSE连接：使用`sse_client(url)`创建Transport，并设置读超时。

```mermaid
flowchart TD
Start["开始"] --> BuildURL["构建SSE端点URL"]
BuildURL --> Reachable{"TCP可达？"}
Reachable --> |否| ExitError["退出并提示启动服务端"]
Reachable --> |是| CreateClient["创建SSE客户端"]
CreateClient --> RunSession["执行对话或工具调用"]
RunSession --> End["结束"]
```

**图表来源**   
- [client_sse.py:32-68](file://src/mcp_server/client_sse.py#L32-L68)

**章节来源**   
- [client_sse.py:32-68](file://src/mcp_server/client_sse.py#L32-L68)

### 浏览器聊天桥与会话管理

聊天桥维护一个内存会话表，每个会话包含消息历史、串行锁和最后使用时间。当会话数超过上限时，淘汰最久未使用的会话。每轮对话完成后，按完整user轮次裁剪历史，避免拆散assistant和tool消息。

关键参数：

| 参数 | 默认值 | 说明 |
|---|---|---|
| `MAX_SESSIONS` | `100` | 内存中最多保留的会话数 |
| `MAX_TURNS` | `10` | 每个会话最多保留的user轮次数 |
| `WEB_CHAT_HOST` | `127.0.0.1` | 聊天桥监听地址 |
| `WEB_CHAT_PORT` | `8001` | 聊天桥监听端口 |

**章节来源**   
- [web_chat.py:56-94](file://src/mcp_server/web_chat.py#L56-L94)
- [web_chat.py:193-217](file://src/mcp_server/web_chat.py#L193-L217)

### Authorization透传机制

SSE传输支持在SSE建连时携带HTTP请求头。浏览器将`Authorization: Bearer <token>`发送给聊天桥，聊天桥再通过`sse_client(headers=...)`透传到MCP SSE服务端。服务端工具从`ctx.headers`中提取Authorization，并统一成Bearer格式后转发给业务接口。

如果缺少Authorization，工具会返回明确的错误提示，说明stdio传输无法透传请求头，建议改用SSE传输。

**章节来源**   
- [server.py:44-70](file://src/mcp_server/server.py#L44-L70)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)
- [web_chat.py:131-155](file://src/mcp_server/web_chat.py#L131-L155)

## 依赖关系分析

SSE传输涉及的依赖包括：

- `mcp[cli]`：提供MCPServer、Client和SSE客户端封装。
- `starlette`和`uvicorn`：用于聊天桥的HTTP服务和路由。
- `python-dotenv`：加载`.env`配置文件。
- `httpx2`：用于调用外部业务接口。

控制台脚本在`pyproject.toml`中注册，包括`mcp-server-sse`、`mcp-client-sse`和`web-chat`。

```mermaid
graph LR
PyProject["pyproject.toml"] --> Scripts["控制台脚本"]
Scripts --> ServerSSE["server_sse.py"]
Scripts --> ClientSSE["client_sse.py"]
Scripts --> WebChat["web_chat.py"]
ServerSSE --> ServerCore["server.py"]
WebChat --> ClientSSE
ServerCore --> BusinessAPI["外部业务接口"]
```

**图表来源**   
- [pyproject.toml:19-24](file://pyproject.toml#L19-L24)
- [server_sse.py:21-32](file://src/mcp_server/server_sse.py#L21-L32)
- [client_sse.py:25-29](file://src/mcp_server/client_sse.py#L25-L29)
- [web_chat.py:39-51](file://src/mcp_server/web_chat.py#L39-L51)

**章节来源**   
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

## 性能与并发

SSE传输的性能特征如下：

- **长连接开销**：每次SSE握手有少量延迟，但后续事件推送成本低。
- **会话限制**：聊天桥默认最多保留100个会话，超出时淘汰最久未使用的会话。
- **历史裁剪**：每个会话最多保留10轮user消息，避免历史无限增长。
- **连接生命周期**：聊天桥在每个请求内新建SSE连接并立即关闭，避免跨任务取消作用域问题。
- **超时设置**：SSE客户端读超时为15秒，聊天桥中SSE连接超时为10秒，SSE读超时为300秒。

优化建议：

- 生产环境应结合反向代理调整连接超时和最大连接数。
- 高并发场景可考虑连接池，但需注意anyio取消作用域的限制。
- 监控SSE连接数和内存占用，及时调整`MAX_SESSIONS`和`MAX_TURNS`。

**章节来源**   
- [web_chat.py:56-94](file://src/mcp_server/web_chat.py#L56-L94)
- [web_chat.py:147-156](file://src/mcp_server/web_chat.py#L147-L156)
- [client_sse.py:67-68](file://src/mcp_server/client_sse.py#L67-L68)

## 网络调试与故障排除

常见问题及处理方法：

| 问题 | 可能原因 | 解决方法 |
|---|---|---|
| 客户端连不上服务端 | 服务端未启动或端口被占用 | 先运行`mcp-server-sse`，检查`MCP_PORT`是否冲突 |
| SSE握手失败 | 直接传URL字符串给Client | 使用`sse_client(url)`创建Transport |
| 缺少登录凭证 | 未传递Authorization请求头 | 确保浏览器或上游服务携带`Authorization: Bearer <token>` |
| 业务接口返回401 | 令牌无效或过期 | 重新登录后再试 |
| 业务接口返回403 | 账号无权限 | 检查账号权限 |
| 非JSON响应 | 业务接口返回格式异常 | 检查业务接口返回内容 |

调试步骤：

1. 使用`/health`接口检查聊天桥状态和MCP URL。
2. 使用`ensure_reachable`提前探测TCP端口。
3. 查看服务端打印的启动地址，确认客户端URL正确。
4. 检查`.env`中的LLM配置和外部业务接口地址。
5. 对比stdio和SSE传输，确认是否需要HTTP请求头透传。

**章节来源**   
- [client_sse.py:45-57](file://src/mcp_server/client_sse.py#L45-L57)
- [web_chat.py:103-112](file://src/mcp_server/web_chat.py#L103-L112)
- [server.py:98-125](file://src/mcp_server/server.py#L98-L125)

## 结论

SSE传输模式为本项目提供了HTTP长连接、事件推送和实时通信能力。服务端通过`server_sse.py`启动，客户端通过`client_sse.py`连接，聊天桥通过`web_chat.py`桥接浏览器请求。SSE支持HTTP请求头透传，适合需要鉴权的浏览器场景。

使用时应注意：

- 显式使用`sse_client(url)`而非URL字符串。
- 合理配置`MCP_HOST`、`MCP_PORT`、`MCP_SSE_PATH`。
- 在生产环境中监控连接数、内存和超时。
- 通过`/health`接口快速排查配置问题。

SSE传输与stdio传输共享同一份工具定义，保证了功能一致性。未来可平滑迁移到streamable-HTTP，同时保留现有SSE实现。