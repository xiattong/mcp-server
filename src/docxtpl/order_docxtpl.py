"""工单报表导出（docxtpl 方案）：python-docx-template 渲染 Word 模板，可选 LibreOffice 转 PDF。

与 work_order_carbone（LangGraph + carbone-mcp）对应，本模块用纯开源依赖实现同样的导出流程：
    prepare_order  校验工单 JSON 必填项，派生统计字段并预格式化日期
    render_report  docxtpl 按 Jinja2 语法渲染 Word 模板；导出 pdf 时再调 LibreOffice 无头转换
    verify_output  校验导出文件已生成、非空且文件头符合目标格式

模板占位符（Jinja2 语法，见本目录 order_template_docxtpl.docx）：
    {{ orderNo }}                        普通字段（点号访问嵌套对象，如 {{ customer.name }}）
    {%tr for task in tasks %}            表格整行循环（标签行 + 数据行 + {%tr endfor %} 行）
    {%p for person in crew %}            段落级循环（标签单独成段，{%p endfor %} 结束）
    {{ stats.taskCount }}                由 prepare_order 计算后注入的统计字段

运行（PowerShell）：
    uv run python src/docxtpl/order_docxtpl.py
    uv run python src/docxtpl/order_docxtpl.py --format pdf
    uv run python src/docxtpl/order_docxtpl.py --order order_sample.json --output output/report.docx

导出 PDF 需要本机安装 LibreOffice（soffice 在 PATH 中，或用环境变量 SOFFICE_PATH 指定）；
仅导出 docx 不需要任何外部服务，也不需要 Node.js / Carbone 凭证。

注意：本目录刻意不放 __init__.py。目录名与第三方库 docxtpl 同名，若作为常规包会被项目的 src
路径优先导入而遮蔽 site-packages 里的 docxtpl；保持为普通目录时它只是命名空间包片段，常规包优先。
"""

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from docxtpl import DocxTemplate
from langgraph.graph import END, START, StateGraph

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parents[1]
DEFAULT_ORDER_FILE = BASE_DIR / "order_sample.json"
DEFAULT_TEMPLATE_FILE = BASE_DIR / "order_template_docxtpl.docx"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"

SUPPORTED_FORMATS = ("docx", "pdf")
# 导出文件头魔数：docx 是 zip 包，PDF 以 %PDF 开头
MAGIC_PREFIXES = {
    "docx": b"PK\x03\x04",
    "pdf": b"%PDF",
}
SOFFICE_TIMEOUT_SECONDS = 120


class OrderState(TypedDict, total=False):
    """在节点之间流转的状态。"""

    order: dict  # 工单数据（prepare_order 校验、补 stats、格式化日期后传给模板）
    stats: dict  # prepare_order 产出的统计字段
    template_path: str  # Word 模板路径
    output_path: str  # 导出文件保存路径
    output_format: str  # 导出格式：docx（默认）或 pdf
    render_message: str  # 渲染结果说明
    output_size: int  # verify_output 校验到的文件字节数


def _format_datetime(value, fmt: str) -> str:
    """把 ISO 时间字符串格式化为模板需要的样式；解析失败时原样返回，空值返回空串。"""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return datetime.fromisoformat(text).strftime(fmt)
    except ValueError:
        return text


def build_context(order: dict) -> dict:
    """整理模板渲染上下文：日期预格式化（替代 Carbone 的 :formatD），缺失列表补空数组。"""
    context = copy.deepcopy(order)
    context["issuedAt"] = _format_datetime(context.get("issuedAt"), "%Y-%m-%d %H:%M")
    context["deadline"] = _format_datetime(context.get("deadline"), "%Y-%m-%d %H:%M")
    flight = context.get("flight")
    if isinstance(flight, dict):
        flight["startAt"] = _format_datetime(flight.get("startAt"), "%Y-%m-%d %H:%M")
        flight["endAt"] = _format_datetime(flight.get("endAt"), "%H:%M")
    context.setdefault("crew", [])
    context.setdefault("tasks", [])
    context.setdefault("findings", [])
    return context


