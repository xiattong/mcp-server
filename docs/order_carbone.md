# 工单报表导出示例技术文档：LangGraph + carbone-mcp（order_carbone）

> 对应源码：[`src/work_order_carbone/order_carbone.py`](../src/work_order_carbone/order_carbone.py)（命令行入口）
> 核心流程：[`src/work_order_carbone/order_report.py`](../src/work_order_carbone/order_report.py)（命令行与 REST 接口共用）
> REST 接口：[`src/work_order_carbone/order_report_api.py`](../src/work_order_carbone/order_report_api.py)（`POST /render-order`，供 Java 等外部程序调用）
> 工单 JSON 示例：[`src/work_order_carbone/order_sample.json`](../src/work_order_carbone/order_sample.json)
> Word 模板： [`src/work_order_carbone/order_template.docx`](../src/work_order_carbone/order_template.docx)
>
> 运行环境：Python 3.13 + uv；Node.js >= 20.3（`npx -y carbone-mcp` 本地拉起官方 Carbone MCP 服务）
>
> 一句话概括：把一份低空巡检工单 JSON 交给 LangGraph 编排的三步流程，由 carbone-mcp 的 `render_document` 工具填入 Word 模板，导出可交付的工单报表（DOCX，可选转 PDF）。

---

## 目录

