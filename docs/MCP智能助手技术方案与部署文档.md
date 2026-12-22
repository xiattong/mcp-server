# 低空防御大屏 MCP 智能助手 —— 技术方案与部署文档

> 适用版本：`quan-cuas-web`（Vue 3.5 + Vite 8 + Pinia 4）与 `mcp-server`（Python 3.13 / mcp SDK 2.3.0）
>
> 实现目标：在 `quan-cuas-web` 首页提供一个悬浮对话窗口，用户用自然语言即可启动 / 停止 / 查询「无人机入侵驱离演示」，效果等同于页面点击操作；业务接口通过 MCP 工具封装，鉴权 token 由浏览器请求头逐次透传，不落盘、不进配置文件。

---

## 目录

1. [背景与目标](#1-背景与目标)
2. [总体架构](#2-总体架构)
3. [关键方案设计与取舍](#3-关键方案设计与取舍)
4. [接口契约](#4-接口契约)
5. [代码清单与实现要点](#5-代码清单与实现要点)
6. [验证记录](#6-验证记录)
7. [生产环境部署](#7-生产环境部署)
8. [安全清单](#8-安全清单)
9. [已知限制与后续演进](#9-已知限制与后续演进)
10. [附录：本地联调速查](#10-附录本地联调速查)

---

## 1. 背景与目标

### 1.1 需求

| 编号 | 需求 | 验收标准 |
|---|---|---|
| R1 | 首页设计一个与大模型聊天的对话框 | 首页可打开悬浮对话窗，支持多轮中文对话 |
| R2 | 把业务接口 `.../drone/simulation/start` 封装成 MCP 服务 | MCP 工具列表里出现 `start_drone_simulation`，模型能按需调用 |
| R3 | 通过对话指令触发演示，达到页面点击效果 | 说「启动无人机入侵演示」后，后端收到与页面点击相同的业务请求，大屏告警/地图自动联动 |
| R4 | 已登录用户的身份不能泄露、不能固化到服务端 | 业务接口收到的 `Authorization` 即浏览器当前登录 token；服务端配置文件中不存在用户 token |

### 1.2 涉及的两个工程

| 工程 | 路径 | 职责 |
|---|---|---|
| 前端大屏 | `quan-cuas-web` | 悬浮聊天 UI、读取浏览器登录态、按契约请求聊天桥 |
| MCP 服务端 | `mcp-server`（`D:\caffeine\Tong\mcp-server`） | 工具定义（MCP Server）、LLM 对话编排、HTTP 聊天桥 `web_chat` |

### 1.3 设计原则

1. **最小侵入**：不改动页面已有业务逻辑（WebSocket 推送、地图、侧栏等），只在 `HomeView` 挂载一个自包含组件。
2. **凭证零存储**：登录 token 只在单次请求的内存生命周期内存在，不写 `.env`、不写数据库、不写日志。
3. **能力与入口分离**：MCP Server 只回答「能做什么」，聊天桥负责「怎么驱动 LLM 调用工具」，前端只负责「怎么交互」。
4. **复用优先**：聊天桥复用命令行客户端已有的 `ChatSession` 对话循环，不为 Web 端复制一套工具调用逻辑。
5. **失败诚实**：工具失败、鉴权失效时，模型必须如实告知，不得谎称操作成功。

---

## 2. 总体架构

### 2.1 组件拓扑

```mermaid
graph LR
    B[浏览器 quan-cuas-web<br/>ChatAssistant.vue] -->|POST /chat<br/>Authorization: Bearer token| W[web_chat 聊天桥<br/>:8001 Starlette+uvicorn]
    W -->|MCP SSE 连接<br/>headers 透传 Authorization| M[MCP Server SSE<br/>:8000 /sse]
    W -->|OpenAI 兼容协议<br/>LLM_API_KEY| L[大模型服务]
    M -->|HTTPS + Bearer token| API[quan-cuas-server 业务接口<br/>/drone/simulation/start|stop|status]
    API -->|WebSocket 推送告警| B
```

四个进程 / 角色：

| 角色 | 进程 | 传输 | 说明 |
|---|---|---|---|
| 前端 | 浏览器页面 | HTTP JSON | 悬浮对话框；构建期读取 `VITE_APP_CHAT_API` |
| 聊天桥 | `uv run web-chat` | HTTP（Starlette） | 接收问题、维护会话历史、驱动 LLM + 工具循环 |
| MCP 服务端 | `uv run mcp-server-sse` | MCP over SSE | 暴露 `start/stop/status` 等工具，从 `ctx.headers` 取 token 调业务接口 |
| 业务后端 | quan-cuas-server | HTTPS | 已有接口，无任何改动 |

### 2.2 一次完整对话的时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant C as ChatAssistant.vue
    participant A as chat.ts
    participant W as web_chat (:8001)
    participant L as LLM
    participant M as MCP SSE (:8000)
    participant S as quan-cuas-server

    U->>C: 输入「启动无人机入侵演示」/ 点击快捷指令
    C->>A: sendChatMessage(sessionId, question, signal)
    A->>A: useAuthToken().token → "Bearer <accessToken>"
    A->>W: POST /chat {session_id, question} + Authorization
    W->>W: 校验 JSON / question / Authorization（缺失返回 401）
    W->>W: 按 session_id 取会话状态（历史 + 串行锁）
    W->>M: 建立 SSE 连接（连接 headers 携带 Authorization）
    W->>M: tools/list（首次，结果转换成 OpenAI function schema）
    W->>L: chat.completions.create(messages, tools)
    L-->>W: assistant tool_calls: start_drone_simulation()
    W->>M: tools/call start_drone_simulation
    M->>M: 从 ctx.headers 读取 Authorization
    M->>S: POST /quan-cuas-server/drone/simulation/start + Authorization
    S-->>M: {code:200, msg:"...", data:...}
    M-->>W: "操作成功；返回数据：..."
    W->>L: 回填 role=tool 结果，再次请求模型
    L-->>W: 最终中文答复
    W-->>A: 200 {session_id, answer, model}
    A-->>C: 返回 answer
    C-->>U: 渲染 AI 气泡；页面经既有 WebSocket 自动刷新告警
```

### 2.3 模块职责边界

| 模块 | 文件 | 只负责 | 不负责 |
|---|---|---|---|
| 工具层 | `mcp-server/src/mcp_server/server.py` | 工具定义、从 `ctx.headers` 取凭证、调用业务接口、结果格式化 | 传输方式、LLM 编排 |
| 传输层 | `server_sse.py` / `client_sse.py` | SSE 服务如何监听、客户端连哪个地址 | 工具定义、对话逻辑 |
| 对话层 | `chat_session.py`、`llm_loop.py` | LLM 客户端、system 提示词、工具调用循环、历史回滚 | HTTP 接口、会话淘汰 |
| 桥接层 | `web_chat.py` | HTTP 路由、CORS、会话锁与内存历史、错误映射 | 工具实现细节 |
| 前端数据层 | `src/api/chat.ts`、`src/api/env.ts` | 地址配置、取 token、超时/取消、错误文案 | 界面状态 |
| 前端视图层 | `ChatAssistant.vue`、`HomeView.vue` | 消息渲染、快捷指令、本地缓存、挂载入口 | 业务接口调用 |

---

## 3. 关键方案设计与取舍

### 3.1 鉴权方案：浏览器 Header 透传（核心决策）

**问题**：MCP 工具调用业务接口需要用户登录态，token 从哪来？

| 方案 | 做法 | 优点 | 缺点 | 结论 |
|---|---|---|---|---|
| 方案 1 | 把某个登录 token 写进 `mcp-server/.env` | 实现最简单 | token 会过期且需人工更换；所有用户共用同一身份，有越权风险；密钥落盘 | 放弃 |
| **方案 2（采用）** | 浏览器每次请求带 `Authorization: Bearer <accessToken>` → 聊天桥透传给 SSE 连接 → 工具从 `ctx.headers` 读取 → 转发业务接口 | token 不落盘、不写日志；每个用户即本人身份；登录过期自然得到 401；多用户天然隔离 | 必须使用带 HTTP 头的传输（SSE/HTTP），不能用 stdio；需要透传链路每一层都携带 Header | **采用** |

**关键技术点**：

1. 前端 `useAuthToken()`（`@iw/auth-lib` 的 Pinia store）里的 `token` 是**原始 accessToken**，不含 `Bearer ` 前缀（`@iw/request-lib` 的 `AxiosEx` 会在拦截器内部拼 `Bearer ${token}`）。所以前端自己用 fetch 发请求时必须手动拼：
   ```ts
   const token = useAuthToken().token
   headers.Authorization = `Bearer ${token}`
   ```
2. token 没有过期校验都由业务后端负责：工具转发后收到 HTTP 401/403，会返回明确的引导文案，模型据此提示用户重新登录。
3. 聊天桥只在单次请求里把 `Authorization` 原样放进 `sse_client(headers=...)`，请求结束连接关闭；`ctx.headers` 只在 HTTP 类传输中有值，所以 stdio 模式下的 quan-cuas 工具会返回「缺少登录凭证」提示。

### 3.2 传输方式：为什么用 SSE

| 传输 | 是否能携带 HTTP Header | 进程模型 | 适用场景 |
|---|---|---|---|
| stdio | 否（标准输入输出管道） | 客户端拉起子进程 | 本机命令行练习、IDE 内嵌 |
| **SSE（采用）** | **是**，`sse_client(url, headers=...)` 建连时带上 | 服务端独立常驻 | 聊天桥从多个浏览器请求接入 |
| streamable-HTTP | 是 | 服务端常驻 | 协议后续演进方向，可平滑替换 |

实现要点：

- `Client(sse_client(url))` **必须显式传入 `sse_client` Transport**；直接给 `Client` 传 URL 字符串会走 streamable-HTTP。
- `web_chat.py` 每次 `/chat` 都新建一次 SSE 连接并在同一个协程任务内关闭：
  ```python
  async with Client(
      sse_client(mcp_url, headers={"Authorization": authorization},
                 timeout=10.0, sse_read_timeout=300.0),
      read_timeout_seconds=60,
  ) as client:
      ...
  ```
  这样做是为了规避 anyio 的 cancel scope 跨任务退出的问题（如果把连接缓存到全局、跨请求复用，关闭时容易报 cancel scope 错误），代价是每个问题多一次 SSE 握手（本地毫秒级）。

### 3.3 聊天桥与对话层复用

- 命令行客户端 `mcp-client-sse` 与 `web-chat` 共用 `ChatSession`：`ask()` 负责一轮提问的工具调用循环，`Web` 端只是把「新建会话」换成「传入历史 + 结束后保存历史」。
- `ChatSession.ask()` 失败回滚：以快照形式保存 `self.messages`，如果本轮 LLM 调用或工具调用抛异常，整体回滚，避免半截的 `assistant(tool_calls)` 消息缺失对应 `tool` 回复导致下一轮 API 报错。
- `verbose=False`：聊天桥模式下不向服务端控制台打印工具调用中间过程，避免日志噪音，也避免无意中把工具返回的敏感内容打到日志。
- `MAX_STEPS = 8`：单个问题的工具调用最多往返 8 轮，防止模型陷入死循环。
- 工具结果回传时只拼最小 assistant 字段 `{"role": "assistant", "content": ..., "tool_calls": [...]}`，不做 `model_dump()`，避免把 `reasoning_content` 之类的思考链字段回传给部分不兼容的模型。

### 3.4 会话与上下文管理

**服务端（web_chat.py）**：

| 机制 | 取值 | 说明 |
|---|---|---|
| 会话键 | 请求体 `session_id`，缺省生成 `uuid4().hex` | 由前端生成并保存，重名概率可忽略 |
| 会话存储 | 进程内字典 `_sessions` | 重启即清空；因此只适合单进程 / 单副本部署 |
| 历史上限 | 每会话 10 条 user 轮次（`MAX_TURNS=10`） | 按 user 消息下标裁剪，永远保留 `messages[0]`（system），不会把一组 `tool_calls` 与 `tool` 消息拆散 |
| 会话上限 | 100 个（`MAX_SESSIONS=100`） | 超限时按 `last_used` 淘汰最久未使用的会话 |
| 并发控制 | 每个会话一把 `asyncio.Lock` | 同一会话的问题串行处理，防止历史被并发请求交叉写乱 |
| 清空 | `POST /reset` 弹出该 `session_id` | 只影响本会话 |

**前端（ChatAssistant.vue）**：

- `session_id` 与消息列表存 `sessionStorage`（key：`quan-cuas-chat-assistant`），刷新页面可继续同一会话；仅当前标签页有效，关闭标签页即结束。
- 本地最多保留 60 条消息（`MAX_LOCAL_MESSAGES`），防止存储无限增长；恢复时逐条校验字段合法性，存储不可用或损坏时自动降级为纯内存。
- 「清空对话」：本地清屏 + 生成新 `session_id` + 调 `POST /reset` 释放旧会话（失败静默，不影响清屏）。

### 3.5 MCP 工具封装细节

三个业务工具均使用 `@mcp.tool(structured_output=False)`：

- **原因**：MCP SDK 对带返回值的工具默认启用结构化输出，文本会被包装成 `{"result": "..."}`。关闭后工具直接返回纯文本，模型拿到的工具结果就是面向人的中文描述，避免多余的 JSON 壳干扰理解（在改造首版时曾观察到模型回复中出现 `{'result': ...}`，加该参数后恢复为自然语言）。

统一请求函数 `_request_cuas(ctx, method, path, *, params=None, body=None) -> (ok, text)`：

| 环节 | 处理 |
|---|---|
| 取凭证 | 大小写无关遍历 `ctx.headers`，依次兼容 `authorization` / `x-cuas-authorization` / `x-cuas-token`，缺 `Bearer ` 前缀时补齐 |
| 缺失凭证 | 返回 `False` + 提示「缺少登录凭证……stdio 传输无法透传请求头」 |
| 调用业务接口 | `httpx2.AsyncClient(timeout=15.0)` 发请求到 `${CUAS_API_BASE}${path}`（`CUAS_API_BASE` 每次调用时读取，默认 `https://uii-test.iwhere.com`） |
| 业务错误码 | HTTP 401 → 提示登录过期；403 → 提示无权限；其他 ≥400 → 返回状态码与响应前 500 字符 |
| 响应解析 | 非 JSON → 明确提示；JSON → 按 `code in (200, 0)` 判成功，成功拼 `msg + 返回数据：{...}`，失败返回 `业务接口返回失败（code=...）` |

工具定义：

| 工具 | 入参 | 业务请求 | 返回 |
|---|---|---|---|
| `start_drone_simulation(ctx, zone_code=None, speed=None)` | 均可选；只传用户明确提到的字段 | `POST /quan-cuas-server/drone/simulation/start`，body 可能含 `zoneCode` / `speed` | 成功时追加说明「演示已启动（若页面已登录并保持 WebSocket 连接，告警看板、地图与告警提示会自动刷新）」 |
| `stop_drone_simulation(ctx)` | 无 | `POST .../drone/simulation/stop`，body `{}` | 业务结果文本 |
| `get_drone_simulation_status(ctx)` | 无 | `GET .../drone/simulation/status` | 业务结果文本 |

保留原有教学工具 `add`、`sub`、`multiply`、`say_hello` 与资源 `greeting://{name}`，便于继续做 MCP 练习。

### 3.6 提示词与模型行为约束

`llm_loop.py` 的 `SYSTEM_PROMPT` 明确了四条底线，用来约束工具调用时机和失败语义：

1. 只有用户明确要求启动 / 开始 / 触发演示时才调用 `start_drone_simulation`；单纯询问或闲聊不主动调用（避免"聊着聊着把演示开了"）。
2. 查询状态用 `get_drone_simulation_status`；明确要求结束才调用 `stop_drone_simulation`。
3. 工具返回失败（缺少凭证、HTTP 401 等）时如实说明原因与建议，**绝不谎称已经启动或成功**。
4. 涉及算术必须调用工具，不心算；回答用中文、简洁、先结论后说明。

模型接入只依赖 OpenAI 兼容协议，换模型只改 `LLM_MODEL`，换服务商只改 `LLM_BASE_URL` + `LLM_API_KEY`，代码无需修改。

### 3.7 前端交互与视觉方案

**挂载方式**：`HomeView.vue` 根节点 `.home-view` 是 `position: absolute; inset: 0; pointer-events: none` 的地图叠加层，子元素按需开启 `pointer-events: auto`。`ChatAssistant.vue` 用 `<Teleport to="body">` 移到 body 下，自身为 `position: fixed; left: 50%; bottom: 12px; transform: translateX(-50%); z-index: 30`，容器 `pointer-events: none`，只有面板和入口胶囊 `pointer-events: auto`：

- 默认位于底部居中，避开左侧图例（`left: 342px`）、右侧工具条（`right: 336px`）和顶部 Header（高 90px，z-index 20）；
- 展开时面板在入口按钮上方，`max-height: calc(100vh - 170px)` 防止小屏溢出；
- 面板与入口分别 Teleport 到 body：入口容器带 `transform: translateX(-50%)`，面板若在其内部会以容器为 fixed 定位参照，无法按视口坐标拖动；
- 面板可按住标题栏自由拖动（Pointer Events + `setPointerCapture`），位置限制在视口内（8px 边距），拖动结果与默认状态二选一记录在 `sessionStorage`；双击标题栏恢复默认底部居中；
- 不拦截地图的拖拽、缩放和其他区域点击。

**视觉**：沿用大屏深蓝暗色语言——`#050b18 / #0a172a / #15243a` 底色、`#355779` 描边、`#54a9ff` 主蓝、`#42d3e8` 青色高亮、`#9be8ff` 亮青文字；用户气泡右对齐蓝渐变，助手气泡暗底 + 左侧青色竖线，错误气泡暗红底 + 红色竖线。样式按项目约定直接写设计稿 px，由 `postcss-pxtorem`（`rootValue: 192`，设计稿 1920 宽）自动转 rem。

**交互细节**：

| 功能 | 实现要点 |
|---|---|
| 入口按钮 | 底部居中胶囊「智能助手 / 收起助手」，带 `aria-expanded`，展开态蓝色渐变 + 发光 |
| 标题与拖动 | 标题栏文案「智能助手」；按住标题栏可自由拖动（标题栏内按钮不触发拖动），双击标题栏恢复默认位置；窗口缩放时自动把面板收敛到视口内 |
| 空态欢迎卡 | 展示能力说明与 3 条示例指令，说明「凭证随请求透传、不落盘」 |
| 快捷指令 | `启动演示` / `查询状态` / `停止演示` 三个胶囊按钮，点击直接发送；发送中禁用 |
| 输入框 | `textarea` 随内容自增高，最多 4 行后内部滚动；`maxlength=500`；`Enter` 发送、`Shift+Enter` 换行；输入法组合期（`isComposing` / `keyCode === 229`）不误发送 |
| 发送态 | 禁用输入与按钮，消息区显示「正在思考…」三点动画；发送按钮文案切换为「思考中」 |
| 超时与取消 | 单轮 120s 超时（LLM 可能连续调多次工具）；组件卸载时 `AbortController.abort()` 取消在途请求，并置 `disposed` 防止卸载后写状态 |
| 错误处理 | 401/400/502 读取后端 `{error, hint}` 拼成可读文案；`TypeError` 映射为「无法连接聊天桥…请确认已启动 mcp-server-sse 与 web-chat 服务」；超时提示「对话请求超时，请稍后重试」 |
| 无凭证 | 未登录时前端直接提示并展开面板，不发出请求 |

---

## 4. 接口契约

### 4.1 聊天桥 HTTP 接口（前端 ↔ web_chat）

基础地址：`VITE_APP_CHAT_API`（默认 `http://127.0.0.1:8001`，末尾斜杠会被前端去掉）。
所有请求/响应均为 `application/json; charset=utf-8`。

#### `GET /health`

健康检查，同时暴露当前连接配置便于排查。

响应 `200`：

```json
{
  "status": "ok",
  "mcp_url": "http://127.0.0.1:8000/sse",
  "model": "gpt-6-sol",
  "llm_base_url": "https://www.hi-code.cc"
}
```

#### `POST /chat`

请求头：`Authorization: Bearer <accessToken>`（必填）；跨域部署时浏览器会先发 `OPTIONS` 预检。

请求体：

```json
{
  "session_id": "浏览器生成的会话标识，可缺省",
  "question": "启动无人机入侵演示"
}
```

成功响应 `200`：

```json
{
  "session_id": "与请求一致或服务端新生成",
  "answer": "模型最终回答（纯文本）",
  "model": "gpt-6-sol"
}
```

错误响应：

| HTTP 状态 | 触发条件 | 响应体 |
|---|---|---|
| 400 | 请求体不是 JSON / 不是对象 / `question` 为空 | `{"error": "question 不能为空"}` |
| 401 | 缺少 Authorization 头 | `{"error": "缺少 Authorization 请求头：请把浏览器登录后的 accessToken 以 `Authorization: Bearer <token>` 透传过来。"}` |
| 502 | LLM 调用失败、LLM_API_KEY 缺失、MCP SSE 未启动、工具链异常 | `{"error": "对话失败：...", "hint": "请确认 MCP SSE 服务端已启动（uv run mcp-server-sse），当前地址 ...；同时确认 .env 里的 LLM_API_KEY 等配置有效。"}` |

#### `POST /reset`

清空指定会话的服务端历史（无需 Authorization）。

请求体：`{"session_id": "..."}`

响应 `200`：`{"ok": true, "session_id": "..."}`；`session_id` 为空返回 `400`。

> 前端清空对话时总是生成新的 `session_id`，`/reset` 只是尽力释放旧会话；即使失败也不影响本地清屏。

### 4.2 CORS 约定

`web_chat.py` 当前配置为：

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
```

- 本地开发时前端位于 `http://localhost:5173`，聊天桥位于 `http://127.0.0.1:8001`，属于跨域；因为请求带 `Authorization` 非简单头，浏览器会先 `OPTIONS /chat` 预检，已被放行。
- 前端携带的是手动设置的 `Authorization` 头，**未开启 `credentials: 'include'`**，因此不存在 Cookie 跨域凭据问题。
- 生产环境建议改为同源反向代理（见 7.4），或把 `allow_origins` 收紧为实际前端域名（见 7.4.3）。

### 4.3 MCP 工具契约（web_chat ↔ MCP Server）

| 工具名 | 参数（JSON Schema） | 返回类型 | 说明 |
|---|---|---|---|
| `start_drone_simulation` | `zone_code?: string`、`speed?: number` | 纯文本 | 启动演示 |
| `stop_drone_simulation` | 无 | 纯文本 | 停止演示 |
| `get_drone_simulation_status` | 无 | 纯文本 | 查询状态（只读） |
| `add` / `sub` / `multiply` | `a: number`、`b: number` | 数值 | 原有演示工具 |
| `say_hello` | `name: string` | 字符串 | 原有演示工具 |

工具通过 `ctx.headers` 接收的 `Authorization` 与会话上下文无关，只在当前 SSE 连接存活期间有效。

---

## 5. 代码清单与实现要点

### 5.1 `mcp-server` 工程

| 文件 | 变更 | 要点 |
|---|---|---|
| `pyproject.toml` | 修改 | 依赖新增 `starlette`、`uvicorn`；新增脚本入口 `web-chat = "mcp_server.web_chat:main"` |
| `.env.example` | 修改 | 新增 `CUAS_API_BASE`、`WEB_CHAT_HOST`、`WEB_CHAT_PORT`、`MCP_URL/HOST/PORT/SSE_PATH` 说明；明确 token 不写进 env |
| `src/mcp_server/server.py` | 修改 | 新增业务接口路径常量、`_extract_authorization`、`_format_cuas_payload`、`_request_cuas` 与三个演示工具（`structured_output=False`） |
| `src/mcp_server/llm_loop.py` | 修改 | 更新 `SYSTEM_PROMPT` 为低空防御演示助手；`LLM_*` 配置与工具 schema 转换保持不变 |
| `src/mcp_server/chat_session.py` | 修改 | 支持 `history` 恢复与 `verbose` 静默模式，供 `web_chat` 复用 |
| `src/mcp_server/web_chat.py` | 新增 | Starlette 应用：`/health`、`/chat`、`/reset`、CORS、会话内存状态与锁、SSE 透传、错误展平（`BaseExceptionGroup` → 可读文本） |

`web_chat.py` 会话核心代码（节选）：

```python
MAX_SESSIONS = 100
MAX_TURNS = 10

@dataclass
class SessionState:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    messages: list[dict] = field(default_factory=list)
    last_used: float = 0.0

_sessions: dict[str, SessionState] = {}

def _trim_history(messages: list[dict]) -> list[dict]:
    """按完整的 user 轮次裁剪历史，避免把 assistant(tool_calls) 和 tool 消息拆散。"""
    user_indexes = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    if len(user_indexes) <= MAX_TURNS:
        return messages
    return [messages[0], *messages[user_indexes[-MAX_TURNS:]]]
```

### 5.2 `quan-cuas-web` 工程

| 文件 | 变更 | 要点 |
|---|---|---|
| `.env.development` | 修改 | 新增 `VITE_APP_CHAT_API=http://127.0.0.1:8001` |
| `.env.docker` | 修改 | 同上，供 Docker 场景使用 |
| `src/api/env.ts` | 修改 | `env.chatApi = import.meta.env.VITE_APP_CHAT_API || 'http://127.0.0.1:8001'` |
| `src/api/chat.ts` | 新增 | 聊天桥客户端：取 token、超时与外部取消合并、错误分类映射、`sendChatMessage` / `resetChatSession` |
| `src/views/home/components/ChatAssistant.vue` | 新增 | 悬浮对话窗（Teleport、消息渲染、快捷指令、本地持久化、输入法处理、样式） |
| `src/views/home/HomeView.vue` | 修改 | 导入并挂载 `<ChatAssistant />` |

`src/api/chat.ts` 的两个关键片段：

```ts
/** 取浏览器登录后的 accessToken，拼成 Bearer 头透传给聊天桥 */
function buildAuthorization(): string {
  const token = useAuthToken().token
  if (!token) throw new Error('未获取到登录凭证，请刷新页面重新登录后再试')
  return `Bearer ${token}`
}
```

```ts
// 超时与组件卸载共用同一个 AbortController；区分超时/主动取消以给出准确提示
const controller = new AbortController()
let timedOut = false
const timer = window.setTimeout(() => {
  timedOut = true
  controller.abort()
}, CHAT_TIMEOUT)
const onExternalAbort = () => controller.abort()
options.signal?.addEventListener('abort', onExternalAbort, { once: true })

const res = await fetch(`${CHAT_BASE_URL}${path}`, {
  method: 'POST',
  headers,
  body: JSON.stringify(body),
  signal: controller.signal,
})
```

> `resetChatSession` 标记 `auth: false`，不带 Authorization，且 `catch` 后固定返回 `{ ok: false, session_id }`，保证清空对话永远是本地优先、不会因为网络失败卡住界面。

---

## 6. 验证记录

### 6.1 服务端与链路

| 验证项 | 方法 | 结果 |
|---|---|---|
| MCP 工具注册 | 列出 `tools/list` | 7 个工具：`add`、`sub`、`multiply`、`say_hello`、`start_drone_simulation`、`stop_drone_simulation`、`get_drone_simulation_status` |
| 工具返回纯文本 | 带伪造 token 调 `tools/call get_drone_simulation_status` | 返回 `SUCCESS；返回数据：{"phase": "RUNNING", ...}`，无 `{"result": ...}` 包装 |
| 缺凭证兜底 | 不带 Header 调工具 | 返回「缺少登录凭证……」提示，不发起业务请求 |
| 聊天桥健康检查 | `GET /health` | 200，`mcp_url`、`model`、`llm_base_url` 正确 |
| 缺 Authorization | `POST /chat` 无请求头 | 401 + 中文错误提示 |
| 带凭证对话（UTF-8） | `Origin: http://localhost:5173` + `Authorization: Bearer fake-token-for-test`，问「查询当前无人机演示状态」 | 200，CORS 响应头 `Access-Control-Allow-Origin: *`；模型实际调用状态工具并回答「当前无人机演示正在运行（RUNNING）……区域：泉州低空安防……悬停状态……770 米……」 |
| 会话清空 | `POST /reset` | 200 `{"ok":true,"session_id":"..."}` |
| CORS 预检 | `OPTIONS /chat`，`Access-Control-Request-Headers: authorization,content-type` | 200，允许 `authorization,content-type`，方法含 POST/OPTIONS |

### 6.2 前端

| 验证项 | 方法 | 结果 |
|---|---|---|
| 类型检查 | `node_modules\.bin\vue-tsc.cmd --build` | 新增/改动文件 0 报错（仓库原有 `GimbalControlCard.vue`、`useDroneFlight.ts` 存在历史报错，与本次无关） |
| ESLint / oxlint / Prettier | 指定 4 个相关文件检查 | 0 warning / 0 error，格式检查通过 |
| Vite 编译 | 访问 dev server 的 `ChatAssistant.vue`、`HomeView.vue` 模块 | 均 200；`HomeView` 已包含 `ChatAssistant` 引用，`ChatAssistant` 编译产物包含 setup 逻辑、无编译错误 |

> 环境提示：本机未安装全局 `pnpm`，验证时使用 `node_modules\.bin\*.cmd` 或 `npx`。验证时临时启动的 8000/8001 后端进程已停止，不占用端口。

---

## 7. 生产环境部署

### 7.1 推荐拓扑与前置条件

生产推荐**同源反向代理**：前端与聊天桥挂在同一个域名下（如 `https://cuas.example.com`），避免 HTTPS 页面访问 `http://IP:8001` 触发混合内容拦截（Mixed Content），也免去跨域与 CORS 配置。

```mermaid
graph LR
    U[用户浏览器 HTTPS] --> G[Nginx / 网关 :443]
    G -->|/quan-cuas-web/| S[quan-cuas-web 静态产物]
    G -->|/quan-cuas-chat/| W[web-chat:8001]
    W --> M[mcp-server-sse:8000<br/>仅内网可达]
    M --> API[quan-cuas-server 业务接口]
    W --> LLM[LLM 服务]
```

前置条件：

- 一台可运行 Docker / Docker Compose 的 Linux 服务器（或 Python 3.13 + uv 环境）；
- 已安装 Nginx（或既有网关），拥有可签发证书的域名与 HTTPS 证书；
- `mcp-server` 代码（含 `pyproject.toml`、`uv.lock`、`src/`）；
- 可用的 `LLM_API_KEY`（及对应 `LLM_MODEL`、`LLM_BASE_URL`）；
- 生产环境的业务接口根地址 `CUAS_API_BASE`（当前缺省为测试环境 `https://uii-test.iwhere.com`，上线前按实际环境改）；
- 不要在任何镜像、仓库、Compose 文件里硬编码真实 Key：用服务器 `.env`、Docker secrets 或 K8s Secret 注入。

### 7.2 环境变量清单

| 变量 | 所属组件 | 默认值 | 生产建议 | 说明 |
|---|---|---|---|---|
| `LLM_API_KEY` | web-chat | 无（必填） | 用 Secret 注入 | 也兼容 `OPENAI_API_KEY` |
| `LLM_MODEL` | web-chat | `gpt-6-sol` | 按服务商实际模型填写 | 仅改环境变量换模型 |
| `LLM_BASE_URL` | web-chat | OpenAI 官方端点 | 按服务商填写 | 必须 HTTPS 且网络可达 |
| `CUAS_API_BASE` | mcp-server | `https://uii-test.iwhere.com` | 改为生产业务域名，末尾不带 `/` | 每次工具调用时读取 |
| `MCP_HOST` / `MCP_PORT` / `MCP_SSE_PATH` | mcp-server | `127.0.0.1` / `8000` / `/sse` | 容器内建议 `0.0.0.0` + `8000` | 监听地址 |
| `MCP_URL` | web-chat | `http://127.0.0.1:8000/sse` | 如 `http://mcp-server-sse:8000/sse` | 设置后忽略 MCP_HOST/PORT/SSE_PATH |
| `WEB_CHAT_HOST` / `WEB_CHAT_PORT` | web-chat | `127.0.0.1` / `8001` | 容器内 `0.0.0.0` + `8001` | 聊天桥监听地址 |
| `VITE_APP_CHAT_API` | 前端（构建期） | `http://127.0.0.1:8001` | `/quan-cuas-chat`（同源代理）或独立 HTTPS 域名 | **构建时内联进 JS，改值必须重新构建** |
| `VITE_APP_BASE_API` / `VITE_APP_WS_API` | 前端（构建期） | 见 `.env.development` | 按环境填写 | 原有配置，本次未改动 |

> 注意：`CUAS_API_BASE` 在 `server.py` 中每次调用实时读取；`LLM_*` 在 `llm_loop.py` 模块导入时读取，修改后需重启 `web-chat` 才生效。

### 7.3 部署 mcp-server（后端两个服务）

#### 7.3.1 方式 A：Docker Compose（推荐）

在服务器上新建部署目录（如 `/opt/quan-cuas-ai`），目录结构：

```text
/opt/quan-cuas-ai/
├── .env                 # 生产配置（chmod 600，不进版本库）
├── docker-compose.yml
└── mcp-server/          # 从仓库拉取的 mcp-server 代码
    ├── Dockerfile
    ├── pyproject.toml
    ├── uv.lock
    └── src/
```

`mcp-server/Dockerfile`：

```dockerfile
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# 先装依赖，利用镜像缓存
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000 8001

CMD ["python", "-m", "mcp_server.server_sse"]
```

`docker-compose.yml`：

```yaml
services:
  mcp-server-sse:
    build: ./mcp-server
    image: quan-cuas/mcp-server:${APP_VERSION:-latest}
    restart: unless-stopped
    command: ["python", "-m", "mcp_server.server_sse"]
    environment:
      MCP_HOST: 0.0.0.0
      MCP_PORT: "8000"
      MCP_SSE_PATH: /sse
      CUAS_API_BASE: ${CUAS_API_BASE}
    env_file:
      - .env
    # 只在 compose 内部网络暴露，不映射到宿主机公网
    expose:
      - "8000"
    networks:
      - cuas-ai

  web-chat:
    image: quan-cuas/mcp-server:${APP_VERSION:-latest}
    restart: unless-stopped
    command: ["python", "-m", "mcp_server.web_chat"]
    depends_on:
      - mcp-server-sse
    environment:
      WEB_CHAT_HOST: 0.0.0.0
      WEB_CHAT_PORT: "8001"
      MCP_URL: http://mcp-server-sse:8000/sse
      LLM_API_KEY: ${LLM_API_KEY}
      LLM_MODEL: ${LLM_MODEL:-gpt-6-sol}
      LLM_BASE_URL: ${LLM_BASE_URL:-}
    expose:
      - "8001"
    networks:
      - cuas-ai
    healthcheck:
      test: ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3)\""]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 10s

networks:
  cuas-ai:
    driver: bridge
```

说明：

- `web-chat` 如果与 Nginx 不在同一台宿主机的 Compose 网络中，可改为 `ports: ["127.0.0.1:8001:8001"]`（仅本机回环暴露）让宿主机 Nginx 反代，**不要绑 `0.0.0.0` 暴露到公网**。
- **`web-chat` 必须以单 worker 运行**（上面的 `python -m mcp_server.web_chat` 默认即单进程）：会话历史保存在进程内存 `_sessions` 中，多 worker / 多副本之间不共享，会出现「同一会话上下文随机丢失」的问题。如未来需要多副本，需改造为 Redis 存会话或网关按用户粘性路由。
- 两个容器共享同一镜像，仅启动命令不同，构建一次即可。
- 服务器上的 `.env`（示例，权限 `chmod 600`）：

```dotenv
LLM_API_KEY=sk-xxxxxx
LLM_MODEL=gpt-6-sol
LLM_BASE_URL=
CUAS_API_BASE=https://uii-prod.example.com
APP_VERSION=2026.12.22
```

启动与查看：

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f web-chat
# 容器内自检
docker compose exec web-chat python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/health').read().decode())"
```

#### 7.3.2 方式 B：裸机 + systemd（无 Docker 环境）

```bash
# 1) 安装 uv 与 Python 3.13（按官方方式），拉代码
sudo mkdir -p /opt/mcp-server && cd /opt/mcp-server
# 拷入 pyproject.toml、uv.lock、src/、.env（chmod 600）
uv sync --frozen --no-dev

# 2) 创建运行用户
sudo useradd --system --no-create-home --shell /usr/sbin/nologin cuas || true
sudo chown -R cuas:cuas /opt/mcp-server
```

`/etc/systemd/system/mcp-server-sse.service`：

```ini
[Unit]
Description=quan-cuas MCP SSE Server
After=network-online.target
Wants=network-online.target

[Service]
User=cuas
WorkingDirectory=/opt/mcp-server
Environment=MCP_HOST=127.0.0.1
Environment=MCP_PORT=8000
EnvironmentFile=/opt/mcp-server/.env
ExecStart=/opt/mcp-server/.venv/bin/python -m mcp_server.server_sse
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

`/etc/systemd/system/web-chat.service`：

```ini
[Unit]
Description=quan-cuas Web Chat Bridge
After=network-online.target mcp-server-sse.service
Wants=mcp-server-sse.service

[Service]
User=cuas
WorkingDirectory=/opt/mcp-server
Environment=WEB_CHAT_HOST=127.0.0.1
Environment=WEB_CHAT_PORT=8001
Environment=MCP_URL=http://127.0.0.1:8000/sse
EnvironmentFile=/opt/mcp-server/.env
ExecStart=/opt/mcp-server/.venv/bin/python -m mcp_server.web_chat
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now mcp-server-sse web-chat
sudo systemctl status mcp-server-sse web-chat
```

> `python -m mcp_server.web_chat` 等价于 `uv run web-chat`；裸机也可以用 `ExecStart=/opt/mcp-server/.venv/bin/web-chat`。

### 7.4 前端构建与网关配置

#### 7.4.1 配置生产聊天桥地址

前端默认读取 `import.meta.env.VITE_APP_CHAT_API`，缺省回落到 `http://127.0.0.1:8001`。生产按同源代理方案设为 `/quan-cuas-chat`。

**重要：Vite 在构建时把 `VITE_*` 内联进打包产物，修改后必须重新构建前端镜像，仅改 Nginx 无效。**

当前仓库的 Jenkinsfile 构建命令是 `pnpm install && pnpm run build-only`（`vite build`，默认 `mode=production`）。Vite 生产模式只会读取 `.env`、`.env.production`（及 `.local`）和进程环境变量，**不会读取 `.env.docker`**（只有 `vite build --mode docker` 才会）。上线时任选一种方式注入：

1. 在 CI 构建环境设置环境变量（Vite 优先读进程环境变量）：
   ```bash
   VITE_APP_CHAT_API=/quan-cuas-chat pnpm run build-only
   ```
   或在 Jenkins 流水线环境变量里配置 `VITE_APP_CHAT_API=/quan-cuas-chat`；
2. 在仓库新增 `.env.production`：
   ```dotenv
   VITE_APP_CHAT_API=/quan-cuas-chat
   ```
3. 或保持 `.env.docker` 作为生产配置来源，把流水线构建命令改为 `vite build --mode docker`。

若采用独立域名方案（例如 `https://chat-api.example.com`），则把 `VITE_APP_CHAT_API` 设为该完整 HTTPS 地址，并按 7.4.3 配置跨域。

#### 7.4.2 Nginx 配置（同源代理，推荐）

假设前端构建产物 `dist/` 部署到 `/usr/share/nginx/html/quan-cuas-web/`：

```nginx
server {
    listen 443 ssl http2;
    server_name cuas.example.com;

    ssl_certificate     /etc/nginx/certs/cuas.example.com.pem;
    ssl_certificate_key /etc/nginx/certs/cuas.example.com.key;

    # 1) 前端静态资源（Vite base = /quan-cuas-web/）
    location /quan-cuas-web/ {
        root /usr/share/nginx/html;
        try_files $uri $uri/ /quan-cuas-web/index.html;

        # index.html 不缓存，带 hash 的 assets 长缓存（可按需调整）
        location = /quan-cuas-web/index.html {
            add_header Cache-Control "no-cache";
        }
    }

    # 2) 聊天桥同源反向代理：/quan-cuas-chat/chat -> http://web-chat:8001/chat
    location /quan-cuas-chat/ {
        # 末尾的 / 会把 /quan-cuas-chat/ 前缀剥掉再转给后端
        proxy_pass http://web-chat:8001/;

        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # 超时必须大于前端 120s 的单轮超时；避免 LLM 多步工具调用被网关提前掐断
        proxy_connect_timeout 5s;
        proxy_send_timeout 200s;
        proxy_read_timeout 200s;

        # 预留后续流式输出能力；同时避免响应被缓冲后一次性吐出
        proxy_buffering off;

        # 聊天请求体很小，限制体积防滥用
        client_max_body_size 64k;

        # 注意：不要在 access_log 格式里记录 Authorization 头
    }
}
```

部署要点核对：

- 前端调用 `${VITE_APP_CHAT_API}/chat` → `https://cuas.example.com/quan-cuas-chat/chat` → 被代理到 `http://web-chat:8001/chat`，完整保留 `Authorization` 头（Nginx 默认透传请求头，不额外打日志）。
- `/reset`、`/health` 同样经 `/quan-cuas-chat/` 前缀代理。
- 同源后浏览器不再触发跨域预检，也无需依赖后端 CORS 放行；`web_chat.py` 当前 `allow_origins=["*"]` 可以保持不变，但建议按 7.4.3 收紧。
- 如果 `proxy_pass` 写成不带末尾 `/` 的 `http://web-chat:8001`，路径会保留 `/quan-cuas-chat/chat` 导致 404——务必保留 `/` 或使用 `rewrite`。

#### 7.4.3 跨域独立域名方案（备选）

若聊天桥使用独立子域名（如 `https://chat-api.example.com`），需要：

1. 该域名 Nginx 同样终止 TLS，反代到 `web-chat:8001`，配置 `proxy_read_timeout 200s`；
2. 后端允许前端来源跨域。当前代码 `allow_origins=["*"]` 已可用（不携带 Cookie 凭据，`*` 合法）；为防任意站点盗用本服务（会消耗 LLM 额度并转发调用方自己的 token），建议把 `web_chat.py` 的 `create_app()` 改为从环境变量读取白名单：

```python
def create_app() -> Starlette:
    app = Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/chat", chat, methods=["POST"]),
            Route("/reset", reset, methods=["POST"]),
        ]
    )
    origins = [
        item.strip()
        for item in os.getenv("WEB_CHAT_ALLOW_ORIGINS", "*").split(",")
        if item.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app
```

并在 `.env.example` 中补充 `WEB_CHAT_ALLOW_ORIGINS=https://cuas.example.com`（上述为建议改造，当前仓库尚未内置该变量）。

3. 前端 `VITE_APP_CHAT_API=https://chat-api.example.com`；确认 HTTPS 证书有效，避免混合内容。

### 7.5 发布与验收步骤

| 步骤 | 操作 | 期望结果 |
|---|---|---|
| 1 | 后端构建并启动 | `docker compose ps` 两个服务均 running；`mcp-server-sse` 日志出现「SSE 服务端已启动」；`web-chat` 日志出现「聊天桥已启动」 |
| 2 | 内网健康检查 | `docker compose exec web-chat python -c "..."` 或 `curl http://127.0.0.1:8001/health` 返回 `{"status":"ok","mcp_url":"http://mcp-server-sse:8000/sse",...}` |
| 3 | 网关健康检查 | `curl -i https://cuas.example.com/quan-cuas-chat/health` 返回 200 且 JSON 内容正确 |
| 4 | 未带凭证校验 | `curl -i -X POST https://cuas.example.com/quan-cuas-chat/chat -H "Content-Type: application/json" -d '{"question":"你好"}'` 返回 401 与中文提示 |
| 5 | 前端镜像发布 | 重新构建并发布包含 `VITE_APP_CHAT_API=/quan-cuas-chat` 的前端产物；打开首页底部出现「智能助手」入口 |
| 6 | 浏览器实测（已登录） | 打开对话窗 → 点「查询状态」→ 返回当前演示状态；点「启动演示」→ 页面告警看板、地图、泛红提示出现变化；点「停止演示」→ 演示停止 |
| 7 | 刷新与清空 | 刷新页面后历史仍在（sessionStorage）；点清空后消息清空且新问题不携带旧上下文 |
| 8 | 异常路径 | 停掉 `web-chat` 后发消息，界面出现「无法连接聊天桥…」；退出登录后发消息提示缺少凭证（401 文案） |

### 7.6 运维与升级

- **日志**：`docker compose logs -f web-chat` 或 `journalctl -u web-chat -f`。uvicorn 访问日志只记录方法、路径、状态码，不记录请求头；`verbose=False` 不打印工具中间结果；不要在 Nginx 或网关开启记录 `Authorization` 的自定义日志。
- **状态与会话**：`web-chat` 重启会清空内存历史；前端 `sessionStorage` 仍保留原 `session_id`，下一次提问时服务端会按需新建会话状态，功能不受影响，只是模型不再记得重启前的上下文。
- **超时链路**（从外到内）：前端 120s < Nginx 200s；`web-chat` SSE 读超时 300s、MCP 客户端 `read_timeout_seconds=60`；LLM SDK 默认超时。调大模型响应时间时优先放宽 Nginx 的 `proxy_read_timeout`，并同步评估前端 `CHAT_TIMEOUT`。
- **升级流程**：
  1. 拉取新代码 → 重新构建镜像（带版本号 tag）→ `docker compose up -d`；
  2. 前端重新执行 CI 构建发布；
  3. 验收 7.5 中步骤 2、3、6；
  4. 回滚时把 `APP_VERSION` 切回上一版本镜像并重启即可（配置保留在 `.env`）。
- **Key 轮换**：更新 `.env` 中 `LLM_API_KEY` 后 `docker compose restart web-chat`（进程启动时才读取 LLM 配置）。
- **容量与限流**：每个 `/chat` 会占用一条到 MCP SSE 的连接，并等待一次完整 LLM 工具调用链（常见 2~20s）。建议在网关对 `/quan-cuas-chat/chat` 做基础限流（如按 IP / 用户每分钟 N 次），避免额度被刷；单会话内并发已被后端 `asyncio.Lock` 串行化。
- **演练提示**：启动/停止演示会真实影响测试或生产环境的大屏联动，发布验收完成后注意复位演示状态。

---

## 8. 安全清单

| 项目 | 当前实现 | 生产建议 |
|---|---|---|
| 登录 token | 仅随请求头在内存中透传，不落盘、不写日志 | 保持；网关不记录 Authorization；`.env` 权限 600 |
| LLM Key | 只在 `mcp-server/.env`（被 `.gitignore` 忽略） | 使用 Secret 管理 / 注入，不提交仓库、不写进镜像 |
| 跨域 | `allow_origins=["*"]` | 同源代理可消除跨域；跨域部署时收紧为前端域名白名单 |
| MCP SSE 服务（8000） | 无独立鉴权，依赖内部网络 | 只监听内网 / Compose 内部网络，禁止公网暴露 |
| 聊天桥（8001） | 校验必须携带 Authorization；缺凭证拒绝 | 置于 HTTPS 网关后，不直接暴露端口；增加限流 |
| 越权风险 | 工具使用调用方自己的 token 调业务接口，业务后端权限校验仍然生效 | 保持；不要把高权限 token 固化到服务端 |
| `/reset` | 无需凭证，按 `session_id` 清空 | `session_id` 为前端 UUID，不可枚举；如需更严格可在网关侧鉴权 |
| `/health` | 暴露 `mcp_url`、`model`、`llm_base_url` | 生产可通过网关限制仅内网访问，或精简返回字段 |
| 输入长度 | 前端 `maxlength=500`，请求体可被绕过 | 建议网关 `client_max_body_size` + 后端对 `question` 长度设上限（当前后端只校验非空） |
| 错误信息 | 502 会包含异常类型与地址提示 | 留意内部地址只在内网可见，避免暴露到公网错误页 |

---

## 9. 已知限制与后续演进

1. **非流式响应**：当前 `/chat` 为一次性返回最终答案，前端显示「正在思考…」，看不到模型中间步骤。后续可把 `/chat` 改为 SSE / chunked 传输，并把工具调用过程（"正在启动演示…"）推给前端。
2. **会话存内存**：单进程重启丢失历史、不支持多副本水平扩展；如需扩容可迁移到 Redis 存储 `session_id → messages`，并解除单 worker 约束。
3. **MCP 连接策略**：每个 `/chat` 新建一条 SSE 连接，换来取消作用域安全；高并发下可评估连接池或迁移 streamable-HTTP 传输。
4. **工具调用可见性**：前端不直接展示模型调了哪个工具，只展示最终回答；可在响应中附加 `steps` 字段供界面折叠展示。
5. **前端多会话管理**：当前每个标签页单会话；如需历史会话列表，可在后端持久化会话并在前端增加会话抽屉。
6. **安全增强**：CORS 白名单环境变量化、`/chat` 限流、`/health` 精简、问题长度限制，均可按第 8 节建议迭代。

---

## 10. 附录：本地联调速查

### 10.1 启动顺序

```powershell
# 终端 A：MCP SSE 服务端（D:\caffeine\Tong\mcp-server）
uv run mcp-server-sse
# → SSE 服务端已启动：http://127.0.0.1:8000/sse

# 终端 B：聊天桥（D:\caffeine\Tong\mcp-server）
uv run web-chat
# → 聊天桥已启动：http://127.0.0.1:8001（POST /chat，GET /health；Ctrl+C 停止）

# 终端 C：前端（D:\caffeine\iwhere\quanzhou\quan-cuas-web）
pnpm dev   # 或 npx vite
# → 打开 http://localhost:5173/quan-cuas-web/
```

首次准备：

```powershell
# mcp-server
Copy-Item .env.example .env   # 填 LLM_API_KEY 等
uv sync                        # 装依赖并生成 .venv\Scripts\web-chat.exe 等命令
```

### 10.2 快速自检命令（PowerShell）

```powershell
# 健康检查
Invoke-RestMethod http://127.0.0.1:8001/health | ConvertTo-Json

# 缺凭证应返回 401
Invoke-WebRequest -UseBasicParsing -Method Post -Uri http://127.0.0.1:8001/chat `
  -ContentType 'application/json' -Body '{"question":"你好"}'

# 带凭证的真实对话（注意：PowerShell 5.1 直接用字符串 Body 发送中文会乱码，
# 中文问题建议用 Python 发送 UTF-8，或用浏览器/前端界面验证）
```

> 经验提醒：PowerShell 5.1 的 `Invoke-WebRequest` 发送含中文的 JSON 字符串时编码不是 UTF-8，会导致后端收到乱码问题；自动化脚本请使用 Python `urllib`/`httpx` 显式 `encode('utf-8')`，日常联调直接用前端页面即可。

### 10.3 关键文件位置

| 位置 | 路径 |
|---|---|
| 前端 API 客户端 | `quan-cuas-web/src/api/chat.ts` |
| 前端环境配置 | `quan-cuas-web/src/api/env.ts`、`.env.development`、`.env.docker` |
| 前端对话组件 | `quan-cuas-web/src/views/home/components/ChatAssistant.vue` |
| 前端挂载入口 | `quan-cuas-web/src/views/home/HomeView.vue` |
| MCP 工具定义 | `mcp-server/src/mcp_server/server.py` |
| MCP SSE 启动 | `mcp-server/src/mcp_server/server_sse.py` |
| LLM 配置与提示词 | `mcp-server/src/mcp_server/llm_loop.py` |
| 对话循环 | `mcp-server/src/mcp_server/chat_session.py` |
| 聊天桥 | `mcp-server/src/mcp_server/web_chat.py` |
| 环境变量模板 | `mcp-server/.env.example` |
