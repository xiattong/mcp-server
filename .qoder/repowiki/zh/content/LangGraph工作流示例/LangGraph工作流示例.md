# LangGraph工作流示例

<cite>
**本文档引用的文件**
- [joke_demo.py](file://src/lang_graph/joke_demo.py)
- [order_docxtpl.py](file://src/docxtpl/order_docxtpl.py)
- [order_docxtpl_api.py](file://src/docxtpl/order_docxtpl_api.py)
- [order_sample.json](file://src/docxtpl/order_sample.json)
- [order_carbone.py](file://src/work_order_carbone/order_carbone.py)
- [order_report_api.py](file://src/work_order_carbone/order_report_api.py)
- [joke_demo.md](file://docs/joke_demo.md)
- [order_carbone.md](file://docs/order_carbone.md)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与调优](#性能与调优)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：自定义工作流开发指南](#附录自定义工作流开发指南)

## 简介
本仓库包含多个基于 LangGraph 的工作流示例，用于演示“状态流转 + 节点编排”的通用模式：
- 笑话生成工作流：输入作家名，按文风写笑话，审稿不通过则带意见重写，直到通过或达到最大尝试次数。
- 工单报表导出工作流（Carbone 方案）：校验并派生统计字段后，调用 carbone-mcp 渲染 Word 模板，最后校验输出文件是否成功落盘。
- 工单报表导出工作流（docxtpl 方案）：纯 Python 实现，使用 python-docx-template 渲染 Jinja2 语法 Word 模板；可选 LibreOffice 无头转 PDF，无需 Node.js 与 Carbone 凭证。

这三个示例分别覆盖“带条件回环的 LLM 协作流程”“外部 MCP 服务编排流程”和“本地开源文档渲染流程”，适合作为学习 LangGraph 状态、节点、边、条件路由以及错误处理的入门材料。

## 项目结构
与 LangGraph 示例直接相关的代码位于 `src/lang_graph` 与 `src/docxtpl`，配套文档位于 `docs`：
- `src/lang_graph/joke_demo.py`：笑话生成工作流实现
- `src/docxtpl/order_docxtpl.py`：docxtpl 工单报表导出工作流实现
- `src/docxtpl/order_docxtpl_api.py`：docxtpl 方案的 Starlette REST 接口
- `src/docxtpl/order_sample.json`：低空巡检工单 JSON 示例数据
- `src/work_order_carbone/order_carbone.py`：carbone-mcp 工单报表导出工作流实现
- `src/work_order_carbone/order_report_api.py`：carbone-mcp 方案的 REST 接口
- `docs/joke_demo.md`：笑话工作流技术文档
- `docs/order_carbone.md`：工单导出工作流技术文档

```mermaid
graph TB
A["src/lang_graph/joke_demo.py"] --> B["LangGraph StateGraph<br/>节点: analyze_style / write_joke / judge_joke"]
C["src/docxtpl/order_docxtpl.py"] --> D["LangGraph StateGraph<br/>节点: prepare_order / render_report / verify_output"]
E["src/docxtpl/order_docxtpl_api.py"] --> C
F["src/docxtpl/order_sample.json"] --> C
G["src/work_order_carbone/order_carbone.py"] --> H["LangGraph StateGraph<br/>节点: prepare_order / render_report / verify_output"]
I["src/work_order_carbone/order_report_api.py"] --> G
J["docs/joke_demo.md"] --> A
K["docs/order_carbone.md"] --> G
```

图表来源
- [joke_demo.py:158-173](file://src/lang_graph/joke_demo.py#L158-L173)
- [order_docxtpl.py:227-238](file://src/docxtpl/order_docxtpl.py#L227-L238)
- [order_docxtpl_api.py:184-191](file://src/docxtpl/order_docxtpl_api.py#L184-L191)
- [order_carbone.py:200-211](file://src/work_order_carbone/order_carbone.py#L200-L211)
- [order_report_api.py](file://src/work_order_carbone/order_report_api.py)
- [order_sample.json](file://src/docxtpl/order_sample.json)
- [joke_demo.md:1-308](file://docs/joke_demo.md#L1-L308)
- [order_carbone.md:1-363](file://docs/order_carbone.md#L1-L363)

章节来源
- [joke_demo.py:1-219](file://src/lang_graph/joke_demo.py#L1-L219)
- [order_docxtpl.py:1-345](file://src/docxtpl/order_docxtpl.py#L1-L345)
- [order_docxtpl_api.py:1-204](file://src/docxtpl/order_docxtpl_api.py#L1-L204)
- [order_sample.json:1-133](file://src/docxtpl/order_sample.json#L1-L133)
- [order_carbone.py:1-321](file://src/work_order_carbone/order_carbone.py#L1-L321)
- [order_report_api.py](file://src/work_order_carbone/order_report_api.py)
- [joke_demo.md:1-308](file://docs/joke_demo.md#L1-L308)
- [order_carbone.md:1-363](file://docs/order_carbone.md#L1-L363)

## 核心组件
- 笑话工作流
  - 状态：作者、文风要点、笑话正文、审稿意见、是否通过、尝试次数
  - 节点：分析文风、按文风写作、审稿
  - 条件边：根据审稿结果决定是否回写到写作节点，直至通过或达到最大尝试次数
- docxtpl 工单导出工作流
  - 状态：工单数据、统计字段、模板路径、输出路径、输出格式、渲染消息、输出文件大小
  - 节点：校验并派生统计、docxtpl 渲染 Word 模板、可选 LibreOffice 转 PDF、校验输出文件存在且非空
  - 固定顺序：准备 → 渲染 → 校验
- Carbone 工单导出工作流
  - 状态：工单数据、统计字段、模板路径、输出路径、输出格式、渲染消息、输出文件大小
  - 节点：校验并派生统计、调用 carbone-mcp 渲染、校验输出文件存在且非空
  - 固定顺序：准备 → 渲染 → 校验

章节来源
- [joke_demo.py:39-173](file://src/lang_graph/joke_demo.py#L39-L173)
- [order_docxtpl.py:56-238](file://src/docxtpl/order_docxtpl.py#L56-L238)
- [order_carbone.py:65-211](file://src/work_order_carbone/order_carbone.py#L65-L211)

## 架构总览
三个示例都遵循同一套 LangGraph 模式：定义 TypedDict 状态、注册节点函数、连接边（含条件边）、编译成可执行图，并通过 stream_mode="updates" 观察每一步增量更新。docxtpl 方案额外提供 Starlette REST 接口，供 Java 等外部程序以 HTTP 方式调用。

```mermaid
graph TB
subgraph "笑话工作流"
J1["analyze_style"] --> J2["write_joke"]
J2 --> J3["judge_joke"]
J3 -- "should_revise" --> |rewrite| J2
J3 -- "end" --> JE["END"]
end
subgraph "docxtpl 工单导出工作流"
O1["prepare_order"] --> O2["render_report"]
O2 --> O3["verify_output"]
O3 --> OE["END"]
end
subgraph "Carbone 工单导出工作流"
P1["prepare_order"] --> P2["render_report"]
P2 --> P3["verify_output"]
P3 --> PE["END"]
end
```

图表来源
- [joke_demo.py:158-173](file://src/lang_graph/joke_demo.py#L158-L173)
- [order_docxtpl.py:227-238](file://src/docxtpl/order_docxtpl.py#L227-L238)
- [order_carbone.py:200-211](file://src/work_order_carbone/order_carbone.py#L200-L211)

## 详细组件分析

### 笑话生成工作流
该工作流演示了“LLM 协作 + 条件回环”的典型用法：先提炼文风，再按文风写笑话，然后由审稿模型判定是否达标；不达标且未达上限时，把审稿意见注入 prompt 重新写作。

```mermaid
sequenceDiagram
participant U as "用户"
participant M as "main()"
participant G as "LangGraph 图"
participant N1 as "analyze_style"
participant N2 as "write_joke"
participant N3 as "judge_joke"
participant L as "LLM"
U->>M : "传入作家名"
M->>G : "build_graph().stream(initial_state)"
G->>N1 : "读取 author"
N1->>L : "概括文风要点"
L-->>N1 : "style"
N1-->>G : "更新 style"
G->>N2 : "读取 author/style/critique/attempts"
N2->>L : "按文风写笑话必要时附带 critique"
L-->>N2 : "joke"
N2-->>G : "更新 joke, attempts+1, passed=False, critique=\"\""
G->>N3 : "读取 author/style/joke"
N3->>L : "要求输出 JSON {pass, reason}"
L-->>N3 : "JSON 审稿结论"
alt "passed=true 或 attempts>=MAX_ATTEMPTS"
G-->>M : "进入 END"
else "不通过且还有次数"
G->>N2 : "回到 write_joke，附带 critique"
end
```

图表来源
- [joke_demo.py:67-173](file://src/lang_graph/joke_demo.py#L67-L173)
- [joke_demo.md:51-81](file://docs/joke_demo.md#L51-L81)

#### 状态设计
- 使用 `TypedDict(total=False)` 表示可选字段，启动时只给 `author`，其余字段由节点逐步写入。
- 关键字段包括作者、文风要点、笑话正文、审稿意见、是否通过、尝试次数。

#### 节点职责
- 分析文风：从作者名抽取 3~5 条中文风格要点。
- 写作：按文风要点写笑话；若携带上一版审稿意见，则在 prompt 中追加“必须针对性改掉”。
- 审稿：要求模型以 JSON 形式返回是否通过及原因；解析失败时默认通过，避免死循环。

#### 条件边与有界回环
- 条件边函数根据 `passed` 与 `attempts` 决定路由到 `write_joke` 或 `END`。
- 最大尝试次数限制防止写作与审稿模型之间的分歧造成无限往返。

```mermaid
flowchart TD
Start(["开始"]) --> Analyze["分析文风"]
Analyze --> Write["按文风写笑话"]
Write --> Judge["审稿"]
Judge --> Check{"通过 或 已达最大尝试次数?"}
Check --> |是| End(["结束"])
Check --> |否| Rewrite["带着审稿意见重写"]
Rewrite --> Write
```

图表来源
- [joke_demo.py:151-173](file://src/lang_graph/joke_demo.py#L151-L173)

章节来源
- [joke_demo.py:39-173](file://src/lang_graph/joke_demo.py#L39-L173)
- [joke_demo.md:83-115](file://docs/joke_demo.md#L83-L115)
- [joke_demo.md:145-158](file://docs/joke_demo.md#L145-L158)

### docxtpl 工单报表导出工作流
该工作流演示了“LangGraph 编排 + 本地开源渲染库”的模式：三个节点顺序执行，负责数据校验、模板渲染与输出校验。真正的文档渲染交给 python-docx-template，PDF 转换可选走本机 LibreOffice。

```mermaid
sequenceDiagram
participant U as "用户命令行或 REST 客户端"
participant API as "order_docxtpl_api.py"
participant G as "LangGraph 图"
participant P as "order_docxtpl.py"
participant T as "Word 模板"
participant LO as "LibreOffice soffice"
U->>API : "POST /render-order {order, format}"
API->>P : "prepare_order 预校验"
P-->>API : "prepared order + stats"
API->>G : "export_order_report(state)"
G->>P : "prepare_order(state)"
P-->>G : "order + stats"
G->>P : "render_report(state)"
P->>T : "DocxTemplate.render(order)"
alt "format=pdf"
P->>LO : "headless 无头转换"
LO-->>P : "PDF 字节"
end
P-->>G : "render_message"
G->>P : "verify_output(state)"
P-->>G : "output_size"
G-->>API : "最终状态"
API-->>U : "下载二进制文件或 CLI 打印路径"
```

图表来源
- [order_docxtpl.py:184-238](file://src/docxtpl/order_docxtpl.py#L184-L238)
- [order_docxtpl_api.py:102-181](file://src/docxtpl/order_docxtpl_api.py#L102-L181)

#### 状态设计
- 状态包含工单数据、统计字段、模板路径、输出路径、输出格式、渲染消息、输出文件大小。
- 统计字段在 `prepare_order` 中派生，供模板中的 `{{ stats.xxx }}` 占位符读取。
- 日期字段会在 `build_context` 中预格式化，替代 Carbone 的 `:formatD` 能力。

#### 节点职责
- 准备工单：校验必填字段与数组类型，计算任务数、缺陷任务数、照片总数、缺陷记录数，并把日期格式化为模板需要的样式。
- 渲染报表：用 `DocxTemplate` 渲染 Jinja2 语法模板；`docx` 直接保存，`pdf` 先写临时 docx 再经 LibreOffice 无头转换。
- 校验输出：确认导出文件已生成、非空，并用文件头魔数判断是否为有效 docx 或 pdf。

#### 与 LibreOffice 的关系
- 仅导出 docx 不需要任何外部服务，也不需要 Node.js 或 Carbone 凭证。
- 导出 pdf 时需要本机安装 LibreOffice，可通过 `SOFFICE_PATH` 指定可执行文件，否则按常见安装路径探测。
- 健康检查接口会暴露模板是否存在、LibreOffice 是否可用，便于运维排查。

```mermaid
flowchart TD
S(["开始"]) --> V["校验工单并派生 stats"]
V --> R["docxtpl 渲染 Word 模板"]
R --> F{"需要导出 PDF?"}
F --> |是| L["LibreOffice 无头转 PDF"]
F --> |否| Y["跳过转换"]
L --> Y2["校验输出文件存在且非空"]
Y --> Y2
Y2 --> E(["结束"])
```

图表来源
- [order_docxtpl.py:184-238](file://src/docxtpl/order_docxtpl.py#L184-L238)

章节来源
- [order_docxtpl.py:56-238](file://src/docxtpl/order_docxtpl.py#L56-L238)
- [order_docxtpl_api.py:86-191](file://src/docxtpl/order_docxtpl_api.py#L86-L191)
- [order_sample.json:1-133](file://src/docxtpl/order_sample.json#L1-L133)

### Carbone 工单报表导出工作流
该工作流演示了“LangGraph 编排 + 外部 MCP 服务”的模式：三个节点顺序执行，负责数据校验、模板渲染与输出校验。真正的文档渲染交给 carbone-mcp。

```mermaid
sequenceDiagram
participant U as "用户命令行"
participant G as "LangGraph 图"
participant P as "order_carbone.py"
participant C as "carbone-mcp npx 子进程"
participant API as "Carbone API"
U->>G : "astream(初始 state)"
G->>P : "prepare_order(state)"
P-->>G : "order + stats"
G->>P : "render_report(state)"
P->>C : "stdio 连接 + call_tool(\"render_document\", ...)"
C->>API : "POST /render模板 + JSON 数据"
API-->>C : "渲染结果文件字节"
C-->>P : "保存到 outputPath，返回文本"
P-->>G : "render_message"
G->>P : "verify_output(state)"
P-->>G : "output_size"
G-->>U : "终端打印三步过程与最终路径"
```

图表来源
- [order_carbone.py:112-211](file://src/work_order_carbone/order_carbone.py#L112-L211)
- [order_carbone.md:72-94](file://docs/order_carbone.md#L72-L94)

#### 状态设计
- 状态包含工单数据、统计字段、模板路径、输出路径、输出格式、渲染消息、输出文件大小。
- 统计字段在 `prepare_order` 中派生，供模板中的 `{d.stats.xxx}` 占位符读取。

#### 节点职责
- 准备工单：校验必填字段与数组类型，计算任务数、缺陷任务数、照片总数、缺陷记录数。
- 渲染报表：通过 stdio 拉起 carbone-mcp，调用 `render_document` 将数据填入模板并落盘。
- 校验输出：确认导出文件已生成且非空。

#### 与 Carbone MCP 的交互
- 凭证校验：未设置 `CARBONE_API_KEY` 且未指定私有化 `CARBONE_BASE_URL` 时提示配置方法。
- 工具参数：模板绝对路径、数据 dict、输出绝对路径、可选 convertTo、报告名称、语言与时区。
- 错误处理：当 `is_error=True` 时在 Client 上下文之外抛出异常，避免 anyio 任务组再包装异常。

```mermaid
flowchart TD
S(["开始"]) --> V["校验工单并派生 stats"]
V --> R["调用 carbone-mcp 渲染"]
R --> Y["校验输出文件存在且非空"]
Y --> E(["结束"])
```

图表来源
- [order_carbone.py:112-211](file://src/work_order_carbone/order_carbone.py#L112-L211)

章节来源
- [order_carbone.py:65-211](file://src/work_order_carbone/order_carbone.py#L65-L211)
- [order_carbone.md:59-113](file://docs/order_carbone.md#L59-L113)

## 依赖关系分析
- 笑话工作流
  - 依赖 LangGraph 的 `StateGraph`、`START`、`END`
  - 使用 OpenAI 兼容协议调用 LLM，复用项目环境变量约定
- docxtpl 工单导出工作流
  - 依赖 LangGraph 的 `StateGraph`、`START`、`END`
  - 依赖 `docxtpl` 渲染 Word 模板，可选依赖 LibreOffice 完成 PDF 转换
  - REST 接口依赖 Starlette、uvicorn，并通过 asyncio 信号量限制并发
- Carbone 工单导出工作流
  - 依赖 LangGraph 的 `StateGraph`、`START`、`END`
  - 通过 mcp SDK 以 stdio 方式拉起 carbone-mcp，调用其 `render_document` 工具

```mermaid
graph LR
A["joke_demo.py"] --> B["langgraph.graph.StateGraph"]
A --> C["openai.OpenAI"]
D["order_docxtpl.py"] --> B
D --> E["docxtpl.DocxTemplate"]
D --> F["LibreOffice soffice"]
G["order_docxtpl_api.py"] --> D
G --> H["starlette / uvicorn"]
I["order_carbone.py"] --> B
I --> J["mcp.Client"]
I --> K["carbone-mcp (npx)"]
```

图表来源
- [joke_demo.py:24-27](file://src/lang_graph/joke_demo.py#L24-L27)
- [order_docxtpl.py:38-39](file://src/docxtpl/order_docxtpl.py#L38-L39)
- [order_docxtpl_api.py:37-54](file://src/docxtpl/order_docxtpl_api.py#L37-L54)
- [order_carbone.py:44-47](file://src/work_order_carbone/order_carbone.py#L44-L47)

章节来源
- [joke_demo.py:24-27](file://src/lang_graph/joke_demo.py#L24-L27)
- [order_docxtpl.py:38-39](file://src/docxtpl/order_docxtpl.py#L38-L39)
- [order_docxtpl_api.py:37-54](file://src/docxtpl/order_docxtpl_api.py#L37-L54)
- [order_carbone.py:44-47](file://src/work_order_carbone/order_carbone.py#L44-L47)

## 性能与调优
- 笑话工作流
  - 最大尝试次数限制避免无限重试；建议在生产环境增加超时与重试策略
  - 使用 `stream_mode="updates"` 便于观察每步增量，生产环境可改为批量收集结果
- docxtpl 工单导出工作流
  - docx 渲染是 CPU 密集操作，REST 接口使用 asyncio 信号量限制并发，默认最多同时渲染 2 个请求
  - 每次请求使用独立临时目录，响应前读出字节并清理，避免并发下输出文件撞名
  - 导出 PDF 时 LibreOffice 子进程超时默认为 120 秒，可根据机器性能调整
  - 建议在批量导出场景下结合 LangGraph 循环节点或队列消费者
- Carbone 工单导出工作流
  - 读超时设置为较大值，兼顾首次 npx 下载包的时间
  - 输出文件名自动加序号避免覆盖已有文件
  - 建议在批量导出场景下结合 carbone-mcp 的批处理能力或 LangGraph 循环节点

[本节提供通用指导，不直接分析具体文件]

## 故障排查指南
- 笑话工作流
  - 缺少 LLM API Key 时会给出明确提示，确保 `.env` 或环境变量正确配置
  - 审稿 JSON 解析失败时默认通过，避免因格式问题反复重写
- docxtpl 工单导出工作流
  - 仅导出 docx 不需要任何外部服务；导出 pdf 需安装 LibreOffice 或通过 `SOFFICE_PATH` 指定可执行文件
  - 健康检查接口会返回模板是否存在、LibreOffice 是否可用，便于快速定位环境问题
  - 渲染失败时返回 502，并在 hint 中说明模板或 LibreOffice 可能的问题
  - 输出文件不存在、为空或文件头不符合目标格式时会抛错终止，便于快速定位问题
- Carbone 工单导出工作流
  - 缺少 Carbone API Key 或未配置私有化地址时会提前退出并提示配置方法
  - 渲染失败时会在 Client 上下文外抛出异常，避免被 anyio 任务组再次包装
  - 输出文件不存在或为空会抛错终止，便于快速定位问题

章节来源
- [joke_demo.py:53-64](file://src/lang_graph/joke_demo.py#L53-L64)
- [joke_demo.py:116-132](file://src/lang_graph/joke_demo.py#L116-L132)
- [order_docxtpl.py:118-141](file://src/docxtpl/order_docxtpl.py#L118-L141)
- [order_docxtpl.py:184-224](file://src/docxtpl/order_docxtpl.py#L184-L224)
- [order_docxtpl_api.py:78-99](file://src/docxtpl/order_docxtpl_api.py#L78-L99)
- [order_docxtpl_api.py:131-169](file://src/docxtpl/order_docxtpl_api.py#L131-L169)
- [order_carbone.py:77-88](file://src/work_order_carbone/order_carbone.py#L77-L88)
- [order_carbone.py:166-175](file://src/work_order_carbone/order_carbone.py#L166-L175)
- [order_carbone.py:189-197](file://src/work_order_carbone/order_carbone.py#L189-L197)

## 结论
三个示例展示了 LangGraph 的核心能力：用 TypedDict 管理状态、用普通函数作为节点、用边与条件边组织流程。笑话工作流演示了 LLM 协作与有界回环；docxtpl 工单导出工作流演示了纯 Python 文档渲染方案，适合不想引入 Node.js 与 Carbone 凭证的场景；Carbone 工单导出工作流演示了外部 MCP 服务的编排与错误处理。它们可作为扩展更复杂业务流的起点。

[本节总结性内容，不直接分析具体文件]

## 附录：自定义工作流开发指南

### 工作流定义
- 使用 `StateGraph(StateType)` 创建图
- 用 `add_node(name, func)` 注册节点
- 用 `add_edge(START, name)` 与 `add_edge(from, to)` 连接固定顺序
- 用 `add_conditional_edges(from, router, mapping)` 添加条件分支

章节来源
- [joke_demo.py:158-173](file://src/lang_graph/joke_demo.py#L158-L173)
- [order_docxtpl.py:227-238](file://src/docxtpl/order_docxtpl.py#L227-L238)
- [order_carbone.py:200-211](file://src/work_order_carbone/order_carbone.py#L200-L211)

### 节点编写
- 节点是普通函数，接收 state，返回要更新的字段字典
- 笑话工作流中节点调用 LLM；docxtpl 工作流中节点调用 python-docx-template 和本机 LibreOffice；Carbone 工作流中节点调用外部 MCP 服务
- 建议集中封装 LLM/MCP/渲染调用，统一处理超时、重试与日志

章节来源
- [joke_demo.py:79-113](file://src/lang_graph/joke_demo.py#L79-L113)
- [order_docxtpl.py:94-224](file://src/docxtpl/order_docxtpl.py#L94-L224)
- [order_carbone.py:112-186](file://src/work_order_carbone/order_carbone.py#L112-L186)

### 状态管理
- 使用 `TypedDict(total=False)` 声明可选字段
- 启动时只初始化必要字段，后续由节点逐步补全
- 注意“意见消费”与“状态重置”，避免旧状态污染下一轮
- docxtpl 方案还会在 `build_context` 中预格式化日期并补齐空列表，使模板渲染更稳定

章节来源
- [joke_demo.py:39-48](file://src/lang_graph/joke_demo.py#L39-L48)
- [order_docxtpl.py:56-91](file://src/docxtpl/order_docxtpl.py#L56-L91)
- [order_carbone.py:65-75](file://src/work_order_carbone/order_carbone.py#L65-L75)

### 调试技巧
- 使用 `stream_mode="updates"` 观察每个节点的增量更新
- 对 LLM/MCP/渲染调用集中打印关键信息，便于定位问题
- 对条件边返回值进行单元测试，确保路由符合预期
- docxtpl REST 接口支持 `GET /health`，可优先检查模板与 LibreOffice 状态

章节来源
- [joke_demo.py:190-211](file://src/lang_graph/joke_demo.py#L190-L211)
- [order_docxtpl.py:275-319](file://src/docxtpl/order_docxtpl.py#L275-L319)
- [order_docxtpl_api.py:86-99](file://src/docxtpl/order_docxtpl_api.py#L86-L99)
- [order_carbone.py:261-286](file://src/work_order_carbone/order_carbone.py#L261-L286)

### 配置选项
- 笑话工作流
  - `LLM_MODEL`、`LLM_BASE_URL`、`LLM_API_KEY`（或 `OPENAI_API_KEY`）
- docxtpl 工单导出工作流
  - `SOFFICE_PATH`：可选，LibreOffice 的 soffice 可执行文件路径
  - `DOCXTPL_API_HOST`、`DOCXTPL_API_PORT`、`DOCXTPL_API_MAX_CONCURRENCY`：REST 接口监听与并发控制
  - 支持 docx/pdf 输出格式，可通过 `--format` 或请求体 `format` 指定
- Carbone 工单导出工作流
  - `CARBONE_API_KEY`、`CARBONE_BASE_URL`
  - 支持 docx/pdf 输出格式，可通过 `--format` 指定

章节来源
- [joke_demo.py:28-36](file://src/lang_graph/joke_demo.py#L28-L36)
- [order_docxtpl.py:41-53](file://src/docxtpl/order_docxtpl.py#L41-L53)
- [order_docxtpl_api.py:18-24](file://src/docxtpl/order_docxtpl_api.py#L18-L24)
- [order_carbone.py:51-62](file://src/work_order_carbone/order_carbone.py#L51-L62)
- [order_carbone.md:292-298](file://docs/order_carbone.md#L292-L298)

### 生产环境部署注意事项
- 环境变量与密钥管理：确保 `.env` 不被提交，优先使用系统环境变量
- 超时与重试：为 LLM/MCP/渲染调用设置合理超时与重试策略
- 输出安全：对输出路径做权限控制，避免覆盖敏感文件；REST 接口使用临时目录并在响应后清理
- 监控与日志：记录关键步骤与错误堆栈，便于线上排查；docxtpl 接口健康检查可接入探针
- 并发控制：docxtpl 渲染与 LibreOffice 转 PDF 都是 CPU 密集操作，应通过信号量或队列限制并发
- 模板管理：docxtpl 方案固定使用 `src/docxtpl/order_template_docxtpl.docx`，不应允许调用方传入任意模板路径

[本节提供通用指导，不直接分析具体文件]