1. [目标与需求](#1-目标与需求)
2. [总体设计](#2-总体设计)
3. [工单 JSON 示例（低空巡检工单）](#3-工单-json-示例低空巡检工单)
4. [Word 模板占位符实例](#4-word-模板占位符实例)
5. [运行方式与配置](#5-运行方式与配置)
6. [验证记录](#6-验证记录)
7. [已知限制与扩展建议](#7-已知限制与扩展建议)

---

## 1. 目标与需求

| 编号 | 需求 | 验收标准 |
|---|---|---|
| R1 | 使用 carbone-mcp 导出工单报表 | 通过 MCP 协议（stdio）调用 carbone-mcp 的 `render_document`，输入「Word 模板 + JSON 数据」输出报表文件 |
| R2 | 提供低空巡检工单 JSON 示例 | `order_sample.json` 覆盖工单抬头、机组、巡检任务、缺陷记录、飞行统计等字段，可直接渲染 |
| R3 | 提供 Word 模板占位实例 | `order_template.docx` 内含 `{d.xxx}` 字段占位、`[i]`/`[i+1]` 循环行与 `:formatD` 格式化示例 |
| R4 | 体现 LangGraph 编排 | `StateGraph` + `TypedDict` State + 三个节点（校验/渲染/校验输出）组成固定流程，过程可视化 |
| R5 | 复用项目配置约定 | 凭证从 `.env` / 环境变量读取（`CARBONE_API_KEY` / `CARBONE_BASE_URL`），不写死在代码里 |

定位：教学型 demo，演示「**MCP 文档生成服务如何接入 LangGraph 工作流**」。和 `joke_demo.py` 不同，本图的节点**不调用大模型**，LangGraph 只负责流程编排，文档渲染完全交给 carbone-mcp。

---

## 2. 总体设计

### 2.1 流程图

```mermaid
graph TD
    START([START]) --> A["prepare_order<br/>① 校验工单 + 派生 stats"]
    A --> B["render_report<br/>② 调 carbone-mcp render_document"]
    B --> C["verify_output<br/>③ 校验导出文件存在且非空"]
    C --> END([END])
```

三个节点顺序执行，职责单一：

| 节点 | 输入 state 字段 | 输出更新字段 | 说明 |
|---|---|---|---|
| `prepare_order` | `order` | `order`（含 `stats`）、`stats` | 校验 `orderNo` / `title` 必填、`tasks` / `findings` 为数组；从明细派生 `stats.taskCount`、`stats.defectTaskCount`、`stats.totalPhotos`、`stats.findingCount` |
| `render_report` | `order`、`template_path`、`output_path`、`output_format` | `render_message` | 以 stdio 方式拉起 `npx -y carbone-mcp`，调用 `render_document` 把数据写进模板并落盘 |
| `verify_output` | `output_path` | `output_size` | 确认文件已生成、非空，且文件头与目标格式匹配（docx 为 zip 包、PDF 以 `%PDF` 开头），否则抛错终止 |

### 2.2 状态定义（OrderState）

```python
class OrderState(TypedDict, total=False):
    order: dict            # 工单数据（prepare_order 补充 stats 后传给模板）
    stats: dict            # 统计字段
    template_path: str     # Word 模板路径（carbone-mcp 要求绝对路径）
    output_path: str       # 导出文件保存路径
    output_format: str     # docx（默认）或 pdf
    render_message: str    # carbone-mcp 返回的文本
    output_size: int       # 导出文件字节数
```

### 2.3 与 carbone-mcp 的交互

```mermaid
sequenceDiagram
    participant U as 用户命令行
    participant G as LangGraph
    participant P as order_carbone.py
    participant C as carbone-mcp（npx 子进程）
    participant API as Carbone API

    U->>G: astream(初始 state)
    G->>P: prepare_order(state)
    P-->>G: order + stats
    G->>P: render_report(state)
    P->>C: stdio 连接 + call_tool("render_document", ...)
    C->>API: POST /render（模板 + JSON 数据）
    API-->>C: 渲染结果文件字节
    C-->>P: 保存到 outputPath，返回文本
    P-->>G: render_message
    G->>P: verify_output(state)
    P-->>G: output_size
    G-->>U: 终端打印三步过程与最终路径
```

`render_document` 关键参数映射（均为 carbone-mcp 2.x 的参数名）：

| 工具参数 | 传值 | 说明 |
|---|---|---|
| `template` | 模板绝对路径 | stdio 本地模式支持本地路径；只写文件名会被当成 base64 |
| `data` | 工单 dict | 供模板里的 `{d.…}` 标签读取 |
| `outputPath` | 导出绝对路径 | 仅 stdio 本地模式有效；不会覆盖已有文件，脚本用 `_unique_output_path()` 自动加序号 |
| `convertTo` | `pdf`（仅格式不同时传） | 模板是 docx 而 `--format pdf` 时让 Carbone 渲染后转换格式 |
| `reportName` | `低空巡检工单报表_<工单号>` | 未指定 `outputPath` 时用于命名结果文件 |
| `lang` | `zh-cn` | 影响 `:formatD` 本地化与数字格式 |
| `timezone` | `Asia/Shanghai` | 日期格式化时区 |

### 2.4 凭证校验与错误处理

- `check_credentials()`：未设置 `CARBONE_API_KEY` 且未指定私有化 `CARBONE_BASE_URL` 时抛 `RuntimeError` 并给出配置方法（命令行入口打印 `[运行失败] ...` 后以退出码 1 结束；REST 接口映射为 HTTP 503）。
- `verify_output` 兜底：carbone-mcp 在 Carbone 返回业务错误（如测试密钥不支持导出 docx）时不会标记 `is_error`，而是把 `{"success":false,"error":...}` 写进输出文件并提示已保存；节点按文件头魔数识别后抛 `RuntimeError`，避免把错误 JSON 当作文档返回。
- `_result_to_text()`：与 `mcp_server/llm_loop.py` 相同，把 `CallToolResult` 压成文本。
- `render_document` 返回 `is_error=True`（如 Key 无效、模板缺失）时，在 `Client` 上下文**之外**抛出 `RuntimeError`，避免 anyio 任务组把异常再包成 `ExceptionGroup`；`main()` 用 `_root_cause()` 解包后打印 `[运行失败] 类型: 原因` 并以退出码 1 结束。

---

## 3. 工单 JSON 示例（低空巡检工单）

完整文件见 [`src/work_order_carbone/order_sample.json`](../src/work_order_carbone/order_sample.json)：

```json
{
  "orderNo": "WO-DK-20261228-001",
  "title": "110kV 东郊线低空无人机巡检工单",
  "status": "已完成",
  "priority": "高",
  "issuedAt": "2026-12-28T08:30:00+08:00",
  "deadline": "2026-12-28T18:00:00+08:00",
  "department": "低空巡检作业中心",
  "customer": {
    "name": "国网东郊供电公司运维检修部",
    "contact": "陈志远",
    "phone": "138-0000-0000"
  },
  "site": {
    "name": "东郊线 12#—28# 杆塔段",
    "address": "福建省泉州市丰泽区东郊路沿线",
    "center": { "lng": 118.6757, "lat": 24.8741 },
    "riskLevel": "B（中风险）"
  },
  "flight": {
    "startAt": "2026-12-28T09:10:00+08:00",
    "endAt": "2026-12-28T09:52:00+08:00",
    "durationMin": 42,
    "distanceKm": 6.8,
    "maxAltitudeM": 85,
    "sorties": 3,
    "dataGB": 12.6
  },
  "aircraft": {
    "model": "M350 RTK",
    "sn": "1581F5FKD24A90012",
    "payload": "H20T 双光云台"
  },
  "crew": [
    { "name": "林翔", "role": "飞手", "licenseNo": "CAAC-FPV-2024-0813" },
    { "name": "周雨桐", "role": "安全员", "licenseNo": "CAAC-FPV-2024-0926" },
    { "name": "王嘉禾", "role": "数据处理员", "licenseNo": "无（地面保障）" }
  ],
  "tasks": [
    { "seq": 1, "waypoint": "12# 杆塔", "item": "绝缘子串可见光巡查", "result": "正常", "photos": 36, "remark": "绝缘子无破损、无放电痕迹" },
    { "seq": 2, "waypoint": "13#—15# 档距", "item": "导线与金具红外测温", "result": "正常", "photos": 42, "remark": "最高温度 41.2℃，无异常温升" },
    { "seq": 3, "waypoint": "16#—18# 通道", "item": "线路通道树障排查", "result": "发现缺陷", "photos": 28, "remark": "18# 杆塔附近桉树净空距离不足" },
    { "seq": 4, "waypoint": "19#—22# 杆塔", "item": "杆塔基础与拉线检查", "result": "正常", "photos": 45, "remark": "基础无沉降，拉线无松动" },
    { "seq": 5, "waypoint": "23#—28# 档距", "item": "防鸟装置与标识牌检查", "result": "发现缺陷", "photos": 33, "remark": "25# 杆塔防鸟刺缺失 1 组" },
    { "seq": 6, "waypoint": "全线", "item": "通道异物与施工点排查", "result": "正常", "photos": 30, "remark": "未发现违建、吊装等外破隐患" }
  ],
  "findings": [
    { "seq": 1, "level": "一般缺陷", "location": "18# 杆塔小号侧 15m 通道", "description": "桉树枝叶与导线净空距离约 2.1m，低于 3.0m 安全距离要求", "action": "建议 7 日内完成通道清理并复飞确认", "photos": 4 },
    { "seq": 2, "level": "一般缺陷", "location": "25# 杆塔横担", "description": "防鸟刺缺失 1 组，存在鸟类筑巢风险", "action": "建议下次停电检修窗口补齐防鸟刺", "photos": 3 }
  ],
  "summary": {
    "towerCount": 17,
    "photoCount": 214,
    "normalCount": 4,
    "defectCount": 2,
    "conclusion": "本段线路总体运行状态良好，共发现 2 处一般缺陷，无紧急缺陷，可按计划消缺。"
  },
  "preparedBy": "林翔",
  "reviewedBy": "周雨桐",
  "reportDate": "2026-12-28"
}
```

字段分组说明：

| 分组 | 字段 | 说明 |
|---|---|---|
| 工单抬头 | `orderNo` `title` `status` `priority` `issuedAt` `deadline` `department` | 编号、名称、状态、优先级、计划起止时间 |
| 客户/地点 | `customer.*` `site.*` | 下发单位、联系人、巡检区段、坐标与风险等级 |
| 机组/设备 | `crew[]` `aircraft.*` | 机组成员（姓名/角色/执照），机型、SN、载荷 |
| 巡检任务 | `tasks[]` | 逐项巡检明细：序号、点位、巡检项、结果、照片数、备注 |
| 缺陷记录 | `findings[]` | 缺陷等级、位置、描述、处置建议、照片数 |
| 飞行统计 | `flight.*` | 起止时间、时长、航程、最大高度、架次、原始数据量 |
| 汇总/签署 | `summary.*` `preparedBy` `reviewedBy` `reportDate` | 杆塔数、照片数、结论、编制/审核人、报表日期 |

> 另有由 `prepare_order` 节点在运行时注入的 `stats` 字段（**不在 JSON 文件里**）：
> `taskCount`（任务项数）、`defectTaskCount`（结果非“正常”的任务数）、`totalPhotos`（任务照片合计）、`findingCount`（缺陷条数）。

---

## 4. Word 模板占位符实例

模板文件 [`src/work_order_carbone/order_template.docx`](../src/work_order_carbone/order_template.docx) 用 Word 打开即可编辑，是标准 OOXML 文档。其内容骨架与占位符如下（**`{}` 内为 Carbone 标签，直接在 Word 里当普通文本输入**）：

```text
低空巡检工单报表
工单编号：{d.orderNo}　　状态：{d.status}　　优先级：{d.priority}

一、工单基本信息
  工单名称 | {d.title}
  下发单位 | {d.customer.name}
  联系人   | {d.customer.contact}（{d.customer.phone}）
  巡检区域 | {d.site.name}
  详细地址 | {d.site.address}
  风险等级 | {d.site.riskLevel}
  作业时间 | {d.issuedAt:formatD('YYYY-MM-DD HH:mm')} 至 {d.deadline:formatD('YYYY-MM-DD HH:mm')}
  执飞机型 | {d.aircraft.model}（SN：{d.aircraft.sn}），载荷：{d.aircraft.payload}

二、机组人员
  · {d.crew[i].name}　{d.crew[i].role}　执照/资质：{d.crew[i].licenseNo}
  · {d.crew[i+1].name}　{d.crew[i+1].role}　执照/资质：{d.crew[i+1].licenseNo}

三、巡检任务明细（共 {d.stats.taskCount} 项）
  | 序号 | 杆塔/点位 | 巡检项 | 结果 | 照片(张) | 备注 |
  | {d.tasks[i].seq} | {d.tasks[i].waypoint} | {d.tasks[i].item} | {d.tasks[i].result} | {d.tasks[i].photos} | {d.tasks[i].remark} |
  | {d.tasks[i+1].seq} |  |  |  |  |  |

四、缺陷与处置建议（共 {d.stats.findingCount} 处）
  | 序号 | 等级 | 位置 | 缺陷描述 | 处置建议 | 照片(张) |
  | {d.findings[i].seq} | {d.findings[i].level} | {d.findings[i].location} | {d.findings[i].description} | {d.findings[i].action} | {d.findings[i].photos} |
  | {d.findings[i+1].seq} |  |  |  |  |  |

五、飞行与数据统计
  飞行时间：{d.flight.startAt:formatD('YYYY-MM-DD HH:mm')} — {d.flight.endAt:formatD('HH:mm')}
  飞行架次：{d.flight.sorties} 次　飞行时长：{d.flight.durationMin} 分钟　
  航程：{d.flight.distanceKm} km　最大飞行高度：{d.flight.maxAltitudeM} m　原始数据：{d.flight.dataGB} GB
  巡检汇总：杆塔 {d.summary.towerCount} 基　照片 {d.summary.photoCount} 张　
  正常项 {d.summary.normalCount} 项　缺陷 {d.summary.defectCount} 项
  巡检结论：{d.summary.conclusion}

编制：{d.preparedBy}　　　　审核：{d.reviewedBy}　　　　报表日期：{d.reportDate}
```

### 4.1 占位符类型速查

| 类型 | 模板里的写法示例 | 渲染结果 |
|---|---|---|
| 普通字段 | `{d.orderNo}`、`{d.customer.name}` | `WO-DK-20261228-001`、`国网东郊供电公司运维检修部` |
| 嵌套字段 | `{d.site.riskLevel}`、`{d.summary.conclusion}` | 逐级取值 |
| 列表循环（首行） | `{d.tasks[i].waypoint}` | 按 `tasks` 数组逐项复制该行/该段落 |
| 列表循环（结束行） | `{d.tasks[i+1].seq}` | 标记循环终点，**整行渲染后被删除** |
| 日期格式化 | `{d.issuedAt:formatD('YYYY-MM-DD HH:mm')}` | `2026-12-28 08:30`（Day.js 格式串） |
| 运行时统计 | `{d.stats.taskCount}`、`{d.stats.findingCount}` | `6`、`2`（由 `prepare_order` 注入） |

### 4.2 循环写法规则（Word 表格 / 列表通用）

1. **首行写 `[i]`**：在要重复的行（或段落）里写 `{d.tasks[i].xxx}`。
2. **紧邻的下一行写 `[i+1]`**：任意一格写一个 `{d.tasks[i+1].seq}` 即可，其余格留空；这一行是“结束标记行”，渲染时会被删除，其格式不参与输出。
3. **表头不能写 `[i]`**：表头写普通文字即可；若想跨页重复表头，在 Word 里给表头行勾选「跨页时重复标题行」。
4. **列表循环**：连续两个项目符号/编号段落分别写 `[i]` 与 `[i+1]`（模板中“机组人员”就是这种写法）。
5. 每行生成内容是 `[i]` 行的副本（字体、边框、底纹、对齐都会保留），结束行之后的内容只打印一次。

### 4.3 在 Word 中编辑模板的注意事项

| 注意点 | 说明 |
|---|---|
| 只用英文半角花括号 | 写成 `{d.xxx}`，不要用中文全角 `｛｝`；本模板不是 Mustache/Jinja，不要写 `{{ }}` |
| 标签保持连续 | 一个标签尽量一次输入，不要给标签中间几个字单独设置字体/加粗，避免被 Word 拆成多个文本片段影响识别 |
| 不要用“内容控件/文本框”包标签 | 普通段落、表格单元格、列表项即可 |
| 文件格式 | 保存为 `.docx`；carbone-mcp 的 stdio 本地模式要传**绝对路径** |
| 改字段先改数据 | 模板里出现的 `{d.xxx}` 必须在数据里存在（空值显示为空，不存在会报错或留空，视版本而定） |
| 扩展常用语法 | 条件区块 `{d.summary.defectCount:ifGT(0):showBegin}` … `{d.summary.defectCount:showEnd}`、多行文本 `{d.xxx:convCRLF}`、数字/货币 `{d.xxx:formatN(2)}`、`{d.xxx:formatC}` |

---

## 5. 运行方式与配置

### 5.1 环境准备

```powershell
# 依赖：langgraph、mcp、python-dotenv 已在 pyproject.toml；Node.js >= 20.3 用于拉起 carbone-mcp
node --version              # 例：v24.9.0
uv sync                     # 已同步可跳过

# 方式一：复制 .env.example 为 .env，填 CARBONE_API_KEY（https://account.carbone.io 获取）
# 方式二：当前终端临时注入
$env:CARBONE_API_KEY = "your_api_key"
# 私有化 Carbone（免 Key）时改设地址：
# $env:CARBONE_BASE_URL = "https://carbone.your-company.com"
```

`.env` 中与本 demo 相关的变量：

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `CARBONE_API_KEY` | 连接 Carbone Cloud 时必填 | 无 | Carbone API Key；无套餐的测试密钥只能导出带水印 PDF |
| `CARBONE_BASE_URL` | 否 | `https://api.carbone.io` | 指向私有化 Carbone 实例时无需 API Key（`env` 会透传给 carbone-mcp 子进程） |

### 5.2 运行命令

```powershell
# 默认：用 order_sample.json + order_template.docx 导出 DOCX 到 output/低空巡检工单报表_WO-DK-20261228-001.docx
uv run python src/work_order_carbone/order_carbone.py

# 导出 PDF（carbone-mcp 渲染 docx 后通过 convertTo=pdf 转换）
uv run python src/work_order_carbone/order_carbone.py --format pdf

# 指定数据 / 模板 / 输出路径（输出后缀 .pdf 且未指定 --format 时自动按 pdf）
uv run python src/work_order_carbone/order_carbone.py --order my_order.json --template my_template.docx --output dist/工单报表.pdf

# 只连接 carbone-mcp 并列出可用工具，不执行渲染（验证环境连通性）
uv run python src/work_order_carbone/order_carbone.py --list-tools
```

首次运行 `npx -y carbone-mcp` 会从 npm 拉取 `carbone-mcp` 包（实测 2.6.1），可能多等几秒。

### 5.3 预期输出

```text
工单: D:\...\src\work_order_carbone\order_sample.json
模板: D:\...\src\work_order_carbone\order_template.docx
输出: D:\...\output\低空巡检工单报表_WO-DK-20261228-001.docx（格式 docx）

[准备工单] 任务 6 项（标记缺陷 2 项），照片合计 214 张，缺陷记录 2 条

[渲染报表] carbone-mcp 返回：Document saved to D:\...\output\低空巡检工单报表_WO-DK-20261228-001.docx (xxxx bytes, docx).

[校验输出] 文件已生成：D:\...\output\低空巡检工单报表_WO-DK-20261228-001.docx（xxxx 字节）
========================================
导出完成：D:\...\output\低空巡检工单报表_WO-DK-20261228-001.docx
```

导出的 Word 里：循环表格按 6 条任务 / 2 条缺陷展开，结束标记行消失；`{d.issuedAt:formatD(...)}` 显示为 `2026-12-28 08:30` 这类格式；所有占位符被数据替换。

### 5.4 REST 接口（供 Java 等外部程序调用）

核心渲染逻辑抽到 `src/work_order_carbone/order_report.py`，由 `src/work_order_carbone/order_report_api.py` 用 Starlette 暴露为 HTTP 接口：

```powershell
uv run order-report-api                              # 默认 http://127.0.0.1:8002
# 或 uv run python -m work_order_carbone.order_report_api
```

| 接口 | 说明 |
|---|---|
| `GET /health` | 健康检查：模板是否存在、Carbone 配置是否就绪（不回显 Key） |
| `POST /render-order` | 请求体 `{"order": {...}, "format": "docx" 或 "pdf"}`（`format` 可省略，默认 `docx`）；成功时响应体直接是文件二进制，`Content-Disposition: attachment; filename*=UTF-8''...` |

环境变量：`ORDER_API_HOST`（默认 `127.0.0.1`）、`ORDER_API_PORT`（默认 `8002`）、`ORDER_API_MAX_CONCURRENCY`（默认 `2`，每次渲染会拉起一个 npx 子进程，用信号量限流）。模板固定 `src/work_order_carbone/order_template.docx`，请求体不接受任意模板路径；输出写到临时目录并在响应后清理，响应里不暴露服务器路径。

响应状态码：`200` 文件二进制；`400` 请求体 / 工单字段 / 格式不合法；`502` Carbone 渲染失败（JSON `{error, hint}`）；`503` 未配置 Carbone 凭证。

Java（OkHttp）调用示例：

```java
String orderJson = Files.readString(Path.of("order.json"), StandardCharsets.UTF_8);
// 请求体：{"order": <order.json 内容>, "format": "pdf"}
String body = "{\"order\":" + orderJson + ",\"format\":\"pdf\"}";

OkHttpClient client = new OkHttpClient.Builder().readTimeout(180, TimeUnit.SECONDS).build();
Request request = new Request.Builder()
        .url("http://127.0.0.1:8002/render-order")
        .post(RequestBody.create(body, MediaType.parse("application/json; charset=utf-8")))
        .build();
try (Response response = client.newCall(request).execute()) {
    if (!response.isSuccessful()) throw new IOException("渲染失败：" + response.body().string());
    try (InputStream in = response.body().byteStream()) {
        Files.copy(in, Path.of("低空巡检工单报表.pdf"), StandardCopyOption.REPLACE_EXISTING);
    }
}
```

PowerShell 联调：

```powershell
$order = Get-Content -Raw -Encoding UTF8 src/work_order_carbone/order_sample.json
Invoke-WebRequest -Uri http://127.0.0.1:8002/render-order -Method Post `
    -ContentType "application/json; charset=utf-8" `
    -Body ([Text.Encoding]::UTF8.GetBytes('{"order":' + $order + ',"format":"pdf"}')) `
    -OutFile output/report.pdf
```

---

## 6. 验证记录

| 验证项 | 方法 | 结果 |
|---|---|---|
| 图编译与结构 | `build_graph().get_graph().draw_mermaid()` | 编译通过：`prepare_order → render_report → verify_output → END` |
| 统计派生 | 对 `order_sample.json` 调 `prepare_order` | `taskCount=6, defectTaskCount=2, totalPhotos=214, findingCount=2`，与样例一致 |
| 缺 Key 兜底 | 不设 `CARBONE_API_KEY` 直接运行 | 退出并提示 API Key 获取地址与两种配置方式 |
| MCP 连通与工具列表 | `CARBONE_API_KEY=dummy ... --list-tools` | 成功拉起 carbone-mcp 2.6.1（npx 自动下载），列出 13 个工具，含 `render_document` |
| 占位符与数据匹配 | 提取 `document.xml` 中的全部 `{d.…}` 标签与 JSON + `stats` 逐项比对 | 52 个占位符全部命中字段（循环标签对应 `crew` / `tasks` / `findings` 元素字段） |
| 模板文件有效性 | `zipfile` + `ElementTree` 解析 `order_template.docx` | OOXML 结构完整，段落/表格文本可正常读出 |
| 错误链路 | 用无效 Key 运行导出 | 依次打印 `[准备工单]` 后输出 `[运行失败] RuntimeError: carbone-mcp render_document 调用失败：Authentication failed (Carbone w120): Unauthorized, ...`，未产生残留文件 |
| REST 接口正向链路 | `uv run order-report-api` 后 `POST /render-order`（`format=pdf`，测试密钥） | 返回 200、`application/pdf`、163845 字节有效 PDF（`%PDF-1.7` 开头），`Content-Disposition` 含中文文件名 |
| REST 接口参数校验 | 非 JSON / 非对象 / 缺 `order` / 缺 `orderNo` / `format=html` | 均返回 400 与 `{"error": ...}` |
| REST 接口错误映射 | `format=docx`（测试密钥不支持导出 docx） | 返回 502 与 `{error, hint}`，`error` 携带 Carbone 原始错误 `w117`（`verify_output` 魔数校验拦下了被写入错误 JSON 的“伪 docx”） |

> 说明：`.env` 中是 Carbone 测试密钥。已实测可端到端导出带水印 PDF；测试密钥导出 docx 会被 Carbone 拒绝（`w117`），CLI 与 REST 接口都会明确报错而非返回错误内容。要导出无水印 Word/PDF 需在 `.env` 填入 Free 及以上套餐的 production key，或配置私有化 `CARBONE_BASE_URL`（免 Key）。

---

## 7. 已知限制与扩展建议

| 方向 | 现状 | 可扩展做法 |
|---|---|---|
| 仅单份导出 | 每次运行渲染 1 份工单 | 用 carbone-mcp 的 `batchSplitBy` + `async: true`/`webhookUrl` 做批量工单导出，或 LangGraph 循环节点逐份调用 |
| 无人工确认 | `prepare_order` 自动补 `stats` 后直接渲染 | 在 `render_report` 前用 `interrupt_before` 加人工确认，或先调 `inspect_template` 核对模板所需字段 |
| 模板固定 | 默认 `order_template.docx` | 接入 `upload_template` / `list_templates`，按 `--template-id` 用账号里已部署的模板版本渲染 |
| 仅 docx/pdf | `--format` 只开放 docx、pdf | carbone-mcp 的 `convertTo` 支持 30+ 格式（xlsx、html、png 等），按需扩展 choices |
| 导出结果校验简单 | 只检查文件存在与非空 | 可调用 `convert_document` 转 PNG 预览，或用 `read_timeout` 与字节数区间做更细校验 |
| 数据依赖人工准备 | 读取本地 JSON 文件 | 由上游工单系统/数据库查询结果组装成同结构 dict 后传入 `state["order"]` |
