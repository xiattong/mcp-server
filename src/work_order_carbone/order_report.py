"""工单报表导出核心逻辑：LangGraph 编排 + carbone-mcp 渲染 Word 模板。

图的流程：校验工单数据并补充统计 → 调 carbone-mcp 把数据填进 Word 模板 → 校验导出文件已落盘。

调用方：
    - work_order_carbone/order_report_api.py   REST 接口（POST /render-order），给 Java 等外部程序调用
    - work_order_carbone/order_carbone.py      命令行示例（argparse 入口 + 过程打印）

和 joke_demo 不同，这里的节点都不调用大模型：
    State         —— 图里流转的状态（工单数据、模板路径、输出路径、渲染结果等）
    Node          —— 三个普通函数：prepare_order / render_report / verify_output
    Edge          —— 固定流转顺序，LangGraph 负责把每一步串起来
真正的文档渲染交给 carbone-mcp（官方 Carbone MCP 服务，本地通过 npx 以 stdio 方式拉起），
调用其 render_document 工具完成「模板 + JSON 数据 → Word/PDF」。

模板占位符速览（Carbone 语法）：
    {d.orderNo}                                普通字段
    {d.tasks[i].waypoint}                      循环首行（表格里写在第 1 行）
    {d.tasks[i+1].seq}                         循环结束行（整行会被删除，只需任意一格写一个）
    {d.issuedAt:formatD('YYYY-MM-DD HH:mm')}   日期格式化（Day.js 格式串）
    {d.stats.taskCount}                        由 prepare_order 节点计算后注入的统计字段
"""

import copy
import json
import os
from pathlib import Path
from typing import TypedDict

from dotenv import load_dotenv
from langgraph.graph import END, START, StateGraph
from mcp import Client, StdioServerParameters

# 读取项目根目录的 .env；真实环境变量优先级更高（与 mcp_server/llm_loop.py 一致）
load_dotenv()

CARBONE_API_KEY = os.getenv("CARBONE_API_KEY")
CARBONE_BASE_URL = os.getenv("CARBONE_BASE_URL")
CARBONE_CLOUD_URL = "https://api.carbone.io"

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parents[1]
# 模板与示例数据都在本包目录下，随 work_order_carbone 包一起打包
DEFAULT_TEMPLATE_FILE = BASE_DIR / "order_template.docx"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"

SUPPORTED_FORMATS = ("docx", "pdf")
# 导出文件头魔数：docx 是 zip 包，PDF 以 %PDF 开头
MAGIC_PREFIXES = {
    "docx": b"PK\x03\x04",
    "pdf": b"%PDF",
}
# Carbone Cloud 同步渲染上限 60 秒，读超时留足余量；首次 npx 下载包也需要时间
READ_TIMEOUT_SECONDS = 120


class OrderState(TypedDict, total=False):
    """在节点之间流转的状态。"""

    order: dict  # 工单数据（prepare_order 校验并补上 stats 后传给模板）
    stats: dict  # prepare_order 产出的统计字段
    template_path: str  # Word 模板路径（carbone-mcp 要求绝对路径）
    output_path: str  # 导出文件保存路径
    output_format: str  # 导出格式：docx（默认）或 pdf
    render_message: str  # carbone-mcp 返回的文本
    output_size: int  # verify_output 校验到的文件字节数


def check_credentials() -> None:
    """carbone-mcp 以 stdio 连 Carbone Cloud 时必须带 CARBONE_API_KEY；私有化实例可免。

    缺凭证时抛 RuntimeError：CLI 入口转成 SystemExit，REST 接口映射为 503。
    """
    base_url = (CARBONE_BASE_URL or CARBONE_CLOUD_URL).rstrip("/")
    if not CARBONE_API_KEY and base_url == CARBONE_CLOUD_URL:
        raise RuntimeError(
            "未检测到 CARBONE_API_KEY（carbone-mcp 连接 Carbone Cloud 必需）。\n"
            "先获取 Key：https://account.carbone.io  ，然后二选一配置：\n"
            '    PowerShell:  $env:CARBONE_API_KEY = "your_api_key"\n'
            "    或在项目根目录 .env 中写入 CARBONE_API_KEY=your_api_key\n"
            "若使用私有化 Carbone 服务，配置 CARBONE_BASE_URL 后无需 API Key。"
        )


def build_server_params() -> StdioServerParameters:
    """构造 carbone-mcp 子进程启动参数：npx 拉起本地包，环境变量透传 Carbone 配置。"""
    env: dict[str, str] = {}
    if CARBONE_API_KEY:
        # 不把 Key 打进日志；环境变量由 mcp SDK 与系统环境合并后传给子进程
        env["CARBONE_API_KEY"] = CARBONE_API_KEY
    if CARBONE_BASE_URL:
        env["CARBONE_BASE_URL"] = CARBONE_BASE_URL
    return StdioServerParameters(
        command="npx",
        args=["-y", "carbone-mcp"],
        env=env,
    )


def _result_to_text(result) -> str:
    """把 CallToolResult 压成文本，与 mcp_server/llm_loop.py 的处理方式一致。"""
    if getattr(result, "structured_content", None) is not None:
        return json.dumps(result.structured_content, ensure_ascii=False)
    return "".join(getattr(block, "text", repr(block)) for block in result.content)


