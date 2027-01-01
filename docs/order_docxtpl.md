# 工单报表导出技术文档：LangGraph + docxtpl + matplotlib + 现场照片（order_docxtpl）

> 核心流程：[`src/docxtpl/order_docxtpl.py`](../src/docxtpl/order_docxtpl.py)（LangGraph 三节点 + matplotlib 图表 + 现场照片 + CLI 入口）
> REST 接口：[`src/docxtpl/order_docxtpl_api.py`](../src/docxtpl/order_docxtpl_api.py)（`POST /render-order`，供 Java 等外部程序调用）
> 工单 JSON 示例：[`src/docxtpl/order_sample.json`](../src/docxtpl/order_sample.json)
> Word 模板：[`src/docxtpl/order_template_docxtpl.docx`](../src/docxtpl/order_template_docxtpl.docx)
>
> 运行环境：Python 3.13.5 + uv；docxtpl 0.20.2 / python-docx 1.2.0 / Jinja2 3.1.6 / matplotlib 3.11.2 / Pillow 13.0.0 / LangGraph 1.3.6 / Starlette 1.10.0
> 导出 PDF 额外需要本机 LibreOffice（实测 `C:\Program Files\LibreOffice\program\soffice.exe`）
>
> 一句话概括：把一份低空巡检工单 JSON 交给 LangGraph 编排的三步流程，用 docxtpl 渲染 Jinja2 语法的 Word 模板，**并用 matplotlib 现场生成柱状图 / 饼图 / 双 Y 轴折线图内嵌进报表，再按 URL 或本地路径拉取现场照片排版到报表里**，导出可交付的 DOCX（可选 LibreOffice 转 PDF）。全程纯开源依赖，不需要 Node.js、Carbone 凭证或任何外部服务。

---

## 目录

