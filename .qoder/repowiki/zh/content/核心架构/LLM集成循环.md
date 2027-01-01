# LLM集成循环

<cite>
**本文引用的文件**
- [llm_loop.py](file://src/mcp_server/llm_loop.py)
- [chat_session.py](file://src/mcp_server/chat_session.py)
- [server.py](file://src/mcp_server/server.py)
- [web_chat.py](file://src/mcp_server/web_chat.py)
- [joke_demo.py](file://src/lang_graph/joke_demo.py)
- [order_carbone.py](file://src/lang_graph/order_carbone.py)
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
8. [故障排除指南](#故障排除指南)
9. [结论](#结论)

## 简介
本仓库实现了一个“LLM 集成循环”：把 OpenAI 兼容的大模型调用、MCP 工具发现与执行、以及多轮对话历史管理串联起来，支持命令行和浏览器两种接入方式。系统不绑定具体厂商，只要提供 OpenAI 兼容端点即可切换服务商；同时通过 MCP 协议暴露业务工具，让大模型在需要时自动决策并调用后端能力。

该循环的核心职责包括：
- 读取统一的环境变量配置 API Key、模型名和基础地址。
- 首次提问时拉取 MCP 工具的 JSON Schema，并转换为 OpenAI function-calling 所需的 schema。
- 维护消息历史，驱动“模型回答 → 工具调用 → 结果回填 → 再次回答”的有界循环。
- 对失败进行回滚、截断和提示，避免污染历史或陷入死循环。
- 为 Web 聊天桥提供会话状态、令牌透传、超时与错误处理。

## 项目结构
围绕 LLM 集成循环的关键代码分布在以下模块：
- `src/mcp_server/llm_loop.py`：统一的 LLM 配置、工具 schema 转换、工具执行封装、直连演示。
- `src/mcp_server/chat_session.py`：对话层会话，持有 LLM 客户端与消息历史，实现工具调用循环。
- `src/mcp_server/server.py`：MCP 服务端工具定义，包含算术、问候、无人机演示控制等工具，以及鉴权透传逻辑。
- `src/mcp_server/web_chat.py`：浏览器聊天 HTTP 桥，负责请求解析、令牌透传、会话状态管理与错误响应。
- `src/lang_graph/joke_demo.py`：LangGraph 示例，展示如何复用相同的 LLM 环境变量与 OpenAI 兼容调用。
- `src/lang_graph/order_carbone.py`：LangGraph + Carbone MCP 示例，展示非 LLM 节点编排、子进程 MCP 客户端、超时与输出校验。
- `pyproject.toml`：项目依赖与可执行脚本入口。

```mermaid
graph TB
subgraph "接入层"
CLI["命令行客户端"]
WEB["Web 聊天桥<br/>Starlette + Uvicorn"]
end
subgraph "会话与循环层"
CS["ChatSession<br/>消息历史 + 工具调用循环"]
LL["llm_loop<br/>配置 / 工具Schema / 工具执行"]
end
subgraph "MCP 服务层"
MCP_S["MCP Server<br/>工具与资源"]
end
subgraph "外部服务"
LLM["OpenAI 兼容 LLM"]
CUAS["quan-cuas-server<br/>业务接口"]
end
CLI --> CS
WEB --> CS
CS --> LL
LL --> MCP_S
MCP_S --> CUAS
CS --> LLM
```

**图表来源**
- [chat_session.py:36-127](file://src/mcp_server/chat_session.py#L36-L127)
- [llm_loop.py:27-88](file://src/mcp_server/llm_loop.py#L27-L88)
- [server.py:128-189](file://src/mcp_server/server.py#L128-L189)
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)

**章节来源**
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)
- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)
- [joke_demo.py:1-219](file://src/lang_graph/joke_demo.py#L1-L219)
- [order_carbone.py:1-321](file://src/lang_graph/order_carbone.py#L1-L321)
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

## 核心组件
- LLM 配置与工具转换
  - 从环境变量读取 `LLM_API_KEY`（也兼容 `OPENAI_API_KEY`）、`LLM_MODEL`、`LLM_BASE_URL`。
  - 将 MCP 工具的 JSON Schema 包装成 OpenAI function-calling 所需结构。
  - 封装一次 MCP 工具调用，并把结构化内容或文本块压成字符串返回给模型。
- 对话会话与工具调用循环
  - 维护 system 提示词与 user/assistant/tool 消息历史。
  - 首次提问时缓存工具 schema，避免重复网络开销。
  - 有界循环：最多 `MAX_STEPS` 轮，防止模型反复调用工具导致死循环。
  - 失败回滚：单轮异常时恢复快照，不污染历史。
- MCP 服务端工具与鉴权透传
  - 注册算术、问候、无人机演示控制等工具。
  - 从 `ctx.headers` 中按大小写无关的方式提取 Authorization，统一为 Bearer 形式后转发到业务接口。
  - 对 401/403/其他 HTTP 错误进行友好提示，要求用户重新登录或检查权限。
- Web 聊天桥与会话状态
  - 每个请求新建 MCP SSE 连接，并在请求任务内关闭，避免异步取消范围问题。
  - 内存保存会话历史，限制最大会话数与保留轮次，避免无限增长。
  - 健康检查暴露当前模型、端点和 MCP URL，便于排查。

**章节来源**
- [llm_loop.py:27-88](file://src/mcp_server/llm_loop.py#L27-L88)
- [chat_session.py:36-127](file://src/mcp_server/chat_session.py#L36-L127)
- [server.py:44-125](file://src/mcp_server/server.py#L44-L125)
- [web_chat.py:56-112](file://src/mcp_server/web_chat.py#L56-L112)

## 架构总览
下图展示了从浏览器或命令行发起请求，到 LLM 决策、MCP 工具执行、业务接口调用的完整链路。

```mermaid
sequenceDiagram
participant User as "用户"
participant Web as "Web 聊天桥<br/>web_chat.py"
participant Session as "ChatSession<br/>chat_session.py"
participant LLM as "OpenAI 兼容 LLM"
participant MCP as "MCP 客户端"
participant Server as "MCP 服务端<br/>server.py"
participant CUAS as "quan-cuas-server"
User->>Web : POST /chat {session_id, question}
Web->>Web : 校验请求体与 Authorization
Web->>Session : 构造 ChatSession(携带历史)
Session->>MCP : list_tools()
MCP-->>Session : 工具列表(JSON Schema)
Session->>LLM : chat.completions(messages, tools)
alt 模型返回工具调用
LLM-->>Session : tool_calls
Session->>MCP : call_tool(name, arguments)
MCP->>Server : 工具函数
Server->>CUAS : HTTP 请求(带 Authorization)
CUAS-->>Server : RObject 结果
Server-->>MCP : 文本结果
MCP-->>Session : CallToolResult
Session->>LLM : 回填 tool 结果继续推理
else 模型直接给出答案
LLM-->>Session : content
end
Session-->>Web : 最终回答
Web-->>User : JSONResponse(answer, model)
```

**图表来源**
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)
- [chat_session.py:64-127](file://src/mcp_server/chat_session.py#L64-L127)
- [llm_loop.py:56-88](file://src/mcp_server/llm_loop.py#L56-L88)
- [server.py:89-125](file://src/mcp_server/server.py#L89-L125)

## 详细组件分析

### LLM 配置与工具转换
- 环境变量优先级：真实环境变量优先于 `.env`，`LLM_BASE_URL` 留空时使用 SDK 默认端点，适用于 Azure、百炼、Ollama 等 OpenAI 兼容服务。
- 工具转换：MCP 的 `input_schema` 是标准 JSON Schema，只需套一层 `{"type":"function","function":{...}}` 即可被 OpenAI function-calling 使用。
- 工具执行：`call_tool` 调用 MCP 客户端，把结构化内容或文本块转为字符串；若 `is_error` 则加上失败前缀，便于模型理解。

```mermaid
flowchart TD
Start(["进入 LLM 配置"]) --> ReadEnv["读取 LLM_API_KEY / LLM_MODEL / LLM_BASE_URL"]
ReadEnv --> InitClient["初始化 AsyncOpenAI(api_key, base_url)"]
InitClient --> EnsureTools{"是否已缓存工具?"}
EnsureTools --> |否| ListTools["list_tools() 获取 MCP 工具"]
ListTools --> Convert["mcp_tools_to_openai 转换 Schema"]
Convert --> Cache["缓存 _openai_tools"]
EnsureTools --> |是| UseCache["使用缓存的工具 Schema"]
UseCache --> RunLoop["进入工具调用循环"]
Cache --> RunLoop
```

**图表来源**
- [llm_loop.py:27-88](file://src/mcp_server/llm_loop.py#L27-L88)
- [chat_session.py:64-72](file://src/mcp_server/chat_session.py#L64-L72)

**章节来源**
- [llm_loop.py:27-88](file://src/mcp_server/llm_loop.py#L27-L88)

### 对话会话与工具调用循环
- 消息历史：system 提示词固定在第 0 位，后续追加 user、assistant、tool 消息。
- 工具调用循环：
  - 调用 `chat.completions`，传入 messages 与 tools。
  - 若无 tool_calls，说明模型已给出最终答案，直接返回。
  - 若有 tool_calls，逐个解析参数、执行 MCP 工具，并按 `tool_call_id` 回填 tool 结果。
  - 达到 `MAX_STEPS` 上限时放弃并返回空串，避免死循环。
- 失败回滚：`ask` 方法在异常时恢复快照，保证历史不被半截消息污染。

```mermaid
flowchart TD
Ask(["ask(question)"]) --> Snapshot["保存历史快照"]
Snapshot --> AppendUser["追加 user 消息"]
AppendUser --> LoopStart["进入 _run_loop"]
LoopStart --> Create["llm.chat.completions(messages, tools)"]
Create --> HasTools{"是否有 tool_calls?"}
HasTools --> |否| ReturnAnswer["追加 assistant 并返回内容"]
HasTools --> |是| AppendAssistant["拼装 assistant(tool_calls)"]
AppendAssistant --> ForEachTool["遍历 tool_calls"]
ForEachTool --> ParseArgs["解析 arguments(JSON)"]
ParseArgs --> ExecTool["call_tool(name, arguments)"]
ExecTool --> AppendTool["追加 tool 结果"]
AppendTool --> NextStep{"step < MAX_STEPS?"}
NextStep --> |是| LoopStart
NextStep --> |否| GiveUp["达到上限，返回空串"]
ReturnAnswer --> End(["结束"])
GiveUp --> End
```

**图表来源**
- [chat_session.py:74-127](file://src/mcp_server/chat_session.py#L74-L127)

**章节来源**
- [chat_session.py:36-127](file://src/mcp_server/chat_session.py#L36-L127)

### MCP 服务端工具与鉴权透传
- 工具定义：算术、问候、无人机演示启动/停止/状态查询。
- 鉴权透传：
  - 从 `ctx.headers` 中按大小写无关方式读取 `authorization`、`x-cuas-authorization`、`x-cuas-token`。
  - 统一为 `Bearer <token>` 形式，不落盘、不写日志。
  - stdio 传输无 HTTP 头，工具会提示缺少凭证；浏览器场景请使用 SSE 传输。
- 业务接口调用：
  - 使用 `httpx2.AsyncClient`，设置超时。
  - 对 401/403/其他 HTTP 错误进行分类提示，引导用户重新登录或检查权限。
  - 将 RObject 结果格式化为模型可读文本，区分成功与失败分支。

```mermaid
classDiagram
class MCPServer {
+add(a,b) float
+sub(a,b) float
+multiply(a,b) float
+say_hello(name) str
+start_drone_simulation(ctx, zone_code, speed) str
+stop_drone_simulation(ctx) str
+get_drone_simulation_status(ctx) str
}
class AuthExtractor {
+_extract_authorization(ctx) str|None
+_get_header(headers, name) str|None
}
class BusinessAPI {
+_request_cuas(ctx, method, path, params, body) tuple[bool,str]
+_format_cuas_payload(payload) tuple[bool,str]
}
MCPServer --> AuthExtractor : "读取请求头"
MCPServer --> BusinessAPI : "调用业务接口"
```

**图表来源**
- [server.py:44-125](file://src/mcp_server/server.py#L44-L125)
- [server.py:128-189](file://src/mcp_server/server.py#L128-L189)

**章节来源**
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)

### Web 聊天桥与会话状态
- 请求处理：
  - 校验请求体必须为 JSON，且包含 `question`。
  - 校验 `Authorization` 请求头，缺失返回 401。
  - 生成或复用 `session_id`，按最近使用时间淘汰旧会话。
- 会话状态：
  - 内存字典 `_sessions` 保存 `SessionState`，含锁、消息历史、最后使用时间。
  - 限制最大会话数 `MAX_SESSIONS` 与保留轮次 `MAX_TURNS`，裁剪历史时按完整 user 轮次切分。
- 连接与超时：
  - 每个请求新建 MCP SSE 连接，并在请求任务内关闭。
  - SSE 客户端设置连接超时与读超时；MCP Client 设置读超时。
- 错误处理：
  - 展平 `ExceptionGroup`，返回可读的错误文本与提示。
  - 健康检查暴露当前模型、端点和 MCP URL。

```mermaid
sequenceDiagram
participant Browser as "浏览器"
participant Web as "web_chat.py"
participant State as "会话状态"
participant MCP as "MCP SSE 客户端"
participant Session as "ChatSession"
Browser->>Web : POST /chat {session_id, question}
Web->>Web : 校验 JSON 与 Authorization
Web->>State : _get_state(session_id)
State-->>Web : SessionState
Web->>MCP : sse_client(url, headers={Authorization}, timeout)
MCP-->>Web : Client
Web->>Session : ChatSession(client, history=state.messages)
Session->>Session : ask(question)
Session-->>Web : answer
Web->>State : _trim_history(session.messages)
Web-->>Browser : JSONResponse(answer, model)
```

**图表来源**
- [web_chat.py:115-177](file://src/mcp_server/web_chat.py#L115-L177)
- [web_chat.py:75-94](file://src/mcp_server/web_chat.py#L75-L94)

**章节来源**
- [web_chat.py:1-222](file://src/mcp_server/web_chat.py#L1-L222)

### LangGraph 示例中的 LLM 复用
- `joke_demo.py` 直接使用 `LLM_API_KEY`、`LLM_MODEL`、`LLM_BASE_URL`，不引入 langchain-openai，换模型或服务商只改 `.env`。
- 节点间通过 `JokeState` 流转状态，条件边根据审稿结果决定是否重写，最多 `MAX_ATTEMPTS` 版。
- 审稿 JSON 解析具备兜底逻辑，避免因格式问题反复重写。

```mermaid
flowchart TD
Start(["输入作家名"]) --> Analyze["analyze_style<br/>提炼文风要点"]
Analyze --> Write["write_joke<br/>按文风写笑话"]
Write --> Judge["judge_joke<br/>审稿 JSON"]
Judge --> Decide{"passed 或 attempts >= MAX_ATTEMPTS?"}
Decide --> |是| End(["结束"])
Decide --> |否| Rewrite["回到 write_joke 重写"]
Rewrite --> Judge
```

**图表来源**
- [joke_demo.py:79-155](file://src/lang_graph/joke_demo.py#L79-L155)

**章节来源**
- [joke_demo.py:1-219](file://src/lang_graph/joke_demo.py#L1-L219)

### 非 LLM 节点编排与 MCP 子进程
- `order_carbone.py` 展示如何用 LangGraph 编排纯 Python 节点与 MCP 子进程：
  - 准备工单数据并补充统计字段。
  - 通过 carbone-mcp 渲染 Word 模板，支持 docx 与 pdf。
  - 校验输出文件存在且非空。
- 子进程 MCP 客户端：
  - 使用 `StdioServerParameters(command="npx", args=["-y", "carbone-mcp"])` 拉起本地包。
  - 透传 `CARBONE_API_KEY` 与 `CARBONE_BASE_URL` 环境变量。
  - 设置读超时 `READ_TIMEOUT_SECONDS`，避免长时间阻塞。

```mermaid
flowchart TD
Prepare["prepare_order<br/>校验并补统计"] --> Render["render_report<br/>carbone-mcp 渲染"]
Render --> Verify["verify_output<br/>校验输出文件"]
Verify --> Done(["完成"])
```

**图表来源**
- [order_carbone.py:112-197](file://src/lang_graph/order_carbone.py#L112-L197)

**章节来源**
- [order_carbone.py:1-321](file://src/lang_graph/order_carbone.py#L1-L321)

## 依赖关系分析
- 运行时依赖：
  - `langgraph>=1.3.6`：图编排与状态流转。
  - `mcp[cli]>=2.3.0`：MCP 客户端与服务端协议。
  - `openai>=3.66.0`：OpenAI 兼容 SDK。
  - `python-dotenv`：加载 `.env`。
  - `starlette`、`uvicorn`：Web 聊天桥。
- 脚本入口：
  - `mcp-server`、`mcp-server-sse`、`mcp-client`、`mcp-client-sse`、`web-chat`。

```mermaid
graph LR
PyProject["pyproject.toml"] --> Deps["依赖声明"]
Deps --> LangGraph["langgraph"]
Deps --> MCP["mcp[cli]"]
Deps --> OpenAI["openai"]
Deps --> DotEnv["python-dotenv"]
Deps --> Starlette["starlette"]
Deps --> Uvicorn["uvicorn"]
```

**图表来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

**章节来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

## 性能与并发
- 并发控制
  - Web 聊天桥为每个 `session_id` 使用 `asyncio.Lock`，串行化同一会话的请求，避免历史竞争。
  - 每个 HTTP 请求新建 MCP SSE 连接并在请求任务内关闭，避免跨任务取消范围问题。
- 超时处理
  - SSE 客户端设置连接超时与读超时；MCP Client 设置读超时。
  - 业务接口调用使用 `httpx2.AsyncClient(timeout=15.0)`，避免长时间阻塞。
  - Carbone MCP 子进程设置 `read_timeout_seconds=120`，兼顾首次下载包耗时。
- 错误重试
  - 当前实现未内置指数退避重试；建议在业务接口调用处增加重试策略，例如对 5xx 与网络异常进行有限次数重试。
  - 审稿 JSON 解析具备兜底逻辑，避免因格式问题反复重写，降低无效往返。
- 历史裁剪
  - 按完整 user 轮次裁剪历史，避免把 assistant(tool_calls) 和 tool 消息拆散，减少上下文长度与成本。
- 工具调用上限
  - `MAX_STEPS = 8` 防止模型反复调用工具导致死循环；可根据业务复杂度调整。

[本节为通用指导，不直接分析具体文件]

## 故障排除指南
- 未检测到 LLM API Key
  - 现象：构造 `ChatSession` 或 `_get_llm()` 时报错。
  - 处理：设置 `LLM_API_KEY` 或 `OPENAI_API_KEY`，或在 `.env` 中写入。
- 业务接口鉴权失败
  - 现象：HTTP 401/403 或非 JSON 响应。
  - 处理：确认浏览器已登录并通过 SSE 传输携带 `Authorization: Bearer <token>`；stdio 传输无法透传请求头。
- 工具参数不是合法 JSON
  - 现象：`json.loads` 抛出 `JSONDecodeError`。
  - 处理：检查模型返回的 arguments 是否符合 JSON 格式；必要时在 prompt 中强调输出格式。
- 达到最大工具调用轮数
  - 现象：打印“已达到最大工具调用轮数”。
  - 处理：优化 system prompt 与工具描述，减少不必要的工具调用；适当提高 `MAX_STEPS`。
- 导出文件为空或未生成
  - 现象：`verify_output` 抛错。
  - 处理：检查模板路径、输出路径权限、carbone-mcp 子进程是否正常拉起；查看 `render_message` 中的错误信息。
- 健康检查不可用
  - 现象：`GET /health` 返回错误或超时。
  - 处理：确认 MCP SSE 服务端已启动，`build_url()` 正确；检查 `.env` 中的 `LLM_*` 与 `MCP_*` 配置。

**章节来源**
- [chat_session.py:46-51](file://src/mcp_server/chat_session.py#L46-L51)
- [server.py:98-125](file://src/mcp_server/server.py#L98-L125)
- [chat_session.py:108-123](file://src/mcp_server/chat_session.py#L108-L123)
- [chat_session.py:125-127](file://src/mcp_server/chat_session.py#L125-L127)
- [order_carbone.py:189-197](file://src/lang_graph/order_carbone.py#L189-L197)
- [web_chat.py:103-112](file://src/mcp_server/web_chat.py#L103-L112)

## 结论
本项目的 LLM 集成循环以 OpenAI 兼容协议为核心，结合 MCP 协议实现工具发现与执行，形成“模型决策 → 工具调用 → 结果回填”的有界循环。通过统一环境变量与工具 schema 转换，系统可以灵活切换服务商；通过会话状态、超时与错误处理，保障稳定性与可观测性。LangGraph 示例进一步展示了如何在复杂流程中编排节点与条件边，既可用于 LLM 节点，也可用于纯 Python 与 MCP 子进程协作。建议在生产环境中补充业务接口的重试策略，并根据实际负载调整 `MAX_STEPS`、历史裁剪阈值与超时参数。

[本节为总结，不直接分析具体文件]