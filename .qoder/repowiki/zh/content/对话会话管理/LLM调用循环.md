# LLM调用循环

<cite>
**本文引用的文件**
- [llm_loop.py](file://src/mcp_server/llm_loop.py)
- [chat_session.py](file://src/mcp_server/chat_session.py)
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
7. [性能与监控](#性能与监控)
8. [故障排查](#故障排查)
9. [结论](#结论)

## 简介
本文件围绕“LLM调用循环”展开，重点解释以下能力：
- 工具调用循环的执行流程、最大步骤限制与错误回滚机制
- LLM API调用的参数配置、工具转换逻辑与响应处理
- 工具执行过程、参数解析与结果回填
- 调用循环的配置项、异常处理策略与性能监控方法
- 多工具并行调用、JSON参数校验与调试技巧

该功能位于 MCP 客户端侧的对话层，通过 OpenAI 兼容协议驱动模型进行函数调用，并在必要时调用 MCP 工具完成实际任务。

## 项目结构
与 LLM 调用循环直接相关的代码主要分布在两个模块：
- mcp_server/llm_loop.py：提供 LLM 配置、系统提示词、工具 schema 转换、工具调用封装和直连演示
- mcp_server/chat_session.py：维护对话历史、实现“提问→工具调用循环→回答”的主流程
- lang_graph 下的示例脚本展示了 LangGraph 编排与外部工具（如 carbone-mcp）的协作方式，可作为理解“状态流转+工具调用”的参考

```mermaid
graph TB
subgraph "MCP 客户端"
CS["ChatSession<br/>对话会话"]
LL["llm_loop<br/>LLM配置/工具转换/工具调用"]
end
subgraph "大模型服务"
OAI["OpenAI 兼容接口"]
end
subgraph "MCP 服务端"
TOOLS["可用工具集合"]
end
CS --> |构造消息并携带 tools| OAI
OAI --> |返回 tool_calls| CS
CS --> |调用 call_tool| LL
LL --> |list_tools / call_tool| TOOLS
TOOLS --> |工具结果| LL
LL --> |文本结果| CS
```

**图表来源**
- [chat_session.py:36-127](file://src/mcp_server/chat_session.py#L36-L127)
- [llm_loop.py:56-88](file://src/mcp_server/llm_loop.py#L56-L88)

**章节来源**
- [llm_loop.py:1-125](file://src/mcp_server/llm_loop.py#L1-L125)
- [chat_session.py:1-179](file://src/mcp_server/chat_session.py#L1-L179)

## 核心组件
- ChatSession：负责一次连接上的多轮对话，维护 messages 历史，实现“提问→工具调用循环→最终回答”，并在失败时回滚本轮历史
- llm_loop：集中管理 LLM 配置（模型、端点、API Key）、系统提示词、MCP 工具到 OpenAI function-calling schema 的转换、工具调用封装与直连演示
- 工具转换：将 MCP Tool 定义转换为 OpenAI function-calling 所需的嵌套结构
- 工具执行：统一包装 call_tool，将结构化内容或文本块压成字符串，并在出错时标记失败信息
- 调用循环：按最大步数迭代，逐条解析 tool_calls，逐个执行工具并按 tool_call_id 回填结果

**章节来源**
- [chat_session.py:36-127](file://src/mcp_server/chat_session.py#L36-L127)
- [llm_loop.py:27-88](file://src/mcp_server/llm_loop.py#L27-L88)

## 架构总览
下图展示一次用户提问从进入对话会话到返回最终答案的完整时序，包括工具调用与结果回填。

```mermaid
sequenceDiagram
participant U as "用户"
participant S as "ChatSession"
participant L as "llm_loop"
participant M as "OpenAI 兼容接口"
participant C as "MCP 客户端"
participant T as "MCP 工具"
U->>S : "ask(问题)"
S->>C : "list_tools()"
C-->>S : "tools.schema"
S->>M : "chat.completions(messages, tools)"
M-->>S : "assistant消息 + tool_calls"
loop 最多 MAX_STEPS 轮
S->>L : "call_tool(name, arguments)"
L->>C : "client.call_tool(name, arguments)"
C->>T : "执行工具"
T-->>C : "CallToolResult"
C-->>L : "结果"
L-->>S : "文本结果"
S->>S : "按tool_call_id回填tool消息"
S->>M : "继续下一轮携带已回填的工具结果"
M-->>S : "最终答案或更多tool_calls"
end
S-->>U : "最终回答"
```

**图表来源**
- [chat_session.py:74-127](file://src/mcp_server/chat_session.py#L74-L127)
- [llm_loop.py:82-88](file://src/mcp_server/llm_loop.py#L82-L88)

## 详细组件分析

### LLM 配置与工具转换
- 环境变量读取：支持 LLM_API_KEY、OPENAI_API_KEY、LLM_MODEL、LLM_BASE_URL；BASE_URL 为空时使用 SDK 默认端点
- 系统提示词：限定助手行为、可用工具清单、调用约束与失败时的诚实说明要求
- 工具转换：把 MCP Tool 的 name、description、input_schema 包装为 OpenAI function-calling 所需结构
- 工具结果归一化：优先使用 structured_content，否则拼接 content 中的 text 块

```mermaid
flowchart TD
A["读取环境变量<br/>LLM_API_KEY / OPENAI_API_KEY / LLM_MODEL / LLM_BASE_URL"] --> B["构建 SYSTEM_PROMPT"]
B --> C["mcp_tools_to_openai()<br/>name/description/input_schema → function schema"]
C --> D["result_to_text()<br/>structured_content 或 text 块拼接"]
```

**图表来源**
- [llm_loop.py:27-35](file://src/mcp_server/llm_loop.py#L27-L35)
- [llm_loop.py:37-53](file://src/mcp_server/llm_loop.py#L37-L53)
- [llm_loop.py:56-80](file://src/mcp_server/llm_loop.py#L56-L80)

**章节来源**
- [llm_loop.py:27-80](file://src/mcp_server/llm_loop.py#L27-L80)

### 调用循环与最大步骤限制
- 最大步数：MAX_STEPS=8，防止模型陷入无限工具调用
- 每轮流程：
  - 发送 messages 与 tools 给模型
  - 若没有 tool_calls，视为最终答案并结束
  - 若有 tool_calls，逐个解析 JSON 参数并执行工具
  - 按 tool_call_id 回填 tool 消息，继续下一轮
- 达到上限仍未收敛时，打印提示并返回空结果

```mermaid
flowchart TD
Start(["开始一轮"]) --> CallLLM["调用 chat.completions(messages, tools)"]
CallLLM --> HasTools{"是否包含 tool_calls?"}
HasTools --> |否| AppendAssistant["追加 assistant 消息并返回内容"]
HasTools --> |是| LoopCalls["遍历每个 tool_call"]
LoopCalls --> ParseArgs["解析 arguments(JSON)"]
ParseArgs --> ExecTool["执行 call_tool()"]
ExecTool --> AppendTool["按 tool_call_id 追加 tool 消息"]
AppendTool --> NextStep{"step < MAX_STEPS ?"}
NextStep --> |是| CallLLM
NextStep --> |否| MaxReached["达到最大步数，放弃并返回空"]
```

**图表来源**
- [chat_session.py:86-127](file://src/mcp_server/chat_session.py#L86-L127)
- [llm_loop.py:35](file://src/mcp_server/llm_loop.py#L35)

**章节来源**
- [chat_session.py:86-127](file://src/mcp_server/chat_session.py#L86-L127)
- [llm_loop.py:35](file://src/mcp_server/llm_loop.py#L35)

### 错误回滚机制
- ask() 在发起一轮问答前保存 messages 快照
- 若 _run_loop 抛出任何异常，整体回滚到快照，避免半截工具调用消息污染历史
- 交互模式下单轮失败不会中断会话，仅打印错误并继续等待下一次输入

```mermaid
flowchart TD
Q["收到用户问题"] --> Snapshot["保存 messages 快照"]
Snapshot --> RunLoop["_run_loop(tools)"]
RunLoop --> OK{"是否成功？"}
OK --> |是| Return["返回最终回答"]
OK --> |否| Rollback["回滚 messages 到快照"]
Rollback --> Raise["向上抛出异常"]
```

**图表来源**
- [chat_session.py:74-84](file://src/mcp_server/chat_session.py#L74-L84)

**章节来源**
- [chat_session.py:74-84](file://src/mcp_server/chat_session.py#L74-L84)

### 工具执行、参数解析与结果回填
- 参数解析：对 model 返回的 arguments 做 JSON 解析；非法 JSON 时记录错误信息并将 arguments 置空，跳过执行
- 工具执行：统一通过 call_tool() 调用 MCP 工具，内部封装结构化内容与文本块的归一化
- 结果回填：无论成功或失败，都以 tool 角色消息形式回填，附带 tool_call_id，供下一轮模型决策

```mermaid
flowchart TD
TC["tool_call.function.arguments"] --> TryParse["尝试 json.loads()"]
TryParse --> Valid{"是否合法 JSON？"}
Valid --> |否| MarkErr["记录参数错误信息，arguments=None"]
Valid --> |是| Exec["await call_tool(client, name, arguments)"]
Exec --> Result["result_to_text(result)"]
MarkErr --> Result
Result --> Append["追加 tool 消息(tool_call_id, content)"]
```

**图表来源**
- [chat_session.py:108-123](file://src/mcp_server/chat_session.py#L108-L123)
- [llm_loop.py:82-88](file://src/mcp_server/llm_loop.py#L82-L88)

**章节来源**
- [chat_session.py:108-123](file://src/mcp_server/chat_session.py#L108-L123)
- [llm_loop.py:82-88](file://src/mcp_server/llm_loop.py#L82-L88)

### 多工具并行与顺序执行
- 当前实现按模型返回的 tool_calls 列表顺序逐个执行，并非并发并行
- 每次只向模型发送一个批次，模型可能一次请求多个工具调用，但代码会串行执行后回填
- 如需真正的并行执行，可在 for 循环中改为异步任务组并发执行，再按 tool_call_id 聚合结果

```mermaid
flowchart TD
Start["收到 tool_calls 列表"] --> ForEach["遍历 tool_call"]
ForEach --> Parse["解析参数"]
Parse --> Exec["串行 await call_tool()"]
Exec --> Append["回填 tool 消息"]
Append --> Next{"还有下一个？"}
Next --> |是| ForEach
Next --> |否| Continue["继续下一轮 LLM 调用"]
```

**图表来源**
- [chat_session.py:107-123](file://src/mcp_server/chat_session.py#L107-L123)

**章节来源**
- [chat_session.py:107-123](file://src/mcp_server/chat_session.py#L107-L123)

### 与 LangGraph 示例的对照
- joke_demo.py：展示基于 LangGraph 的状态图、节点编排、条件边与重试上限（MAX_ATTEMPTS），以及审稿节点的 JSON 输出容错解析
- order_carbone.py：展示非 LLM 节点的纯工具编排，通过 carbone-mcp 渲染模板，包含超时、凭证校验、输出路径唯一性与异常根因提取

这些示例有助于理解“状态流转+工具调用+重试/上限控制”的通用模式，可迁移到 LLM 调用循环的扩展设计中。

**章节来源**
- [joke_demo.py:35-156](file://src/lang_graph/joke_demo.py#L35-L156)
- [order_carbone.py:77-102](file://src/lang_graph/order_carbone.py#L77-L102)
- [order_carbone.py:137-175](file://src/lang_graph/order_carbone.py#L137-L175)
- [order_carbone.py:214-223](file://src/lang_graph/order_carbone.py#L214-L223)
- [order_carbone.py:300-316](file://src/lang_graph/order_carbone.py#L300-L316)

## 依赖关系分析
- 运行时依赖：openai、mcp、python-dotenv、langgraph（示例脚本）
- 入口脚本由 pyproject.toml 注册，便于通过命令行启动不同客户端与服务端

```mermaid
graph LR
P["pyproject.toml"] --> D1["openai>=3.66.0"]
P --> D2["mcp[cli]>=2.3.0"]
P --> D3["python-dotenv"]
P --> D4["langgraph>=1.3.6"]
P --> D5["starlette / uvicorn"]
```

**图表来源**
- [pyproject.toml:10-17](file://pyproject.toml#L10-L17)

**章节来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

## 性能与监控
- 最大步数限制：MAX_STEPS=8，避免无界工具调用导致资源耗尽
- 工具 schema 缓存：首次提问时拉取并缓存 tools，减少重复 list_tools 开销
- 流式更新：LangGraph 示例使用 stream_mode="updates"，可按节点增量观察执行过程；可用于在 LLM 循环中加入日志埋点
- 超时控制：carbone-mcp 示例设置 READ_TIMEOUT_SECONDS=120，外部工具调用建议显式设置超时
- 监控建议：
  - 记录每轮的 step、tool_name、arguments、is_error、output_length
  - 统计达到 MAX_STEPS 的比例，评估是否需要调整上限或优化提示词
  - 对工具失败率高的场景，增加重试或降级策略

[本节为通用指导，不直接分析具体文件]

## 故障排查
- 未配置 API Key：ChatSession 初始化时会检查 LLM_API_KEY，缺失则抛出明确错误
- 参数不是合法 JSON：call_tool 前解析失败时记录错误信息并跳过执行，避免阻塞循环
- 工具执行失败：call_tool 会将 is_error 标记的结果转为带前缀的错误文本，便于模型识别并给出建议
- 达到最大步数：循环结束后打印提示并返回空结果，需检查提示词或工具可用性
- 外部工具超时或认证失败：参考 order_carbone.py 的超时与凭证校验逻辑，确保环境变量正确且网络可达

**章节来源**
- [chat_session.py:46-51](file://src/mcp_server/chat_session.py#L46-L51)
- [chat_session.py:110-123](file://src/mcp_server/chat_session.py#L110-L123)
- [llm_loop.py:82-88](file://src/mcp_server/llm_loop.py#L82-L88)
- [chat_session.py:125-127](file://src/mcp_server/chat_session.py#L125-L127)
- [order_carbone.py:77-102](file://src/lang_graph/order_carbone.py#L77-L102)
- [order_carbone.py:167-175](file://src/lang_graph/order_carbone.py#L167-L175)

## 结论
LLM 调用循环以 ChatSession 为核心，结合 llm_loop 提供的配置、工具转换与工具调用封装，实现了“提问→工具调用→结果回填→最终回答”的闭环。通过 MAX_STEPS 限制、JSON 参数校验、错误回滚与失败标记，系统在稳定性与可观测性上具备良好基础。结合 LangGraph 示例中的状态流转、条件边与重试上限，可以进一步扩展复杂业务流程，并通过日志与超时控制提升性能与可靠性。

[本节为总结，不直接分析具体文件]