def prepare_order(state: OrderState) -> dict:
    """节点 1：校验工单 JSON 必填项，并从任务明细派生统计字段（模板里用 {d.stats.xxx} 读取）。"""
    order = copy.deepcopy(state["order"])
    for key in ("orderNo", "title"):
        if not str(order.get(key) or "").strip():
            raise ValueError(f"工单 JSON 缺少必填字段：{key}")

    tasks = order.get("tasks") or []
    findings = order.get("findings") or []
    if not isinstance(tasks, list):
        raise ValueError("工单 JSON 的 tasks 必须是数组")
    if not isinstance(findings, list):
        raise ValueError("工单 JSON 的 findings 必须是数组")

    stats = {
        "taskCount": len(tasks),
        "defectTaskCount": sum(1 for task in tasks if task.get("result") != "正常"),
        "totalPhotos": sum(int(task.get("photos") or 0) for task in tasks),
        "findingCount": len(findings),
    }
    # 统计字段写回数据，模板里可直接用 {d.stats.taskCount} 等占位符
    order["stats"] = stats
    return {"order": order, "stats": stats}


async def _render_with_carbone(
    order: dict,
    template_path: str,
    output_path: str,
    output_format: str,
) -> str:
    """启动 carbone-mcp 并调用 render_document：模板 + JSON 数据 → 本地文件。"""
    template_abs = Path(template_path).resolve()
    if not template_abs.is_file():
        raise FileNotFoundError(f"Word 模板不存在：{template_abs}")
    output_abs = Path(output_path).resolve()
    output_abs.parent.mkdir(parents=True, exist_ok=True)

    arguments: dict = {
        # stdio 本地模式支持绝对路径；只写文件名会被当成 base64 内容
        "template": str(template_abs),
        "data": order,
        # outputPath 仅在本地 stdio 模式有效：把生成的文件保存到指定路径
        "outputPath": str(output_abs),
        "reportName": f"低空巡检工单报表_{order.get('orderNo', 'report')}",
        # lang 影响 :formatD 的本地化与数字格式；timezone 影响日期时区
        "lang": "zh-cn",
        "timezone": "Asia/Shanghai",
    }
    template_ext = template_abs.suffix.lstrip(".").lower()
    if output_format != template_ext:
        # 模板是 docx 时要导出 PDF，通过 convertTo 让 Carbone 渲染后转换格式
        arguments["convertTo"] = output_format

    error_text = ""
    async with Client(build_server_params(), read_timeout_seconds=READ_TIMEOUT_SECONDS) as client:
        result = await client.call_tool("render_document", arguments)
        text = _result_to_text(result)
        if getattr(result, "is_error", False):
            error_text = text
    # 在 Client 上下文之外再抛错：任务组内抛异常会被 anyio 再包一层 ExceptionGroup
    if error_text:
        raise RuntimeError(f"carbone-mcp render_document 调用失败：{error_text}")
    return text


async def render_report(state: OrderState) -> dict:
    """节点 2：通过 carbone-mcp 渲染工单报表。"""
    message = await _render_with_carbone(
        state["order"],
        state["template_path"],
        state["output_path"],
        state.get("output_format", "docx"),
    )
    return {"render_message": message}


def verify_output(state: OrderState) -> dict:
    """节点 3：确认导出文件已生成、非空，且内容确实是目标格式。

    carbone-mcp 在 Carbone 返回业务错误（如测试密钥不支持导出 docx）时不会标记 is_error，
    而是把 {"success":false,"error":...} 直接写进输出文件并提示已保存，这里按文件头兜底识别。
    """
    path = Path(state["output_path"])
    if not path.is_file():
        raise FileNotFoundError(f"渲染已返回但未找到导出文件：{path}")
    size = path.stat().st_size
    if size == 0:
        raise ValueError(f"导出文件为空：{path}")

    output_format = state.get("output_format", "docx")
    prefix = MAGIC_PREFIXES.get(output_format)
    if prefix:
        head = path.read_bytes()[:512]
        if not head.startswith(prefix):
            detail = head.decode("utf-8", errors="replace")
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                payload = None
            if isinstance(payload, dict) and payload.get("error"):
                detail = str(payload["error"])
                if payload.get("code"):
                    detail += f"（code={payload['code']}）"
            raise RuntimeError(f"carbone 渲染失败，导出文件不是有效的 {output_format}：{detail}")
    return {"output_size": size}


def build_graph():
    """组装流程图并编译成可执行对象。"""
    graph = StateGraph(OrderState)
    graph.add_node("prepare_order", prepare_order)
    graph.add_node("render_report", render_report)
    graph.add_node("verify_output", verify_output)

    graph.add_edge(START, "prepare_order")
    graph.add_edge("prepare_order", "render_report")
    graph.add_edge("render_report", "verify_output")
    graph.add_edge("verify_output", END)
    return graph.compile()


async def export_order_report(
    order: dict,
    output_path: str | Path,
    *,
    template_path: str | Path = DEFAULT_TEMPLATE_FILE,
    output_format: str = "docx",
) -> OrderState:
    """执行完整流程图（校验 → 渲染 → 校验落盘），返回最终状态（含 output_path / output_size / stats）。

    供 REST 接口等调用方复用；CLI 入口用 astream 只是为了逐步打印过程。
    """
    check_credentials()
    if output_format not in SUPPORTED_FORMATS:
        raise ValueError(f"不支持的导出格式：{output_format}（可选 {' / '.join(SUPPORTED_FORMATS)}）")
    app = build_graph()
    state: OrderState = {
        "order": order,
        "template_path": str(template_path),
        "output_path": str(output_path),
        "output_format": output_format,
    }
    return await app.ainvoke(state)