def prepare_order(state: OrderState) -> dict:
    """节点 1：校验工单 JSON 必填项，并从任务明细派生统计字段（模板里用 {{ stats.xxx }} 读取）。"""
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
    order["stats"] = stats
    return {"order": build_context(order), "stats": stats}


def find_soffice() -> Path:
    """定位 LibreOffice 可执行文件：优先 SOFFICE_PATH，其次 PATH 与常见安装目录。"""
    configured = os.getenv("SOFFICE_PATH")
    if configured:
        path = Path(configured)
        if path.is_file():
            return path
        raise RuntimeError(f"SOFFICE_PATH 指向的文件不存在：{configured}")

    candidates = [
        shutil.which("soffice"),
        shutil.which("libreoffice"),
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        "/usr/bin/soffice",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise RuntimeError(
        "未找到 LibreOffice（soffice）：导出 PDF 需安装 LibreOffice 并确保 soffice 可用，"
        "或设置环境变量 SOFFICE_PATH 指向 soffice 可执行文件；仅导出 docx 可加 --format docx"
    )


def convert_docx_to_pdf(docx_path: Path, output_pdf: Path) -> None:
    """用 LibreOffice 无头模式把 docx 转成 pdf，并移动到目标路径。"""
    soffice = find_soffice()
    with tempfile.TemporaryDirectory(prefix="order-docxtpl-profile-") as profile_dir, tempfile.TemporaryDirectory(
        prefix="order-docxtpl-pdf-"
    ) as out_dir:
        command = [
            str(soffice),
            "--headless",
            "--nologo",
            "--nodefault",
            "--nolockcheck",
            # 使用独立的用户配置目录，避免与已打开的 LibreOffice 实例或并发请求冲突
            f"-env:UserInstallation={Path(profile_dir).as_uri()}",
            "--convert-to",
            "pdf:writer_pdf_Export",
            "--outdir",
            out_dir,
            str(docx_path.resolve()),
        ]
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=SOFFICE_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"LibreOffice 转 PDF 超时（>{SOFFICE_TIMEOUT_SECONDS} 秒）") from exc

        produced = Path(out_dir) / f"{docx_path.stem}.pdf"
        if completed.returncode != 0 or not produced.is_file():
            detail = (completed.stderr or completed.stdout or "").strip()
            raise RuntimeError(f"LibreOffice 转 PDF 失败（exit={completed.returncode}）：{detail or '未生成 PDF 文件'}")
        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), str(output_pdf))


