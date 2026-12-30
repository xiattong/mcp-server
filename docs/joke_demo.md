# LangGraph Demo 技术文档：作家风格笑话生成器（joke_demo）

> 对应源码：[`src/lang_graph/joke_demo.py`](../src/lang_graph/joke_demo.py)
>
> 运行环境：Python 3.13 + uv；依赖 `langgraph>=1.3.6`（实测 1.3.6）、`openai`、`python-dotenv`
>
> 一句话概括：输入一个作家名字，LangGraph 驱动「拆文风 → 写笑话 → 审稿 → 不合格重写」的闭环，输出一则以该作家风格撰写的笑话。

---

## 目录

1. [目标与需求](#1-目标与需求)
2. [总体设计](#2-总体设计)
3. [关键设计要点](#3-关键设计要点)
4. [代码结构与函数清单](#4-代码结构与函数清单)
5. [运行方式与配置](#5-运行方式与配置)
6. [验证记录](#6-验证记录)
7. [已知限制与扩展建议](#7-已知限制与扩展建议)

---

## 1. 目标与需求

| 编号 | 需求 | 验收标准 |
|---|---|---|
| R1 | 用户输入一个作家名字 | 支持命令行参数 `uv run python src/lang_graph/joke_demo.py 鲁迅`，不传参时交互提示输入 |
| R2 | 按该作家的风格讲一个笑话 | 输出 100~200 字中文笑话，风格要明显贴近该作家（用词、句式、语气、题材） |
| R3 | 体现 LangGraph 的核心概念 | 使用 `StateGraph` + `TypedDict` State + 节点函数 + 条件边（含回环重写） |
| R4 | 复用项目现有的 LLM 配置 | 只读 `.env` 中的 `LLM_*` 环境变量，走 OpenAI 兼容协议，不新增厂商 SDK |

设计定位：这是一个**教学型 demo**，用于演示 LangGraph 的图编排思想（状态流转、条件分支、循环重试），不追求复杂业务能力；同时尽量与仓库既有代码（`llm_loop.py`、`chat_session.py`）保持同一套 LLM 配置约定。

---

## 2. 总体设计

### 2.1 流程图

```mermaid
graph TD
    START([START]) --> A["analyze_style<br/>① 分析文风"]
    A --> B["write_joke<br/>② 按文风写笑话"]
    B --> C["judge_joke<br/>③ 审稿"]
    C -->|"passed 为真，或 attempts ≥ MAX_ATTEMPTS"| E([END])
    C -->|"不通过且 attempts < MAX_ATTEMPTS"| B
```

三个节点 + 一条条件边构成一个带**有界回环**的图：审稿不通过时回到写作节点重写，直到通过或写满 `MAX_ATTEMPTS = 3` 版为止。

### 2.2 一次运行的时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant M as main()
    participant G as LangGraph 编译后的图
    participant N as 节点函数
    participant L as LLM

    U->>M: 输入作家名（argv 或 input）
    M->>G: build_graph().stream(initial_state, stream_mode="updates")
    G->>N: analyze_style(state)
    N->>L: “概括作家的语言风格特点”
    L-->>N: 3~5 条文风要点
    N-->>G: {"style": "..."}
    G->>N: write_joke(state)
    N->>L: “按文风要点写笑话”（无意见时首版）
    L-->>N: 第 1 版笑话
    N-->>G: {"joke": "...", "attempts": 1, "critique": "", "passed": False}
    G->>N: judge_joke(state)
    N->>L: 要求只输出 {"pass": bool, "reason": "..."}
    L-->>N: JSON 审稿结论
    N-->>G: {"passed": true/false, "critique": "..."}
    alt passed = true 或 attempts ≥ 3
        G-->>M: 进入 END
    else 不通过且还有次数
        G->>N: 回到 write_joke，prompt 中附带 critique
    end
    M-->>U: 终端打印每一步过程与最终笑话
```

### 2.3 状态定义（State）

`JokeState` 是 `TypedDict(total=False)`——启动时只需给 `author`，其余字段由节点逐步写入：

| 字段 | 类型 | 写入节点 | 含义 |
|---|---|---|---|
| `author` | `str` | 初始化 | 输入：作家名字 |
| `style` | `str` | `analyze_style` | 文风要点（3~5 条中文短句） |
| `joke` | `str` | `write_joke` | 当前这版笑话正文 |
| `critique` | `str` | `judge_joke` 写、`write_joke` 清空 | 上一版审稿意见；空串表示通过 |
| `passed` | `bool` | `judge_joke` | 审稿是否通过 |
| `attempts` | `int` | `write_joke` 递增 | 已经写过几版（用于上限控制） |

### 2.4 节点职责

| 节点 | 输入 state 字段 | 输出更新字段 | system / 任务要点 |
|---|---|---|---|
| `analyze_style` | `author` | `style` | 文学评论家角色；概括用词、句式、语气、修辞、常见题材，每条一行 |
| `write_joke` | `author`、`style`、`critique`、`attempts` | `joke`、`critique=""`、`passed=False`、`attempts+1` | 幽默作家角色；要求好笑有包袱、100~200 字、像该作家、内容健康、只输出正文；若带 `critique` 则追加“必须针对性改掉” |
| `judge_joke` | `author`、`style`、`joke` | `passed`、`critique` | 审稿编辑角色；三条标准（好笑 / 像作家 / 内容健康）；只输出 JSON |

### 2.5 条件边

```python
def should_revise(state: JokeState) -> Literal["rewrite", "end"]:
    """条件边：通过就结束；不通过且还没写满 MAX_ATTEMPTS 版就回炉重写。"""
    if state.get("passed") or state.get("attempts", 0) >= MAX_ATTEMPTS:
        return "end"
    return "rewrite"
```

在 `build_graph()` 中用 `add_conditional_edges("judge_joke", should_revise, {"rewrite": "write_joke", "end": END})` 注册。返回字符串作为路由键映射到目标节点，`END` 表示整张图结束。

---

## 3. 关键设计要点

### 3.1 只用 LangGraph 核心，不引入 langchain-openai

节点内部直接用 `openai.OpenAI` 发 `chat.completions.create`，原因：

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| `langchain-openai` 的 `ChatOpenAI` | 与 LangChain 生态无缝；消息/回调封装完善 | 多一层消息对象与额外依赖；本项目其余代码（`llm_loop.py` / `chat_session.py`）都直接使用 `openai` SDK | 不用 |
| **原生 `openai` SDK（采用）** | 依赖更少；与仓库既有 LLM 配置完全一致；节点就是普通函数，演示 LangGraph 本质更清晰 | 需要自己拼 messages | **采用** |

LangGraph 本身不绑定任何模型实现，节点只是一组“读 state → 写 state”的函数，这也是本 demo 想传达的概念：图编排与模型调用是解耦的。

### 3.2 统一的 LLM 配置（与仓库约定一致）

```python
load_dotenv()
MODEL = os.getenv("LLM_MODEL", "gpt-6-sol")
BASE_URL = os.getenv("LLM_BASE_URL") or None
API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
```

- `.env` 位于项目根目录（已被 `.gitignore` 忽略），`.env` 不存在时直接读真实环境变量（`load_dotenv()` 默认不覆盖已有环境变量）。
- 留空 `LLM_BASE_URL` 时走 SDK 默认端点 `https://api.openai.com/v1`，换服务商只改 `.env`。
- `_get_llm()` 懒加载客户端并缓存；缺 `LLM_API_KEY` 时 `raise SystemExit` 并给出与 `chat_session.py` 相同的 PowerShell 配置提示。
- 所有 LLM 调用集中在 `_chat(system, user)` 里，方便统一加超时、重试或日志。

### 3.3 审稿 JSON 解析兜底

模型不一定严格输出纯 JSON（可能带 ```json 围栏或前后废话）。`_parse_verdict()` 策略：

1. 去掉 Markdown 代码围栏（``` 前缀与 `json` 标记）；
2. 截取第一个 `{` 到最后一个 `}` 之间的内容做 `json.loads`；
3. 解析失败时按 `{"pass": True, "reason": ""}` 处理——**不因格式问题反复重写**，况且还有 `MAX_ATTEMPTS` 上限兜底，不会死循环。

### 3.4 有界循环与“意见消费”

- `MAX_ATTEMPTS = 3`：首版 + 最多 2 次重写，防止写作与审稿模型之间的分歧造成无限往返。
- `write_joke` 返回时把 `critique` 置为空串：本轮意见已用进 prompt，“消费掉”避免下一轮误用或重复叠加。
- `write_joke` 同时把 `passed` 重置为 `False`，确保新一轮结果必须重新经过 `judge_joke` 判断（而不是沿用上一轮的 `passed`）。

### 3.5 过程可视化：`stream_mode="updates"`

`main()` 用 `app.stream(state, stream_mode="updates")` 代替 `invoke()`，因为：

- 每次完成一个节点就会产出一条 `{节点名: 增量更新}`，终端能实时看到「分析文风 → 第 N 版写作 → 审稿结论/意见」的完整过程；
- 同时把增量 `state.update(delta)` 累积回本地 `state`，结束后输出最终笑话与总版数；
- 异常统一捕获打印 `[运行失败] 类型: 说明` 并以退出码 1 结束，避免 IDE 终端刷堆栈。

### 3.6 初始化参数与输入校验

- 作家名取自 `sys.argv[1:]`（支持带空格的名字，如“张 爱玲”会被拼回）；未传参时 `input()` 提示输入。
- 空输入（直接回车）或 EOF/Ctrl+C 时直接退出，不启动 LLM 调用。
- 初始 `attempts=0`，第一版写入后变为 1。

---

## 4. 代码结构与函数清单

| 名称 | 类型 | 职责 |
|---|---|---|
| `JokeState` | `TypedDict` | 图状态定义（`author / style / joke / critique / passed / attempts`） |
| `_get_llm()` | 函数 | 懒加载并缓存 `OpenAI` 客户端；缺 Key 时友好退出 |
| `_chat(system, user)` | 函数 | 统一的一次 LLM 对话调用，返回纯文本 |
| `analyze_style(state)` | 节点 | 提炼作家文风要点 → `style` |
| `write_joke(state)` | 节点 | 按文风写/重写笑话 → `joke`、`attempts+1`、清空 `critique`、`passed=False` |
| `_parse_verdict(raw)` | 函数 | 解析审稿 JSON，兼容代码围栏与脏输出，失败默认通过 |
| `judge_joke(state)` | 节点 | 审稿 → `passed`、`critique` |
| `should_revise(state)` | 条件边函数 | 返回 `"rewrite"`（回 `write_joke`）或 `"end"`（到 `END`） |
| `build_graph()` | 函数 | 创建 `StateGraph(JokeState)`、注册节点与边、`compile()` 返回可执行图 |
| `main()` | 入口 | 解析作家名、启动图、流式打印过程、输出最终笑话 |

常量：`MODEL`、`BASE_URL`、`API_KEY`、`MAX_ATTEMPTS = 3`。

---

## 5. 运行方式与配置

### 5.1 环境准备

```powershell
# 依赖已通过 uv add 写入 pyproject.toml（langgraph>=1.3.6）并生成 uv.lock
cd d:\caffeine\iwhere\quanzhou\quan-mcp-server
Copy-Item .env.example .env   # 首次：填 LLM_API_KEY / LLM_MODEL / LLM_BASE_URL
uv sync
```

`.env` 中与本 demo 相关的变量（与 MCP 助手共用同一份配置）：

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `LLM_API_KEY` | 是 | 无 | 服务商 API Key，也兼容 `OPENAI_API_KEY` |
| `LLM_MODEL` | 否 | `gpt-6-sol` | 模型名 |
| `LLM_BASE_URL` | 否 | SDK 默认 `https://api.openai.com/v1` | OpenAI 兼容端点 |

### 5.2 运行命令

```powershell
# 直接带作家名（推荐）
uv run python src/lang_graph/joke_demo.py 鲁迅

# 不带参数：终端提示输入作家名
uv run python src/lang_graph/joke_demo.py
# → 请输入作家名字（例如：鲁迅）：
```

### 5.3 输出示例

```text
模型: gpt-6-sol  端点: 默认(api.openai.com)

[分析文风] 鲁迅
- 用词冷峻精确，白话中熔入文言，凝练而富于表现力。
- 句式长短错落，短句劲利，反复与停顿常形成逼问般的节奏。
- 语气辛辣冷峭，善以反讽揭穿荒谬，悲愤中深藏同情。
- 常用白描、对比、象征与夸张，以细节刻画人物、刺破社会表象。
- 多写底层苦难、知识分子困境与国民性弱点，兼具批判意识和自我审视。

[写作第 1 版]
主任说，近来会议太多，苦了大家，非减不可。众人便鼓掌。
……（笑话正文 100~200 字）

[审稿] 通过

========================================
最终笑话（鲁迅 风格，共写了 1 版）：
……（最终笑话正文）
```

若审稿不通过，会先打印 `[审稿] 不通过，准备重写` 与 `意见：...`，随后出现 `[写作第 2 版]`，直至通过或写满 3 版。

### 5.4 查看图结构

无需跑 LLM，直接打印结构验证：

```powershell
uv run python -c "import importlib.util,sys; s=importlib.util.spec_from_file_location('j','src/lang_graph/joke_demo.py'); m=importlib.util.module_from_spec(s); sys.modules['j']=m; s.loader.exec_module(m); print(m.build_graph().get_graph().draw_mermaid())"
```

会输出与 2.1 一致的 mermaid 结构（`analyze_style → write_joke ↔ judge_joke → END`）。

---

## 6. 验证记录

| 验证项 | 方法 | 结果 |
|---|---|---|
| 依赖安装 | `uv add langgraph` | 成功安装 `langgraph==1.3.6` 及 `langchain-core`、`langgraph-checkpoint`、`langgraph-sdk` 等 27 个包，`pyproject.toml` 增加 `langgraph>=1.3.6` |
| 图编译与结构 | `build_graph().get_graph().draw_mermaid()` | 编译通过；条件边 `rewrite → write_joke`、`end → __end__` 正确 |
| 端到端实测 | `uv run python src/lang_graph/joke_demo.py 鲁迅` | 依次输出分析文风 → 第 1 版笑话 → 审稿通过 → 最终笑话，全流程正常 |
| 输入缺失兜底 | 无 `LLM_API_KEY` 时启动 | `_get_llm()` 以 `SystemExit` 提示配置方法（与 `chat_session.py` 文案一致） |
| 空输入 | 回车 / EOF | 直接退出，不发起任何网络请求 |

> 说明：回环重写分支依赖审稿模型实际判定“不通过”才触发；实测首次审稿即通过，未覆盖重写路径（代码层面由 `MAX_ATTEMPTS` 保证有界）。

---

## 7. 已知限制与扩展建议

| 方向 | 现状 | 可扩展做法 |
|---|---|---|
| 无记忆 | 每次运行独立一次图执行 | 接入 LangGraph 的 checkpointer（`MemorySaver` / SQLite），支持多轮“再改改”“换一个” |
| 无流式输出 | 每个节点内部等待 LLM 完整返回 | 节点内用 `stream=True` 逐 token 打印，或图外层换 `stream_mode="messages"` |
| 单次写作 | 只生成一版最终笑话 | 在 `judge_joke` 后并行生成 2~3 版，用 `Send`/子图做 N 选 1，展示并行与 fan-in |
| 文风要点可能泛化 | 依赖模型对作家的记忆 | 让用户补充风格样例文本，作为 few-shot 注入 `analyze_style` / `write_joke` |
| 无人工介入 | 审稿完全由模型判定 | 在重写前加 `interrupt_before` / `interrupt_after` 人工审批节点，演示 LangGraph 的 human-in-the-loop |
| 结构验证 | 只打印 mermaid | 需要图片时可加 `IPython.display`/`draw_png` 渲染（需要额外依赖，非必需） |

---

## 附：核心建图代码

```python
def build_graph():
    """组装流程图并编译成可执行对象。"""
    graph = StateGraph(JokeState)
    graph.add_node("analyze_style", analyze_style)
    graph.add_node("write_joke", write_joke)
    graph.add_node("judge_joke", judge_joke)

    graph.add_edge(START, "analyze_style")
    graph.add_edge("analyze_style", "write_joke")
    graph.add_edge("write_joke", "judge_joke")
    graph.add_conditional_edges(
        "judge_joke",
        should_revise,
        {"rewrite": "write_joke", "end": END},
    )
    return graph.compile()
```