1. [目标与需求](#1-目标与需求)
2. [总体设计](#2-总体设计)
3. [工单 JSON 与字段约定](#3-工单-json-与字段约定)
4. [Word 模板与占位符](#4-word-模板与占位符)
5. [图表与现场照片实现](#5-图表与现场照片实现)
6. [数据容错与错误映射](#6-数据容错与错误映射)
7. [运行方式与配置](#7-运行方式与配置)
8. [验证记录](#8-验证记录)
9. [已知限制与扩展建议](#9-已知限制与扩展建议)

---

## 1. 目标与需求

| 编号 | 需求 | 验收标准 |
|---|---|---|
| R1 | 纯开源依赖导出工单报表 | `docxtpl` 渲染 Word 模板即可产出 docx，不依赖 Node.js / Carbone API Key；对照方案见 [order_carbone](./order_carbone.md) |
| R2 | 体现 LangGraph 编排 | `StateGraph` + `TypedDict` State + 三节点（校验 → 渲染 → 校验落盘），CLI 用 `stream_mode="updates"` 逐步打印 |
| R3 | 报表含数据图表 | 在 Word 里插入**柱状图**（任务照片数）、**饼图**（正常/缺陷占比）、**折线图**（飞行高度与速度曲线），docx 与 pdf 两种输出都要带上 |
| R4 | 图表随数据自动出/关 | 某项图表所需数据缺失时该图自动跳过，不报错、不留 `None` 字样 |
| R5 | 开放给 Java 调用 | Starlette 暴露 `POST /render-order`，请求体 `{"order": {...}, "format": "docx"\|"pdf"}`，成功直接回文件二进制；接口约定与 carbone 方案一致 |
| R6 | 脏数据不导致服务崩溃 | 字段缺失/为 null/数字写成字符串 → 正常出报表；结构性错误 → 400 明确提示，不出现 500 |
| R7 | 现场照片随工单插入 | 工单 JSON 以 `sitePhotos` 传图（url + 图注 + 拍摄时间），报表新增「七、现场照片」两列图文排版；docx 与 pdf 都要带上照片 |
| R8 | 照片源不拖垮导出 | 单张照片拉不到只在对应位置降级为文字提示并计数，报表照常返回；本地路径受白名单约束，不能拿接口读任意文件 |

定位：教学型 demo + 可实际对接的导出服务。演示三件事——**docxtpl 模板渲染**、**matplotlib 生成图片并经 `InlineImage` 内嵌 Word**、**LangGraph 编排 + REST 落盘**。与 `joke_demo.py` 不同，本图节点不调用大模型。

---

## 2. 总体设计

### 2.1 流程图

```mermaid
graph TD
    START([START]) --> A["prepare_order<br/>① 校验工单 + 派生 stats + 归一上下文"]
    A --> B["render_report<br/>② matplotlib 出图 + 拉取现场照片 + docxtpl 渲染<br/>（pdf 时再调 LibreOffice 转换）"]
    B --> C["verify_output<br/>③ 校验文件存在、非空、文件头魔数正确"]
    C --> END([END])
```

| 节点 | 输入 state 字段 | 输出更新字段 | 说明 |
|---|---|---|---|
| `prepare_order` | `order` | `order`（含 `stats`、格式化日期）、`stats` | 校验 `orderNo`/`title` 必填、`tasks`/`findings` 为数组且元素是对象；派生 `taskCount`、`defectTaskCount`、`totalPhotos`、`findingCount`；`build_context()` 预格式化日期并把 `crew`/`tasks`/`findings` 归一为数组 |
| `render_report` | `order`、`template_path`、`output_path`、`output_format` | `render_message`、`photo_errors` | 先 `build_chart_images()` 生成 PNG，再 `build_photo_rows()` 拉取并压缩现场照片，两者都包成 `InlineImage` 挂进上下文，`document.render(context, jinja_env=RENDER_JINJA_ENV)`；`output_format=pdf` 时渲染到临时目录后用 LibreOffice 无头转换 |
| `verify_output` | `output_path`、`output_format` | `output_size` | 文件存在、非空，且文件头匹配（docx 为 `PK\x03\x04`，pdf 为 `%PDF`），否则抛错终止 |

### 2.2 状态定义

```python
class OrderState(TypedDict, total=False):
    order: dict            # 工单数据（prepare_order 补 stats、格式化日期后传给模板）
    stats: dict            # prepare_order 产出的统计字段
    template_path: str     # Word 模板路径
    output_path: str       # 导出文件保存路径
    output_format: str     # docx（默认）或 pdf
    render_message: str    # 渲染结果说明（含图表、照片张数）
    output_size: int       # 导出文件字节数
    photo_errors: list[str]  # 照片加载失败说明（报表照常导出，仅供日志与响应头）
```

### 2.3 图表注入时序

```mermaid
sequenceDiagram
    participant J as Java / CLI
    participant G as LangGraph
    participant P as order_docxtpl.py
    participant M as matplotlib
    participant L as LibreOffice

    J->>G: export_order_report(order, path, format)
    G->>P: prepare_order(state)
    P-->>G: order + stats
    G->>P: render_report(state)
    P->>M: Figure + FigureCanvasAgg → PNG bytes（3 次，缺数据则跳过）
    M-->>P: bytes
    P->>P: InlineImage(document, BytesIO(png), width=Mm(...))
    P->>P: build_photo_rows()：拉图 → Pillow 转正/限边 → InlineImage
    P->>P: document.render(context, jinja_env=RENDER_JINJA_ENV)
    alt output_format == pdf
        P->>L: soffice --headless --convert-to pdf（独立 UserInstallation 目录）
        L-->>P: PDF 移到 output_path
    end
    P-->>G: render_message「含图表 N 张，现场照片 M 张」
    G->>P: verify_output(state)
    P-->>G: output_size
    G-->>J: 文件落盘 / 接口回二进制
```

### 2.4 与 carbone 方案的取舍

| 维度 | docxtpl（本方案） | carbone-mcp（对照方案） |
|---|---|---|
| 依赖 | 纯 Python（docxtpl + matplotlib），无外部服务 | 需 Node.js ≥ 20.3 + Carbone 引擎（云端需 API Key） |
| 模板语法 | Jinja2：`{{ x }}`、`{%tr for %}` | Carbone：`{d.x}`、`[i]` / `[i+1]`、`:formatD` |
| 图表 | matplotlib 生成 **PNG 位图**内嵌 | Carbone 图表能力依赖模板/引擎，需另行准备 |
| 转 PDF | 本机 LibreOffice 无头模式 | Carbone 引擎 `convertTo=pdf` |
| 离线/私有化 | 完全离线可用 | 云版受套餐限制（测试 Key 不能导出 docx） |
| 图表可编辑性 | 位图，Word 内不可编辑数据 | 位图/由引擎决定 |

---

## 3. 工单 JSON 与字段约定

完整文件见 [`src/docxtpl/order_sample.json`](../src/docxtpl/order_sample.json)。

### 3.1 字段分组

| 分组 | 字段 | 用途 |
|---|---|---|
| 工单抬头 | `orderNo` **`title`** `status` `priority` `issuedAt` `deadline` `department` | 前两项**必填**；日期由 `prepare_order` 预格式化为 `YYYY-MM-DD HH:mm` |
| 客户/地点 | `customer.name` `customer.contact` `customer.phone` `site.name` `site.address` `site.riskLevel` | 基本信息表 |
| 飞行统计 | `flight.startAt` `flight.endAt` `flight.durationMin` `flight.distanceKm` `flight.maxAltitudeM` `flight.sorties` `flight.dataGB` | 第五节文本；`startAt/endAt` 会被格式化 |
| **飞行遥测** | `flight.telemetry[]`：`time` `altitudeM` `speedMs` | **驱动折线图**，需 ≥2 个有效点 |
| 机型 | `aircraft.model` `aircraft.sn` `aircraft.payload` | 基本信息表末行 |
| 机组 | `crew[]`：`name` `role` `licenseNo` | `{%p for %}` 段落循环 |
| 巡检任务 | `tasks[]`：`seq` `waypoint` `item` `result` `photos` `remark` | `{%tr for %}` 表格循环；**`photos` 驱动柱状图、`result` 驱动饼图** |
| 缺陷记录 | `findings[]`：`seq` `level` `location` `description` `action` `photos` | `{%tr for %}` 表格循环；`photos` 只是张数，不是图片 |
| **现场照片** | `sitePhotos[]`：`url` `caption` `takenAt`（也兼容直接写 url 字符串） | **驱动第七节照片排版**；`url` 支持 http(s) 与白名单内的本地路径 |
| 汇总/签署 | `summary.towerCount` `summary.photoCount` `summary.normalCount` `summary.defectCount` `summary.conclusion` `preparedBy` `reviewedBy` `reportDate` | 第五节与落款 |

### 3.2 运行时注入字段（不在 JSON 里）

`prepare_order` 会写入 `order["stats"]`，即使调用方传了同名值也会被覆盖重算：

| 字段 | 计算方式 |
|---|---|
| `stats.taskCount` | `len(tasks)` |
| `stats.defectTaskCount` | `tasks` 中 `result != "正常"` 的条数（**其他任何值都算缺陷**） |
| `stats.totalPhotos` | `sum(_to_int(task.photos))` |
| `stats.findingCount` | `len(findings)` |

渲染阶段（`render_report`）还会向上下文注入两组字段，它们**不写回 `order`、不进 state**：

| 字段 | 类型 | 来源 |
|---|---|---|
| `chartTaskPhotos` / `chartResultPie` / `chartFlightTelemetry` | `InlineImage` 或 `""` | matplotlib 生成的 PNG；数据不足时为 `""` |
| `photoRows` | `list[list[dict]]`，每行固定 2 个 `{img, caption, takenAt}` | `sitePhotos` 拉图压缩后的结果；无照片时为一行空单元格 |

### 3.3 最小可渲染示例（实测可出全部三张图）

```json
{
  "orderNo": "WO-MIN-001",
  "title": "最小可渲染工单",
  "tasks": [
    { "seq": 1, "waypoint": "1# 杆塔", "result": "正常", "photos": 20 },
    { "seq": 2, "waypoint": "2# 杆塔", "result": "发现缺陷", "photos": 35 }
  ],
  "flight": {
    "telemetry": [
      { "time": "10:00", "altitudeM": 60, "speedMs": 7.0 },
      { "time": "10:05", "altitudeM": 80, "speedMs": 8.4 }
    ]
  }
}
```

未提供的字段在报表中渲染为空白（见 [6. 数据容错](#6-数据容错与错误映射)）。

> 当前模板**未引用**的字段（可传但不显示，作为数据契约保留）：`department`、`site.center.lng/lat`、`stats.totalPhotos`。

### 3.4 完整样例的 `telemetry` 片段

```json
"telemetry": [
  { "time": "09:12", "altitudeM": 45, "speedMs": 6.2 },
  { "time": "09:16", "altitudeM": 78, "speedMs": 8.5 },
  { "time": "09:20", "altitudeM": 85, "speedMs": 9.1 },
  { "time": "09:24", "altitudeM": 70, "speedMs": 7.8 },
  { "time": "09:28", "altitudeM": 62, "speedMs": 6.9 },
  { "time": "09:32", "altitudeM": 80, "speedMs": 8.8 },
  { "time": "09:36", "altitudeM": 75, "speedMs": 7.4 },
  { "time": "09:40", "altitudeM": 68, "speedMs": 6.5 },
  { "time": "09:44", "altitudeM": 83, "speedMs": 8.9 },
  { "time": "09:48", "altitudeM": 55, "speedMs": 6.0 },
  { "time": "09:52", "altitudeM": 15, "speedMs": 3.2 }
]
```

采样时刻与 `flight.startAt/endAt`（09:10—09:52）、峰值高度与 `flight.maxAltitudeM=85` 保持一致，避免报表正文与图表互相矛盾。

### 3.5 现场照片字段 `sitePhotos`

完整写法（样例文件里就是这三张）：

```json
"sitePhotos": [
  {
    "url": "https://img.example.com/p/20240914014713.jpg",
    "caption": "18# 杆塔小号侧通道树障",
    "takenAt": "2026-12-28T09:24:00+08:00"
  },
  {
    "url": "D:\\document\\其他文档\\素材\\20240914014733.jpg",
    "caption": "25# 杆塔横担防鸟刺缺失",
    "takenAt": "2026-12-28T09:41:00+08:00"
  }
]
```

| 字段 | 必填 | 处理 |
|---|---|---|
| `url` | 是 | http(s) 直接下载（超时 15s、单张 ≤ 20MB、`Content-Type` 非 `image/*` 拒收）；其他写法当本地绝对路径，必须在 `DOCXTPL_PHOTO_ROOTS` 白名单目录内；`file://` 与其他协议直接拒绝 |
| `caption` | 否 | 图注，渲染在照片下方（9pt 居中灰字）；加载失败时被替为「照片加载失败：…」 |
| `takenAt` | 否 | 按 `YYYY-MM-DD HH:mm` 格式化后接在图注同一行（中间一个全角空格） |

写法上的约定：

- 元素可以只写 url 字符串：`"sitePhotos": ["https://.../a.jpg"]`，等价于 `{"url": "..."}`；
- `null`、数字、空 `url` 等脏元素静默丢弃（不计入失败数），不影响其余照片；
- 字段名是 `sitePhotos` 而不是 `photos`，因为 `tasks[].photos` / `findings[].photos` 已表示「照片张数」；
- 照片按顺序两两一行，奇数张时最后一个单元格留空；不限制张数，但每张照片会占行高，建议控制在 20 张内。

---

## 4. Word 模板与占位符

模板 [`order_template_docxtpl.docx`](../src/docxtpl/order_template_docxtpl.docx) 是标准 OOXML 文档（22 个正文段落 + 4 张表格），用 Word/WPS 打开即可编辑。内容骨架：

```text
低空巡检工单报表
工单编号：{{ orderNo }}　　状态：{{ status }}　　优先级：{{ priority }}

一、工单基本信息                     ← 8 行 × 2 列表格
  工单名称 | {{ title }}
  下发单位 | {{ customer.name }}
  联系人   | {{ customer.contact }}（{{ customer.phone }}）
  巡检区域 | {{ site.name }}
  详细地址 | {{ site.address }}
  风险等级 | {{ site.riskLevel }}
  作业时间 | {{ issuedAt }} 至 {{ deadline }}
  执飞机型 | {{ aircraft.model }}（SN：{{ aircraft.sn }}），载荷：{{ aircraft.payload }}

二、机组人员
{%p for person in crew %}
· {{ person.name }}　{{ person.role }}　执照/资质：{{ person.licenseNo }}
{%p endfor %}

三、巡检任务明细（共 {{ stats.taskCount }} 项）
  | 序号 | 杆塔/点位 | 巡检项 | 结果 | 照片(张) | 备注 |
{%tr for task in tasks %}
  | {{ task.seq }} | {{ task.waypoint }} | {{ task.item }} | {{ task.result }} | {{ task.photos }} | {{ task.remark }} |
{%tr endfor %}

四、缺陷与处置建议（共 {{ stats.findingCount }} 处）
  | 序号 | 等级 | 位置 | 缺陷描述 | 处置建议 | 照片(张) |
{%tr for finding in findings %}
  | {{ finding.seq }} | {{ finding.level }} | {{ finding.location }} | {{ finding.description }} | {{ finding.action }} | {{ finding.photos }} |
{%tr endfor %}

五、飞行与数据统计
  飞行时间：{{ flight.startAt }} — {{ flight.endAt }}
  飞行架次：{{ flight.sorties }} 次　飞行时长：{{ flight.durationMin }} 分钟　航程：{{ flight.distanceKm }} km　
  最大飞行高度：{{ flight.maxAltitudeM }} m　原始数据：{{ flight.dataGB }} GB
  巡检汇总：杆塔 {{ summary.towerCount }} 基　照片 {{ summary.photoCount }} 张　正常项 {{ summary.normalCount }} 项　缺陷 {{ summary.defectCount }} 项
  巡检结论：{{ summary.conclusion }}

六、数据图表                         ← 加粗 12pt 标题
{{ chartTaskPhotos }}               ← 居中段落，渲染为柱状图图片
{{ chartResultPie }}                ← 居中段落，渲染为饼图图片
{{ chartFlightTelemetry }}          ← 居中段落，渲染为折线图图片

七、现场照片                         ← 新增（加粗 12pt 标题）
{%tr for row in photoRows %}          ← 循环标签行（渲染后删除）
  单元格 1：{{ row[0].img }} ／ {{ row[0].caption }}　{{ row[0].takenAt }}
  单元格 2：{{ row[1].img }} ／ {{ row[1].caption }}　{{ row[1].takenAt }}
{%tr endfor %}                        ← 结束标签行（渲染后删除）
  ↑ 一个表格行两个单元格，每格内两个段落（上图下注），整体居中、无边框

编制：{{ preparedBy }}　　　　审核：{{ reviewedBy }}　　　　报表日期：{{ reportDate }}
```

### 4.1 占位符类型速查

| 类型 | 写法 | 渲染结果 |
|---|---|---|
| 普通/嵌套字段 | `{{ orderNo }}`、`{{ customer.name }}` | `WO-DK-20261228-001`、`国网东郊供电公司运维检修部` |
| 运行时统计 | `{{ stats.taskCount }}` | `6` |
| 段落级循环 | `{%p for person in crew %}` … `{%p endfor %}` | 中间段落按元素复制 N 次，标签段消失 |
| 表格行循环 | `{%tr for task in tasks %}` … `{%tr endfor %}` | 标签各占一行；数据行按元素复制并保留格式 |
| **图片占位符** | `{{ chartTaskPhotos }}` | 上下文里是 `InlineImage` 对象 → 替换为内嵌图片 run |
| **照片表格循环** | `{%tr for row in photoRows %}` + `{{ row[0].img }}` / `{{ row[0].caption }}` | 每行放两张照片；`photoRows` 的元素在 Python 侧已补齐为固定长度 2，模板里不需要判空 |

模板共引用 54 个标识符（含 3 个图表占位符、`photoRows` 与循环内的 `person.* / task.* / finding.* / row[N].*`）。

### 4.2 docxtpl 循环写法规则

1. **`{%tr %}` 必须独占一整行**：放在循环体的上一行和结束行，这两行渲染后自动删除。
2. **`{%p %}` 必须独占一整段**：段落级循环用 `for` / `endfor` 包住中间段落。
3. 表头行不要写循环标签；需要跨页重复表头时在 Word 里勾选「跨页时重复标题行」。
4. 条件块用 `{%if ... %}` / `{%p if ... %}` / `{%tr if ... %}`，规则同上。

### 4.3 编辑模板的注意事项

| 注意点 | 说明 |
|---|---|
| 标签写成一段连续文本 | 一个 `{{ }}` 尽量一次性输入，别给中间几个字单独设字体/加粗，被 Word 拆成多 run 会导致识别失败 |
| 图片占位符单独成段 | 段落对齐（居中）在占位符替换后仍然生效；图片宽度由代码 `CHART_WIDTHS` / `PHOTO_WIDTH` 控制，不在模板里调 |
| 照片表格的列数 | 第七节表格固定两列，行结构是「`{%tr for %}` 行 + 数据行 + `{%tr endfor %}` 行」；改成三列要同时改 `build_photo_rows()` 的分组大小，否则 `row[2]` 不存在 |
| 用英文半角括号 | `{{ }}` / `{% %}`，不要用全角 |
| 文件被占用 | 模板被 Word/WPS 打开时脚本无法覆盖保存（`PermissionError`）。用脚本批量改模板前先关闭编辑器，或先存成新文件再替换 |
| 目录名冲突 | `src/docxtpl` 与第三方库 `docxtpl` 同名，**该目录刻意不放 `__init__.py`**，否则会成为常规包遮蔽 site-packages 里的库；也因此不提供 `uv run xxx` 控制台脚本入口 |

---

## 5. 图表与现场照片实现

### 5.1 三张图的规格

| 图表 | 上下文 key | 数据来源 | 图型 | `figsize` | 插入宽度 | 跳过条件 |
|---|---|---|---|---|---|---|
| 各巡检任务照片数量 | `chartTaskPhotos` | `tasks[].photos`，x 轴 `tasks[].waypoint`（缺失回退「任务 N」） | 柱状图（柱顶标数值、横向网格线、隐藏上/右边框） | 7.2 × 3.0 | `Mm(155)` | `tasks` 为空 |
| 巡检结果占比 | `chartResultPie` | `stats.taskCount` / `stats.defectTaskCount` 派生正常数 | 饼图（`startangle=90`、`autopct` 一位小数、零值切片剔除） | 4.6 × 3.0 | `Mm(105)` | 正常数与缺陷数均为 0 |
| 飞行高度与速度曲线 | `chartFlightTelemetry` | `flight.telemetry[].time / altitudeM / speedMs` | 双 Y 轴折线图（高度蓝实线圆点、速度橙虚线方块、图例置于标题上方） | 7.2 × 3.0 | `Mm(155)` | 有效点少于 2 个 |

统一 `CHART_DPI = 200`（保证打印与转 PDF 清晰），`savefig(bbox_inches="tight", facecolor="white")`。

### 5.2 关键实现

**出图：只用 `Figure` + `FigureCanvasAgg`，绝不 import pyplot**

```python
def _figure_to_png(figure: Figure) -> bytes:
    """把 Figure 渲染成 PNG 字节。显式挂 FigureCanvasAgg，不依赖 pyplot（API 线程池并发调用安全）。"""
    FigureCanvasAgg(figure)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=CHART_DPI, bbox_inches="tight", facecolor="white")
    return buffer.getvalue()
```

**汇总：缺数据的图直接不产生 key**

```python
def build_chart_images(order: dict) -> dict[str, bytes]:
    charts: dict[str, bytes] = {}
    bar = build_task_photos_chart(order.get("tasks") or [])
    if bar:
        charts["chartTaskPhotos"] = bar
    pie = build_result_pie_chart(order.get("stats") or {})
    if pie:
        charts["chartResultPie"] = pie
    flight = order.get("flight")
    telemetry = flight.get("telemetry") if isinstance(flight, dict) else None
    curve = build_flight_telemetry_chart(telemetry if isinstance(telemetry, list) else [])
    if curve:
        charts["chartFlightTelemetry"] = curve
    return charts
```

**注入：必须在 `render_report` 里做**

```python
document = DocxTemplate(str(template_path))
context = dict(state["order"])
charts = build_chart_images(context)
# InlineImage 必须绑定 DocxTemplate 实例，所以图表图片只能在这里挂到上下文；无图时给空串避免渲染出 None
for key, width in CHART_WIDTHS.items():
    png = charts.get(key)
    context[key] = InlineImage(document, io.BytesIO(png), width=width) if png else ""
document.render(context, jinja_env=RENDER_JINJA_ENV)
```

### 5.3 四个必须知道的坑

| 坑 | 现象 | 本项目的处理 |
|---|---|---|
| `InlineImage` 依赖模板实例 | 在 `prepare_order` 里造 `InlineImage` 会拿不到 `DocxTemplate` | 数据派生放 `prepare_order`，**图片构造与挂载放 `render_report`** |
| pyplot 全局状态非线程安全 | REST 接口用 `asyncio.to_thread` 并发渲染时图会串/报错 | 全程 `Figure` + `FigureCanvasAgg`，不碰 `pyplot`；实测 4 线程 × 16 次出图稳定 |
| 中文渲染成方块 | 默认 DejaVu Sans 无中文字形 | 模块导入时 `_configure_matplotlib()` 从 `fontManager.ttflist` 里按 `Microsoft YaHei → SimHei → Noto Sans CJK SC → Source Han Sans SC → WenQuanYi Zen Hei → PingFang SC` 挑第一个可用的写入 `rcParams["font.sans-serif"]`，并关 `axes.unicode_minus` |
| 图片尺寸失控 | 不给 `width` 时按 96 DPI 换算，插图偏小 | `CHART_WIDTHS` 用 `docx.shared.Mm` 显式指定；A4 版心约 16 cm，故取 155 / 105 mm |

补充：`BytesIO` 每次新建（等价于 `seek(0)` 起点），且在 `document.save()` 之前保持有效，不要在渲染前 `close()`。

### 5.4 新增一张图的步骤

1. 写 `build_xxx_chart(...) -> bytes | None`，数据不足时返回 `None`；
2. 在 `build_chart_images()` 里按条件塞进 `charts["chartXxx"]`；
3. 在 `CHART_WIDTHS` 加一项 `"chartXxx": Mm(...)`（`render_report` 会遍历它自动注入，未命中的 key 自动补空串）；
4. 在模板里加一个居中段落 `{{ chartXxx }}`。

### 5.5 现场照片实现

**处理链**（全部在 `render_report` 阶段发生，因为 `InlineImage` 必须绑模板实例）：

```text
sitePhotos → _normalize_site_photos()   兼容字符串元素、去空 url、格式化 takenAt
           → _read_photo_bytes()         http(s) 下载 / 白名单校验后读本地文件
           → _prepare_photo_image()      EXIF 转正 + 限长边 + 统一转 JPEG
           → InlineImage(document, BytesIO, width=PHOTO_WIDTH)
           → build_photo_rows()          两两成行、补齐空单元格、收集失败说明
```

**拉图与白名单**（节选）：

```python
def _read_photo_bytes(url: str) -> bytes:
    if url.lower().startswith(("http://", "https://")):
        request = urllib.request.Request(url, headers={"User-Agent": "order-docxtpl/1.0"})
        with urllib.request.urlopen(request, timeout=PHOTO_TIMEOUT_SECONDS) as response:
            content_type = str(response.headers.get("Content-Type") or "").lower()
            data = response.read(PHOTO_MAX_BYTES + 1)
        if len(data) > PHOTO_MAX_BYTES:
            raise ValueError(f"照片超过 {PHOTO_MAX_BYTES // 1024 // 1024}MB 上限")
        if content_type and not content_type.startswith("image/"):
            raise ValueError(f"url 指向的不是图片（Content-Type={content_type}）")
        return data

    if url.lower().startswith("file:"):
        raise ValueError("不支持 file:// 协议，请直接给本地绝对路径")
    if "://" in url:
        raise ValueError("只支持 http(s) 地址或本地绝对路径")

    roots = photo_roots()
    if not roots:
        raise ValueError(f"本地照片需在 {PHOTO_ROOTS_ENV} 白名单内（当前未配置），或改用 http(s) 地址")
    path = Path(url).expanduser().resolve()
    # 先 resolve 再比较，避免用 .. 越出白名单目录
    allowed = [root.resolve() for root in roots if root.exists()]
    if not allowed or not any(path.is_relative_to(root) for root in allowed):
        raise ValueError(f"本地照片不在 {PHOTO_ROOTS_ENV} 白名单目录内")
    ...
```

为什么必须限白名单：`/render-order` 的请求体完全由调用方控制，一旦允许任意本地路径，接口就变成了一个「把服务器磁盘上的图片嵌进下载文档」的通道。因此默认只开 http(s)，本地路径要显式配目录。

**压缩与体积**：手机照片动辄 4000×3000，直接内嵌会把 docx 撑到几十 MB，也会拖慢 LibreOffice 转 PDF。`_prepare_photo_image()` 用 Pillow 做三件事：`ImageOps.exif_transpose()` 按 EXIF 转正（手机竖拍常见）、长边超 `PHOTO_MAX_EDGE=1600` 等比缩小、统一 `convert("RGB").save(JPEG, quality=85)`。实测样例里 1241×1214 的三张原图（约 190KB/张）转完约 110KB/张，整份报表 488KB。Pillow 解不了的数据（损坏、未知格式）原样透传，由 `InlineImage` 自己报错降级。

**排版参数**：

| 参数 | 值 | 说明 |
|---|---|---|
| `PHOTO_WIDTH` | `Mm(72)` | 单张照片宽；A4 版心约 160mm，两列各 80mm，留出单元格边距后刚好 |
| 表格列宽 | `Mm(80)` | 模板里写定；`tblCellMar` 左右各 120 twips 防照片贴边 |
| 图注 | 9pt、居中、`#595959` | 代码生成模板时写入，不是正文字号 |
| 分组 | 每行 2 张 | `build_photo_rows()` 切片，奇数张补空单元格 |

**失败降级**：`build_photo_rows()` 对每张照片单独 try/except，失败时把该格 `img` 置空、图注替为「照片加载失败：<url>」，并把 `类型: 原因` 追加到 `photo_errors`。报表照常导出，`render_message` 里报告失败张数，接口侧通过 `X-Photo-Failures` 响应头告知调用方。

**扩展照片布局的步骤**：

1. 改 `build_photo_rows()` 的切片长度（如 `range(0, len(cells), 3)`）与补齐循环的 `while len(row) < 3`；
2. 模板里加一列并补上 `{{ row[2].img }}` / `{{ row[2].caption }}`；
3. 同步调 `PHOTO_WIDTH`（三列建议 `Mm(48)` 左右），保证总宽不超版心。

---

## 6. 数据容错与错误映射

早期版本对字段完整性要求苛刻，实测暴露过两类问题，现已在代码层修掉。

| 场景 | 原表现 | 现在的处理 |
|---|---|---|
| 缺 `aircraft` 等对象，模板写 `{{ aircraft.model }}` | `UndefinedError: 'aircraft' is undefined` → 接口 502 | `RENDER_JINJA_ENV = Environment(undefined=ChainableUndefined)`，链式取值取不到时输出空串 |
| `tasks` / `findings` / `crew` 传 `null` | `'NoneType' object is not iterable`（`{%tr for %}` 迭代 None） | `build_context()` 把这三个字段统一归一为 `[]`（非数组即替换） |
| `photos: "abc"`、`altitudeM: "82"` 等字符串/脏值 | `ValueError` 中断统计与绘图 | `_to_int(value, default=0)`（`int(float(str(v)))`，失败回退 0），`stats` 与绘图共用 |
| `tasks` 里混入非对象元素（如字符串） | `AttributeError` 冒泡 → 接口 500 | `prepare_order` 逐元素校验，抛 `ValueError` → 接口 400 并指出 `tasks[N]` 下标 |
| 图表数据不足 | —— | 该图自动跳过，占位符渲染为空串；`render_message` 如实报告「含图表 N 张」 |
| `sitePhotos` 为 `null` / 写成字符串 / 元素是 `null`、数字、空 `url` | —— | `_normalize_site_photos()` 归一后丢弃，不计入失败数，其余照片照常插入 |
| 照片 url 拉不到（404 / 超时 / 非图片 / 越出白名单 / 超限大小） | —— | 该格降级为「照片加载失败：…」文字，报表照常 200 返回，失败数进 `photo_errors` 与 `X-Photo-Failures` |

### 6.1 接口状态码约定

| 状态码 | 触发条件 | 响应体 |
|---|---|---|
| `200` | 渲染成功 | **文件二进制**，`Content-Type` 为 docx/pdf 对应 MIME，`Content-Disposition: attachment; filename="report.docx"; filename*=UTF-8''低空巡检工单报表_<工单号>.docx`，另带 `X-Photo-Failures`（照片加载失败张数） |
| `400` | 请求体非 JSON / 非对象 / 缺 `order` / `format` 非法 / 工单必填缺失或结构不合法 | `{"error": "..."}` |
| `500` | 服务端模板文件不存在 | `{"error": "Word 模板不存在：..."}` |
| `502` | 渲染过程异常（含 `ExceptionGroup` 展平后的文本） | `{"error": "渲染失败：...", "hint": "..."}` |
| `503` | `format=pdf` 但 LibreOffice 不可用 | `{"error": "未找到 LibreOffice（soffice）...", "hint": "..."}` |

> 调用方务必按状态码分支处理：`200` 的响应体是二进制，**只有非 200 才是 JSON 文本**。用 `new String(body)` 接过 200 响应再写文件会真的损坏 docx。
>
> 照片拉不到**不会**变成非 200：文档仍然生成（对应位置是失败提示文字），只需读 `X-Photo-Failures` 头判断是否有照片缺失并记日志。

---

## 7. 运行方式与配置

### 7.1 环境准备

```powershell
uv sync                     # 依赖已在 pyproject.toml：docxtpl / matplotlib / jinja2 / pillow / langgraph / starlette / uvicorn
# 导出 PDF 才需要 LibreOffice：装好后自动探测 PATH 与常见安装目录，或显式指定
$env:SOFFICE_PATH = "C:\Program Files\LibreOffice\program\soffice.exe"
# 工单用本地路径传照片时，才需要配白名单目录（也可以写进 .env）
$env:DOCXTPL_PHOTO_ROOTS = "D:\document\其他文档\素材"
```

仅导出 docx **不需要任何外部服务**，也不需要 `.env` 里的任何 Key。自本次改动起 `order_docxtpl.py` 会调用 `load_dotenv()`，因此 `SOFFICE_PATH`、`DOCXTPL_PHOTO_ROOTS` 等既可以用进程环境变量，也可以直接写在项目根的 `.env` 里（与 `work_order_carbone` 等模块一致；进程环境变量优先，dotenv 不覆盖）。

### 7.2 命令行

```powershell
# 默认：order_sample.json + order_template_docxtpl.docx → output/低空巡检工单报表_<工单号>.docx
uv run python src/docxtpl/order_docxtpl.py

# 导出 PDF（LibreOffice 无头转换）
uv run python src/docxtpl/order_docxtpl.py --format pdf

# 指定数据 / 模板 / 输出（--output 后缀是 .pdf 且未给 --format 时自动按 pdf）
uv run python src/docxtpl/order_docxtpl.py --order my_order.json --template my_template.docx --output dist/report.pdf
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `--order` | `src/docxtpl/order_sample.json` | 工单 JSON 路径 |
| `--template` | `src/docxtpl/order_template_docxtpl.docx` | Word 模板路径 |
| `--output` | `output/低空巡检工单报表_<orderNo>.<format>` | 输出路径；同名文件已存在时由 `_unique_output_path()` 自动追加 `(1)`、`(2)`，不覆盖历史结果 |
| `--format` | `docx`（或取 `--output` 后缀） | 仅支持 `docx` / `pdf` |

预期输出：

```text
工单: D:\...\src\docxtpl\order_sample.json
模板: D:\...\src\docxtpl\order_template_docxtpl.docx
输出: D:\...\output\低空巡检工单报表_WO-DK-20261228-001.docx（格式 docx）

[准备工单] 任务 6 项（标记缺陷 2 项），照片合计 214 张，缺陷记录 2 条

[渲染报表] docxtpl 渲染完成（含图表 3 张），现场照片 3 张：order_template_docxtpl.docx → 低空巡检工单报表_WO-DK-20261228-001.docx

[校验输出] 文件已生成：D:\...\output\低空巡检工单报表_WO-DK-20261228-001.docx（488315 字节）
========================================
导出完成：D:\...\output\低空巡检工单报表_WO-DK-20261228-001.docx
```

照片拉不到时会在「[渲染报表]」后多一段警告，但不影响导出成功：

```text
[渲染报表] docxtpl 渲染完成（含图表 3 张），现场照片 1 张，2 张加载失败：…

[照片警告] 2 张现场照片未能插入：
  - D:\…\nope.jpg → FileNotFoundError: 照片文件不存在：D:\…\nope.jpg
  - ftp://1.2.3.4/a.jpg → ValueError: 只支持 http(s) 地址或本地绝对路径
```

### 7.3 REST 接口

```powershell
uv run python src/docxtpl/order_docxtpl_api.py     # 默认 http://127.0.0.1:8003
```

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `DOCXTPL_API_HOST` | `127.0.0.1` | 监听地址 |
| `DOCXTPL_API_PORT` | `8003` | 监听端口（carbone 方案是 8002，两者可并存） |
| `DOCXTPL_API_MAX_CONCURRENCY` | `2` | 同时渲染的最大请求数（绘图 + 拉照片 + 渲染 + 转 PDF 都是耗时操作，用 `asyncio.Semaphore` 限流） |
| `DOCXTPL_PHOTO_ROOTS` | 未配置 | 工单 `sitePhotos` 允许读取的**本地**目录白名单，多个用分号/逗号分隔；不配则照片只收 http(s) |
| `SOFFICE_PATH` | 自动探测 | LibreOffice 可执行文件；`format=pdf` 时用 |

| 接口 | 说明 |
|---|---|
| `GET /health` | 返回 `engine=docxtpl`、模板路径与 `template_exists`、`soffice_path` 与 `soffice_available`、`supported_formats`、`photo_roots`（本地照片白名单，为空表示只收 http(s)）；探测失败不回 500 |
| `POST /render-order` | 请求体 `{"order": {...}, "format": "docx"\|"pdf"}`；成功回文件二进制 + `X-Photo-Failures` 头。模板固定，不接受请求体指定模板路径；输出写临时目录，响应后清理，不暴露服务器路径 |

Java（JDK 11 `HttpClient`）调用：

```java
HttpResponse<byte[]> resp = client.send(
        HttpRequest.newBuilder()
                .uri(URI.create("http://127.0.0.1:8003/render-order"))
                .header("Content-Type", "application/json; charset=utf-8")
                .timeout(Duration.ofMinutes(3))
                .POST(HttpRequest.BodyPublishers.ofString(body, StandardCharsets.UTF_8))
                .build(),
        HttpResponse.BodyHandlers.ofByteArray());     // 必须是 byte[]，不要 String

if (resp.statusCode() == 200) {
    Files.write(Path.of("低空巡检工单报表.docx"), resp.body());
    resp.firstHeader("X-Photo-Failures")     // 可选：不为 "0" 说明有现场照片没插进去
            .filter(v -> !"0".equals(v))
            .ifPresent(v -> log.warn("{} 张现场照片加载失败", v));
} else {
    throw new IllegalStateException(new String(resp.body(), StandardCharsets.UTF_8)); // 此处才是 JSON 错误
}
```

PowerShell 联调：

```powershell
$order = Get-Content -Raw -Encoding UTF8 src/docxtpl/order_sample.json
$body  = '{"order":' + $order + ',"format":"docx"}'
Invoke-WebRequest -Uri http://127.0.0.1:8003/render-order -Method Post `
    -ContentType "application/json; charset=utf-8" `
    -Body ([Text.Encoding]::UTF8.GetBytes($body)) `
    -OutFile output/from_api.docx
```

### 7.4 在接口调试工具里为什么显示「乱码」

Apifox / Postman 的 Body 面板会把 `200` 的二进制响应按 UTF-8 文本渲染，于是看到 `PK` 开头、夹着 `[Content_Types].xml`、`_rels/.rels`、`word/media/image1.png`（带现场照片时还会有 `word/media/image4.jpg`）的方块字，并提示 “This document contains many invisible unicode characters”。**这是正常现象，文件本身完好。**正确看法：

- 点响应区的**下载/另存**按钮存成 `.docx` 打开；
- 关闭工具的「校验响应」（它默认期望 JSON，会报「返回的数据格式应当是 JSON」）；
- 在接口文档里把响应 Body 类型标为 **Binary**；
- 或用上面的 `Invoke-WebRequest -OutFile` / `curl.exe -o` 直接落盘。

---

## 8. 验证记录

| 验证项 | 方法 | 结果 |
|---|---|---|
| 图编译与结构 | `build_graph()` | 编译通过：`prepare_order → render_report → verify_output → END` |
| 统计派生 | 对 `order_sample.json` 调 `prepare_order` | `taskCount=6, defectTaskCount=2, totalPhotos=214, findingCount=2` |
| 三图生成 | `build_chart_images(prepared)` | `['chartTaskPhotos', 'chartResultPie', 'chartFlightTelemetry']` |
| 图片内嵌 | 解压导出 docx 查 `word/media/` | 图表 `image1.png`(52403B) / `image2.png`(26328B) / `image3.png`(96265B)，照片 `image4.jpg`(109484B) / `image5.jpg`(112456B) / `image6.jpg`(108161B)，共 6 张 |
| 中文渲染 | 提取 PNG 目视检查 | 标题、坐标轴、图例中文正常，无方块字（命中 Microsoft YaHei） |
| 图例排版 | 目视检查折线图 | 图例置于标题上方，与曲线、标题均无重叠 |
| CLI 导出 docx | `python src/docxtpl/order_docxtpl.py`（只靠 `.env` 里的 `DOCXTPL_PHOTO_ROOTS`） | 488315 字节，`render_message` 含「图表 3 张，现场照片 3 张」，`verify_output` 通过 |
| CLI 导出 pdf | `--format pdf` | 含照片 636927 字节 / 无照片 398284 字节，`%PDF` 头校验通过；图片对象从 6 个增加到 9 个（3 张照片） |
| 照片尺寸 | `python-docx` 读 `inline_shapes` | 三张照片 72.0×70.4 / 69.8 / 70.9 mm，未超出 160mm 版心 |
| 照片两列排版 | 读导出文档最后一张表 | 3 张照片 → 2 个数据行，第二行右单元格为空；图注与拍摄时间同行显示 |
| http 取图 | 本地起 `http.server` 指向素材目录，url 传 `http://127.0.0.1:8765/*.jpg` | 3 张全部内嵌，`X-Photo-Failures=0` |
| 混排与格式归一 | 外网 PNG + 本地 JPG 混传 | 两张都成功，PNG 被统一重编码为 JPEG 存入 media |
| 白名单未配置 | 不配 `DOCXTPL_PHOTO_ROOTS` 传本地路径 | 200，照片 0 张，失败 1，原因「本地照片需在 DOCXTPL_PHOTO_ROOTS 白名单内（当前未配置）」 |
| 白名单越界 | 传 `C:\Windows\System32\drivers\etc\hosts` | 200，失败 1，原因「不在白名单目录内」 |
| `..` 路径穿越 | `<白名单目录>\..\..\..\Windows\System32\config\SAM` | 200，失败 1（resolve 后再比较，未能跳出白名单） |
| 协议拦截 | `file:///C:/x.jpg`、`ftp://1.2.3.4/a.jpg` | 200，各自失败并给出明确原因（不读本地文件、不走 ftp） |
| 照片脏元素 | `sitePhotos: [null, 123, {}, {"url": "   "}, 有效图]` | 200，照片 1 张、失败 0（脏元素静默丢弃） |
| 照片缺失降级 | `sitePhotos: []` / 不传该字段 | 200，照片表渲染为一行空单元格（避免零行表格），无 `{{` 残留 |
| 部分失败不阻断 | 1 好图 + 2 坏 url | 200，`word/media/` 含图表 3 + 照片 1，`X-Photo-Failures=2` |
| 图表降级 | 删除 `flight.telemetry` 后渲染 | 仅出 2 张图，无报错、无空占位残留 |
| 空数据降级 | 只有 `orderNo` + `title` 的工单 | 200，0 张图；正文无 `{{`、无 `None` 字样 |
| 缺对象容错 | 不传 `aircraft` / `customer` / `site` / `summary` / `crew` / `findings` | 200 + 3 张图（修复前为 `UndefinedError: 'aircraft' is undefined`） |
| null 列表容错 | `"findings": null` | 200（修复前为 `'NoneType' object is not iterable`） |
| 脏数值容错 | `photos: "abc"`、`altitudeM: "82"`、`speedMs: "7.5"`、`aircraft: null` | 200 + 3 张图 |
| 结构错误拦截 | `tasks: ["not-a-dict"]` | 400 `工单数据不合法：工单 JSON 的 tasks[1] 必须是对象`（修复前 500） |
| 必填校验 | 缺 `orderNo` | 400 `工单数据不合法：工单 JSON 缺少必填字段：orderNo` |
| REST 端到端 | Starlette `TestClient` `POST /render-order` | 200，`Content-Type` 为 docx MIME，`Content-Disposition` 含 RFC 5987 中文文件名，`word/media/` 6 张，`X-Photo-Failures` 正常返回 |
| 真实 HTTP 服务 | 对运行中的 `127.0.0.1:8003` 发请求 | 200，`PK\x03\x04` 开头，zip 9 条目，python-docx 可解析出 22 段落 / 4 表格 |
| 线程安全 | `ThreadPoolExecutor(max_workers=4)` 并发 16 次出图 | 结果恒为 3 张，无异常 |
| 并发限流 | `DOCXTPL_API_MAX_CONCURRENCY=2` 信号量 + `asyncio.to_thread` | 同步阻塞的渲染/LibreOffice 调用不卡事件循环 |

---

## 9. 已知限制与扩展建议

| 方向 | 现状 | 可扩展做法 |
|---|---|---|
| 图表是位图 | `InlineImage` 插入 PNG，Word 内不可「编辑数据」，放大到很大会糊 | 需要可编辑原生图表时，走 OOXML chart part 方案：向 docx 追加 `word/charts/chart1.xml` + 内嵌 xlsx 并维护 rels（成本高，且 LibreOffice 转 PDF 兼容性不如位图稳定）；或提高 `CHART_DPI`、加大 `figsize` |
| 图表类型固定三张 | 柱状图 / 饼图 / 双轴折线图 | 按 [5.4](#54-新增一张图的步骤) 四步扩展：缺陷等级分布堆叠柱、按 `findings[].photos` 的条形图、多工单趋势对比图等 |
| 照片固定两列 | `sitePhotos` 按每行 2 张排版 | 按 [5.5](#55-现场照片实现) 末尾步骤改分组与模板列数；或按宽度自适应（读图片宽高比决定每行张数） |
| 字体依赖系统 | 靠运行时探测系统中文字体 | 部署到精简容器镜像时把字体（如 `Noto Sans CJK SC`）打进镜像，或用 `font_manager.fontManager.addfont("path/to/font.ttf")` 显式注册随包字体 |
| PDF 依赖 LibreOffice | 未安装时 `format=pdf` 返回 503 | 容器内 `apt-get install libreoffice`；或改用 `docx2pdf`（需 Word）/ `weasyprint`（HTML 路线，需重做模板） |
| 模板固定 | 接口不接受请求体指定模板 | 增加模板白名单目录 + `templateId` 参数，并缓存已编译模板 |
| 照片串行同步拉取 | `_read_photo_bytes()` 用 `urllib` 同步下载，一张一张来，20 张慢图会明显拉长响应 | 用 `ThreadPoolExecutor` 并发拉图（注意每张单独超时），或改用 `httpx.AsyncClient` 把拉图放到事件循环里；并为整个请求设总超时预算 |
| 照片无缓存/去重 | 同一 url 在一次渲染里重复出现就重复下载 | 加进程内 LRU（键为 url + ETag）或落盘缓存；内网图床建议同时校验 `Content-Length` |
| http(s) 仍有 SSRF 面 | 白名单只管本地路径，url 可指向内网地址 | 生产环境加域名白名单，或解析 IP 后拒绝私网/回环段；必要时走统一的图片代理网关 |
| 照片失败可见性有限 | 接口只给 `X-Photo-Failures` 计数，具体原因在服务端日志/CLI | 需要时可新增 `X-Photo-Failure-Reasons`（截断后的前几条）或将失败清单写进报表页脚 |
| 无 base64 返回模式 | 200 恒为二进制，调试工具不便预览 | 可加可选 `"asBase64": true` 返回 `{"fileName","content"}`（Java 对接不建议，额外内存与体积） |
| 静默留白 | 字段名拼错也会渲染成空白而非报错 | 需要严格模式时，把 `RENDER_JINJA_ENV` 换回 `StrictUndefined`，或在 `prepare_order` 里比对模板引用变量清单做前置校验 |
| 单份导出 | 一次请求渲染一份 | 批量场景在 LangGraph 外加循环，或新增 `POST /render-orders` 返回 zip |
| 数据源 | 读本地 JSON / 接口请求体 | 由上游工单系统、数据库查询结果组装成同结构 dict 后传入 `state["order"]` |

---

## 附：与 carbone 方案的对接差异

| 项 | carbone（order-report-api） | docxtpl（本方案） |
|---|---|---|
| 默认端口 | `8002` | `8003` |
| 请求体 | `{"order": {...}, "format": "docx"\|"pdf"}` | **完全相同** |
| 成功响应 | 文件二进制 + `Content-Disposition` | **完全相同** |
| 失败响应 | `{"error", "hint"}` | **完全相同** |
| 外部依赖 | Node.js + Carbone 引擎（+ API Key） | 无（PDF 需 LibreOffice） |
| 图表 | 依赖模板/引擎 | matplotlib 生成并内嵌 |
| 现场照片 | 需把图片一并交给 Carbone，模板里处理 | `sitePhotos` 传 http(s)/白名单本地路径，自动压缩、转正、两列图文排版 |

Java 侧只需替换端口/地址即可在两套引擎之间切换，便于按环境（是否有外网、是否有 Carbone 套餐）择优部署。
