# STDIO传输模式

<cite>
**本文引用的文件**   
- [server_stdio.py](file://src/mcp_server/server_stdio.py)
- [client_stdio.py](file://src/mcp_server/client_stdio.py)
- [server.py](file://src/mcp_server/server.py)
- [chat_session.py](file://src/mcp_server/chat_session.py)
- [llm_loop.py](file://src/mcp_server/llm_loop.py)
- [__main__.py](file://src/mcp_server/__main__.py)
- [教学文档.md](file://docs/教学文档.md)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与延迟特性](#性能与延迟特性)
8. [配置示例与使用场景](#配置示例与使用场景)
9. [调试与常见问题排查](#调试与常见问题排查)
10. [结论](#结论)

## 简介
STDIO传输模式通过标准输入输出管道在进程间传递JSON-RPC消息，适合本地、低延迟、简单可靠的场景。在本项目中：
- 客户端负责拉起服务端子进程，并通过`StdioServerParameters`绑定子进程的stdin/stdout。
- 服务端以`transport="stdio"`启动，不监听网络端口，仅读写标准流。
- 工具与资源定义集中在`server.py`，与传输方式解耦；`server_stdio.py`只负责以STDIO方式启动。

STDIO的优势在于无网络栈开销、握手简单、进程隔离；限制是单进程通信，无法跨主机，且HTTP请求头（如鉴权）无法透传。

## 项目结构
STDIO相关代码主要分布在以下模块：
- `server_stdio.py`：STDIO服务端的极简入口，调用`mcp.run(transport="stdio")`。
- `client_stdio.py`：STDIO客户端，构造`StdioServerParameters`并拉起子进程，进入会话流程。
- `server.py`：MCP能力注册（工具、资源），与传输无关。
- `chat_session.py`：对话层会话，封装多轮问答、工具调用循环。
- `llm_loop.py`：LLM配置、工具Schema转换、直连演示等通用逻辑。
- `__main__.py`：支持`python -m mcp_server`启动默认入口（STDIO）。

```mermaid
graph TB
A["命令行<br/>uv run mcp-client"] --> B["client_stdio.py<br/>构建 StdioServerParameters"]
B --> C["mcp.Client<br/>拉起子进程"]
C --> D["server_stdio.py<br/>mcp.run(transport='stdio')"]
D --> E["server.py<br/>注册工具/资源"]
E --> F["业务接口调用<br/>httpx2"]
B --> G["chat_session.py<br/>多轮对话/工具循环"]
G --> H["llm_loop.py<br/>LLM配置/工具Schema"]
```

**图表来源** 
- [client_stdio.py:27-42](file://src/mcp_server/client_stdio.py#L27-L42)
- [server_stdio.py:12-14](file://src/mcp_server/server_stdio.py#L12-L14)
- [server.py:128-195](file://src/mcp_server/server.py#L128-L195)
- [chat_session.py:36-127](file://src/mcp_server/chat_session.py#L36-L127)
- [llm_loop.py:56-88](file://src/mcp_server/llm_loop.py#L56-L88)

**章节来源**
- [server_stdio.py:1-18](file://src/mcp_server/server_stdio.py#L1-L18)
- [client_stdio.py:1-58](file://src/mcp_server/client_stdio.py#L1-L58)
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)
- [__main__.py:1-7](file://src/mcp_server/__main__.py#L1-L7)

## 核心组件
- STDIO服务端入口：`server_stdio.main()`调用`mcp.run(transport="stdio")`，不暴露端口，仅绑定标准流。
- STDIO客户端：`client_stdio.build_server_params()`构造`StdioServerParameters`，指定解释器、参数、环境变量；`_run()`创建`Client`并进入会话。
- 能力注册：`server.py`中的`@mcp.tool()`和`@mcp.resource()`定义可用能力，与传输无关。
- 会话与工具循环：`chat_session.ChatSession`维护对话历史、工具Schema缓存、最大步骤控制；`llm_loop`提供LLM配置、工具Schema转换、直连演示。

**章节来源**
- [server_stdio.py:12-14](file://src/mcp_server/server_stdio.py#L12-L14)
- [client_stdio.py:27-47](file://src/mcp_server/client_stdio.py#L27-L47)
- [server.py:128-195](file://src/mcp_server/server.py#L128-L195)
- [chat_session.py:36-127](file://src/mcp_server/chat_session.py#L36-L127)
- [llm_loop.py:27-35](file://src/mcp_server/llm_loop.py#L27-L35)

## 架构总览
STDIO模式下，客户端作为父进程拉起服务端子进程，两者通过标准输入输出管道进行JSON-RPC通信。服务端不监听网络，避免端口冲突和网络栈开销。

```mermaid
sequenceDiagram
participant CLI as "命令行"
participant Client as "client_stdio.py"
participant SDK as "mcp.Client"
participant Server as "server_stdio.py"
participant Cap as "server.py"
participant LLM as "llm_loop.py / chat_session.py"
CLI->>Client : "uv run mcp-client"
Client->>SDK : "build_server_params() + async with Client(...)"
SDK->>Server : "拉起子进程 stdin/stdout"
Server->>Cap : "mcp.run(transport='stdio')"
Cap-->>SDK : "注册工具/资源"
Client->>LLM : "run_client(direct, question)"
LLM->>SDK : "list_tools()/call_tool()"
SDK-->>LLM : "返回结果"
LLM-->>CLI : "最终回答/直连演示输出"
```

**图表来源** 
- [client_stdio.py:27-47](file://src/mcp_server/client_stdio.py#L27-L47)
- [server_stdio.py:12-14](file://src/mcp_server/server_stdio.py#L12-L14)
- [server.py:128-195](file://src/mcp_server/server.py#L128-L195)
- [chat_session.py:167-179](file://src/mcp_server/chat_session.py#L167-L179)
- [llm_loop.py:91-117](file://src/mcp_server/llm_loop.py#L91-L117)

## 详细组件分析

### STDIO服务端：server_stdio.py
- 职责：仅负责以STDIO传输启动MCP服务端，不重复定义能力。
- 关键点：`mcp.run(transport="stdio")`，无需地址端口；能力来自同包`server.py`。

```mermaid
flowchart TD
Start(["main()"]) --> Run["mcp.run(transport='stdio')"]
Run --> Ready["等待子进程连接"]
Ready --> End(["运行中"])
```

**图表来源** 
- [server_stdio.py:12-14](file://src/mcp_server/server_stdio.py#L12-L14)

**章节来源**
- [server_stdio.py:1-18](file://src/mcp_server/server_stdio.py#L1-L18)

### STDIO客户端：client_stdio.py
- 职责：构造子进程参数、拉起子进程、进入会话。
- 关键点：
  - `build_server_params()`使用当前解释器、`-u`关闭缓冲、设置`PYTHONIOENCODING=utf-8`。
  - `_run()`创建`Client`并传入`read_timeout_seconds=15`，随后调用`run_client()`。

```mermaid
flowchart TD
Build["build_server_params()"] --> Params["StdioServerParameters(command,args,env)"]
Params --> Connect["async with Client(params, read_timeout_seconds=15)"]
Connect --> Session["run_client(client, direct, question)"]
Session --> Mode{"direct?"}
Mode --> |是| Direct["run_direct()"]
Mode --> |否| Ask["ChatSession.ask(question)"]
Ask --> Loop["工具调用循环"]
Loop --> Result["返回文本/错误"]
```

**图表来源** 
- [client_stdio.py:27-47](file://src/mcp_server/client_stdio.py#L27-L47)
- [chat_session.py:167-179](file://src/mcp_server/chat_session.py#L167-L179)

**章节来源**
- [client_stdio.py:1-58](file://src/mcp_server/client_stdio.py#L1-L58)

### 能力注册：server.py
- 工具：算术、问候、无人机演示控制（启动/停止/状态查询）。
- 资源：`greeting://{name}`。
- 鉴权：从`ctx.headers`提取Authorization，stdio传输无HTTP头，会提示缺少凭证。

```mermaid
classDiagram
class MCPServer {
+tool()
+resource()
+run(transport)
}
class Tools {
+add(a,b) float
+sub(a,b) float
+multiply(a,b) float
+say_hello(name) str
+start_drone_simulation(ctx, zone_code?, speed?) str
+stop_drone_simulation(ctx) str
+get_drone_simulation_status(ctx) str
}
class Resources {
+get_greeting(name) str
}
MCPServer --> Tools : "注册"
MCPServer --> Resources : "注册"
```

**图表来源** 
- [server.py:128-195](file://src/mcp_server/server.py#L128-L195)

**章节来源**
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)

### 会话与工具循环：chat_session.py
- 职责：维护对话历史、缓存工具Schema、执行工具调用循环、失败回滚。
- 关键点：
  - `_ensure_tools()`首次拉取工具列表并缓存。
  - `_run_loop()`最多`MAX_STEPS`轮，处理模型的工具调用并回填结果。
  - `ask()`失败时回滚本轮历史，保证会话一致性。

```mermaid
flowchart TD
Init["初始化 ChatSession"] --> Ensure["确保工具Schema已缓存"]
Ensure --> AddUser["追加 user 消息"]
AddUser --> CallLLM["调用 LLM.chat.completions.create"]
CallLLM --> HasTools{"有工具调用?"}
HasTools --> |否| Return["返回 assistant 内容"]
HasTools --> |是| ExecTools["逐个执行 call_tool()"]
ExecTools --> AppendTool["追加 tool 消息"]
AppendTool --> NextStep{"达到 MAX_STEPS?"}
NextStep --> |否| CallLLM
NextStep --> |是| Abort["放弃并返回空"]
```

**图表来源** 
- [chat_session.py:64-127](file://src/mcp_server/chat_session.py#L64-L127)

**章节来源**
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)

### 通用逻辑：llm_loop.py
- 职责：LLM配置、工具Schema转换、直连演示、参数解析。
- 关键点：
  - `mcp_tools_to_openai()`将MCP工具转为OpenAI function-calling schema。
  - `result_to_text()`将CallToolResult压成字符串。
  - `run_direct()`用于验证连接与工具可用性。

**章节来源**
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)

## 依赖关系分析
- `client_stdio.py`依赖`mcp.Client`、`StdioServerParameters`、`chat_session.run_client`、`llm_loop.parse_args`。
- `server_stdio.py`依赖`server.mcp`实例。
- `server.py`依赖`httpx2`、`dotenv`、`mcp.server.mcpserver.Context/MCPServer`。
- `chat_session.py`依赖`mcp.Client`、`openai.AsyncOpenAI`、`llm_loop`中的配置与工具函数。

```mermaid
graph LR
CS["client_stdio.py"] --> MCP["mcp.Client"]
CS --> CHAT["chat_session.py"]
CS --> LOOP["llm_loop.py"]
SS["server_stdio.py"] --> SRV["server.py"]
SRV --> HTTP["httpx2"]
SRV --> ENV["dotenv"]
CHAT --> OPENAI["openai.AsyncOpenAI"]
CHAT --> LOOP
```

**图表来源** 
- [client_stdio.py:18-24](file://src/mcp_server/client_stdio.py#L18-L24)
- [server_stdio.py:9-14](file://src/mcp_server/server_stdio.py#L9-L14)
- [server.py:18-25](file://src/mcp_server/server.py#L18-L25)
- [chat_session.py:16-31](file://src/mcp_server/chat_session.py#L16-L31)

**章节来源**
- [client_stdio.py:1-58](file://src/mcp_server/client_stdio.py#L1-L58)
- [server_stdio.py:1-18](file://src/mcp_server/server_stdio.py#L1-L18)
- [server.py:1-196](file://src/mcp_server/server.py#L1-L196)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)

## 性能与延迟特性
- 低延迟：STDIO无网络栈，父子进程通过管道直接通信，握手与消息往返开销小。
- 简单可靠：无需端口管理、防火墙或网络拓扑配置。
- 限制：单进程通信，无法跨主机；HTTP请求头（如鉴权）不可用，需改用SSE。
- 优化建议：
  - 使用`-u`关闭Python stdout缓冲，避免JSON-RPC消息滞留。
  - 合理设置`read_timeout_seconds`，避免长时间阻塞。
  - 减少stdout日志输出，避免污染协议流。

[本节为通用指导，不直接分析具体文件]

## 配置示例与使用场景
- 环境变量：
  - `LLM_API_KEY`/`OPENAI_API_KEY`：LLM服务商密钥。
  - `LLM_MODEL`：模型名称，默认`gpt-6-sol`。
  - `LLM_BASE_URL`：可选，留空使用SDK默认端点。
  - `CUAS_API_BASE`：可选，业务服务根地址。
- 命令行用法：
  - 交互模式：`uv run mcp-client`
  - 单次问答：`uv run mcp-client "帮我算一下 (123*456)+789"`
  - 直连演示：`uv run mcp-client --direct`
- 启动方式：
  - 客户端通过`python -m mcp_server.client_stdio`或`uv run mcp-client`。
  - 服务端由客户端拉起子进程，`server_stdio.main()`调用`mcp.run(transport="stdio")`。

**章节来源**
- [llm_loop.py:27-35](file://src/mcp_server/llm_loop.py#L27-L35)
- [server.py:14-16](file://src/mcp_server/server.py#L14-L16)
- [client_stdio.py:6-15](file://src/mcp_server/client_stdio.py#L6-L15)
- [server_stdio.py:12-14](file://src/mcp_server/server_stdio.py#L12-L14)

## 调试与常见问题排查
- 中文乱码：Windows子进程默认GBK，需设置`PYTHONIOENCODING=utf-8`。
- 管道卡死：Python管道按块缓冲，必须使用`-u`关闭缓冲。
- 鉴权缺失：stdio传输无HTTP头，工具会提示缺少登录凭证；浏览器场景请使用SSE。
- 超时问题：调整`read_timeout_seconds`，检查业务接口响应时间。
- 工具调用失败：检查`call_tool()`返回值与`is_error`标志，确认参数JSON合法性。

**章节来源**
- [client_stdio.py:33-42](file://src/mcp_server/client_stdio.py#L33-L42)
- [server.py:97-125](file://src/mcp_server/server.py#L97-L125)
- [llm_loop.py:82-88](file://src/mcp_server/llm_loop.py#L82-L88)
- [教学文档.md:407-413](file://docs/教学文档.md#L407-L413)

## 结论
STDIO传输模式在本项目中提供了低延迟、简单可靠的本地通信方案。通过`client_stdio.py`拉起子进程、`server_stdio.py`以STDIO启动、`server.py`注册能力，实现了清晰的职责分离。使用时需注意缓冲、编码、鉴权限制，并结合调试技巧快速定位问题。对于需要跨主机或HTTP头的场景，应切换到SSE传输。

[本节为总结性内容，不直接分析具体文件]