def render_report(state: OrderState) -> dict:
    """节点 2：docxtpl 渲染 Word 模板；导出 pdf 时再经 LibreOffice 转格式。"""
    template_path = Path(state["template_path"])
    if not template_path.is_file():
        raise FileNotFoundError(f"Word 模板不存在：{template_path.resolve()}")
    output_path = Path(state["output_path"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_format = state.get("output_format", "docx")

    document = DocxTemplate(str(template_path))
    document.render(state["order"])

    if output_format == "docx":
        document.save(str(output_path))
        message = f"docxtpl 渲染完成：{template_path.name} → {output_path.name}"
    elif output_format == "pdf":
        # 先渲染到临时目录的 docx，再转 PDF，中间文件不落到输出目录
        with tempfile.TemporaryDirectory(prefix="order-docxtpl-") as temp_dir:
            temp_docx = Path(temp_dir) / "report.docx"
            document.save(str(temp_docx))
            convert_docx_to_pdf(temp_docx, output_path)
        message = f"docxtpl 渲染完成并经 LibreOffice 转 PDF：{output_path.name}"
    else:
        raise ValueError(f"不支持的导出格式：{output_format}（可选 {' / '.join(SUPPORTED_FORMATS)}）")
    return {"render_message": message}


def verify_output(state: OrderState) -> dict:
    """节点 3：确认导出文件已生成、非空，且文件头符合目标格式。"""
    path = Path(state["output_path"])
    if not path.is_file():
        raise FileNotFoundError(f"渲染已返回但未找到导出文件：{path}")
    size = path.stat().st_size
    if size == 0:
        raise ValueError(f"导出文件为空：{path}")

    output_format = state.get("output_format", "docx")
    prefix = MAGIC_PREFIXES.get(output_format)
    if prefix and not path.read_bytes()[:512].startswith(prefix):
        raise RuntimeError(f"导出文件不是有效的 {output_format}：{path}")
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


def export_order_report(
    order: dict,
    output_path: str | Path,
    *,
    template_path: str | Path = DEFAULT_TEMPLATE_FILE,
    output_format: str = "docx",
) -> OrderState:
    """执行完整流程图（校验 → 渲染 → 校验落盘），返回最终状态（含 output_path / output_size / stats）。

    供 REST 接口等调用方复用；CLI 入口用 stream 只是为了逐步打印过程。
    """
    if output_format not in SUPPORTED_FORMATS:
        raise ValueError(f"不支持的导出格式：{output_format}（可选 {' / '.join(SUPPORTED_FORMATS)}）")
    app = build_graph()
    state: OrderState = {
        "order": order,
        "template_path": str(template_path),
        "output_path": str(output_path),
        "output_format": output_format,
    }
    return app.invoke(state)


def _unique_output_path(path: Path) -> Path:
    """输出文件已存在时自动加序号，避免重复运行覆盖上一次结果。"""
    if not path.exists():
        return path
    for index in range(1, 1000):
        candidate = path.with_name(f"{path.stem}({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"同名输出文件过多：{path}")


def _run(args: argparse.Namespace) -> None:
    order = json.loads(args.order.read_text(encoding="utf-8"))
    if not args.template.is_file():
        raise FileNotFoundError(f"Word 模板不存在：{args.template.resolve()}")

    output_format = args.format
    if output_format is None:
        suffix = args.output.suffix.lstrip(".").lower() if args.output else ""
        output_format = suffix if suffix in SUPPORTED_FORMATS else "docx"
    if output_format not in SUPPORTED_FORMATS:
        raise SystemExit(f"不支持的导出格式：{output_format}（可选 {' / '.join(SUPPORTED_FORMATS)}）")

    order_no = str(order.get("orderNo") or "report")
    output_path = args.output or (DEFAULT_OUTPUT_DIR / f"低空巡检工单报表_{order_no}.{output_format}")
    output_path = _unique_output_path(Path(output_path))

    print(f"工单: {args.order.resolve()}")
    print(f"模板: {args.template.resolve()}")
    print(f"输出: {output_path.resolve()}（格式 {output_format}）\n")

    app = build_graph()
    state: OrderState = {
        "order": order,
        "template_path": str(args.template),
        "output_path": str(output_path),
        "output_format": output_format,
    }
    for update in app.stream(state, stream_mode="updates"):
        for node, delta in update.items():
            state.update(delta)
            if node == "prepare_order":
                stats = delta["stats"]
                print(
                    f"[准备工单] 任务 {stats['taskCount']} 项"
                    f"（标记缺陷 {stats['defectTaskCount']} 项），"
                    f"照片合计 {stats['totalPhotos']} 张，缺陷记录 {stats['findingCount']} 条\n"
                )
            elif node == "render_report":
                print(f"[渲染报表] {delta['render_message']}\n")
            elif node == "verify_output":
                print(f"[校验输出] 文件已生成：{state['output_path']}（{delta['output_size']} 字节）")

    print("=" * 40)
    print(f"导出完成：{state['output_path']}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="工单报表导出示例：LangGraph 编排 + docxtpl（python-docx-template）渲染 Word 模板",
    )
    parser.add_argument("--order", type=Path, default=DEFAULT_ORDER_FILE, help="工单 JSON 文件，默认 order_sample.json")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE_FILE, help="Word 模板，默认 order_template_docxtpl.docx")
    parser.add_argument("--output", type=Path, help="导出文件路径（默认 output/低空巡检工单报表_<工单号>.<格式>）")
    parser.add_argument("--format", choices=SUPPORTED_FORMATS, help="导出格式，默认 docx；给了 --output 且后缀是 .pdf 时自动按 pdf")
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    try:
        _run(args)
    except SystemExit:
        raise
    except Exception as exc:
        print(f"[运行失败] {type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
