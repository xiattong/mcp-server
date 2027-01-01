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
    {{ chartTaskPhotos }}                柱状图：各巡检任务照片数量（tasks[].photos）
    {{ chartResultPie }}                 饼图：巡检结果正常 / 缺陷占比（由 stats 派生）
    {{ chartFlightTelemetry }}           折线图：飞行高度与速度曲线（flight.telemetry，少于 2 个点跳过）
    {{ photoRows }}                       现场照片：两列表格逐行内嵌（sitePhotos，每张带图注）

图表由 render_report 用 matplotlib（FigureCanvasAgg 后端，不经 pyplot，API 多线程并发安全）
生成 PNG，再经 docxtpl 的 InlineImage 插入上述占位符；某项数据缺失时该图自动跳过，
占位符渲染为空字符串。

现场照片的 url 支持两种写法：http(s) 地址（直接下载）与本地文件路径（必须落在环境变量
DOCXTPL_PHOTO_ROOTS 白名单目录内，未配置则禁用本地照片——/render-order 的 body 由调用方控制，
不限制本地路径等于对外提供一个任意文件读取入口）。照片统一转 JPEG 并限制长边像素，避免手机原图
把 docx 撑到几十 MB；单张照片读取失败不阻断整份报表，该位置降级为失败说明文字。

工单 JSON 允许字段不全：渲染用 ChainableUndefined 的 Jinja2 环境，模板里取不到的值（如
缺少 aircraft 时的 {{ aircraft.model }}）渲染为空而不是抛 UndefinedError；必填项只有 orderNo 与 title。

运行（PowerShell）：
    uv run python src/docxtpl/order_docxtpl.py
    uv run python src/docxtpl/order_docxtpl.py --format pdf
    uv run python src/docxtpl/order_docxtpl.py --order order_sample.json --output output/report.docx

导出 PDF 需要本机安装 LibreOffice（soffice 在 PATH 中，或用环境变量 SOFFICE_PATH 指定）；
仅导出 docx 不需要任何外部服务，也不需要 Node.js / Carbone 凭证。

本地照片测试需额外配置（多目录用分号分隔）：
    $env:DOCXTPL_PHOTO_ROOTS = "D:\\document\\其他文档\\素材"

注意：本目录刻意不放 __init__.py。目录名与第三方库 docxtpl 同名，若作为常规包会被项目的 src
路径优先导入而遮蔽 site-packages 里的 docxtpl；保持为普通目录时它只是命名空间包片段，常规包优先。
"""

import argparse
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import TypedDict

import matplotlib
from docxtpl import DocxTemplate, InlineImage
from docx.shared import Mm
from dotenv import load_dotenv
from jinja2 import ChainableUndefined, Environment
from langgraph.graph import END, START, StateGraph
from matplotlib import font_manager
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from PIL import Image, ImageOps

# 图表用无窗口的 Agg 后端；绘图统一走 Figure + FigureCanvasAgg，不 import pyplot，
# 保证 REST 接口在线程池里并发渲染时不会踩 pyplot 的全局状态
matplotlib.use("Agg")

# 与其他模块保持一致：SOFFICE_PATH / DOCXTPL_PHOTO_ROOTS 等都可以写在项目根目录的 .env 里
load_dotenv()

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

# 图表配置：200 DPI 保证打印与转 PDF 清晰；宽度按 A4 正文版心（约 16cm）取值
CHART_DPI = 200
CHART_WIDTHS = {
    "chartTaskPhotos": Mm(155),
    "chartResultPie": Mm(105),
    "chartFlightTelemetry": Mm(155),
}

# ---- 现场照片 ----
# 本地照片目录白名单（多个路径用分号或逗号分隔）；未配置则只允许 http(s)，
# 因为 /render-order 的 body 由调用方控制，不限制本地路径就等于开了一个任意文件读取入口
PHOTO_ROOTS_ENV = "DOCXTPL_PHOTO_ROOTS"
PHOTO_WIDTH = Mm(72)                # 两列布局下单张照片宽度
PHOTO_MAX_EDGE = 1600               # 长边像素上限，控制导出体积
PHOTO_JPEG_QUALITY = 85
PHOTO_TIMEOUT_SECONDS = 15
PHOTO_MAX_BYTES = 20 * 1024 * 1024  # 单张下载上限
PHOTO_SUFFIXES = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp")

# docxtpl 默认用 Jinja2 的 Undefined，模板里的链式取值（{{ aircraft.model }}）一旦 aircraft 缺失就抛
# UndefinedError；改用 ChainableUndefined 后缺字段渲染为空白，未定义的列表在 for 循环里按空列表处理
RENDER_JINJA_ENV = Environment(undefined=ChainableUndefined)


def _configure_matplotlib() -> None:
    """从系统已装字体里挑一个中文字体避免方块字；只写 rcParams，不触碰 pyplot 全局状态。"""
    available = {font.name for font in font_manager.fontManager.ttflist}
    for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC", "WenQuanYi Zen Hei", "PingFang SC"):
        if name in available:
            matplotlib.rcParams["font.sans-serif"] = [name, "DejaVu Sans"]
            break
    matplotlib.rcParams["axes.unicode_minus"] = False


_configure_matplotlib()


class OrderState(TypedDict, total=False):
    """在节点之间流转的状态。"""

    order: dict  # 工单数据（prepare_order 校验、补 stats、格式化日期后传给模板）
    stats: dict  # prepare_order 产出的统计字段
    template_path: str  # Word 模板路径
    output_path: str  # 导出文件保存路径
    output_format: str  # 导出格式：docx（默认）或 pdf
    render_message: str  # 渲染结果说明
    output_size: int  # verify_output 校验到的文件字节数
    photo_errors: list[str]  # render_report 收集的照片加载失败说明（报表照常导出，仅供日志/响应头）


def _format_datetime(value, fmt: str) -> str:
    """把 ISO 时间字符串格式化为模板需要的样式；解析失败时原样返回，空值返回空串。"""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return datetime.fromisoformat(text).strftime(fmt)
    except ValueError:
        return text


def _to_int(value, default: int = 0) -> int:
    """把 None / 字符串 / 浮点等脏值转成整数，转换失败返回 default（调用方常把数字序列化成字符串）。"""
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def build_context(order: dict) -> dict:
    """整理模板渲染上下文：日期预格式化（替代 Carbone 的 :formatD），循环字段归一为数组。"""
    context = copy.deepcopy(order)
    context["issuedAt"] = _format_datetime(context.get("issuedAt"), "%Y-%m-%d %H:%M")
    context["deadline"] = _format_datetime(context.get("deadline"), "%Y-%m-%d %H:%M")
    flight = context.get("flight")
    if isinstance(flight, dict):
        flight["startAt"] = _format_datetime(flight.get("startAt"), "%Y-%m-%d %H:%M")
        flight["endAt"] = _format_datetime(flight.get("endAt"), "%H:%M")
    # 模板用 {%tr for %} / {%p for %} 遍历这三个字段；null 会让迭代报 TypeError，统一成空数组
    for key in ("crew", "tasks", "findings"):
        if not isinstance(context.get(key), list):
            context[key] = []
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
    # 元素类型先校验：脏数据在这里报 ValueError（接口返回 400），而不是渲染/统计时抛 AttributeError 崩成 500
    for field, rows in (("tasks", tasks), ("findings", findings)):
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                raise ValueError(f"工单 JSON 的 {field}[{index}] 必须是对象")

    stats = {
        "taskCount": len(tasks),
        "defectTaskCount": sum(1 for task in tasks if task.get("result") != "正常"),
        "totalPhotos": sum(_to_int(task.get("photos")) for task in tasks),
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


def _figure_to_png(figure: Figure) -> bytes:
    """把 Figure 渲染成 PNG 字节。显式挂 FigureCanvasAgg，不依赖 pyplot（API 线程池并发调用安全）。"""
    FigureCanvasAgg(figure)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=CHART_DPI, bbox_inches="tight", facecolor="white")
    return buffer.getvalue()


def build_task_photos_chart(tasks: list[dict]) -> bytes | None:
    """柱状图：各巡检任务的照片数量（来自 tasks[].photos）；无任务时返回 None。"""
    labels: list[str] = []
    values: list[int] = []
    for index, task in enumerate(tasks, start=1):
        if not isinstance(task, dict):
            continue
        labels.append(str(task.get("waypoint") or f"任务 {index}").strip())
        values.append(_to_int(task.get("photos")))
    if not values:
        return None

    figure = Figure(figsize=(7.2, 3.0))
    axes = figure.add_subplot(1, 1, 1)
    bars = axes.bar(labels, values, width=0.55, color="#3B82F6")
    axes.bar_label(bars, padding=2, fontsize=8)
    axes.set_title("各巡检任务照片数量（张）", fontsize=11)
    axes.set_ylabel("照片数（张）")
    axes.set_ylim(0, max(values) * 1.18 or 1)
    axes.tick_params(axis="x", labelsize=8, labelrotation=20)
    axes.grid(axis="y", linestyle="--", alpha=0.35)
    axes.set_axisbelow(True)
    for side in ("top", "right"):
        axes.spines[side].set_visible(False)
    return _figure_to_png(figure)


def build_result_pie_chart(stats: dict) -> bytes | None:
    """饼图：巡检结果正常 / 缺陷占比（由 stats.taskCount 与 stats.defectTaskCount 派生）。"""
    task_count = max(_to_int(stats.get("taskCount")), 0)
    defect_count = max(_to_int(stats.get("defectTaskCount")), 0)
    normal_count = max(task_count - defect_count, 0)
    slices = [
        (label, count, color)
        for label, count, color in (
            ("正常", normal_count, "#22C55E"),
            ("缺陷", defect_count, "#EF4444"),
        )
        if count > 0
    ]
    total = normal_count + defect_count
    if total == 0:
        return None

    figure = Figure(figsize=(4.6, 3.0))
    axes = figure.add_subplot(1, 1, 1)
    axes.pie(
        [count for _, count, _ in slices],
        labels=[label for label, _, _ in slices],
        colors=[color for _, _, color in slices],
        autopct=lambda pct: f"{pct:.1f}%",
        startangle=90,
        counterclock=False,
        textprops={"fontsize": 9},
        wedgeprops={"edgecolor": "white", "linewidth": 1},
    )
    axes.set_title(f"巡检结果占比（共 {total} 项）", fontsize=11)
    return _figure_to_png(figure)


def build_flight_telemetry_chart(telemetry: list) -> bytes | None:
    """双 Y 轴折线图：飞行高度（左轴，m）与速度（右轴，m/s）随采样时刻变化；有效点少于 2 个时返回 None。"""
    points: list[tuple[str, float, float]] = []
    for entry in telemetry or []:
        if not isinstance(entry, dict):
            continue
        time_label = str(entry.get("time") or "").strip()
        try:
            altitude = float(entry["altitudeM"])
            speed = float(entry["speedMs"])
        except (KeyError, TypeError, ValueError):
            continue
        if time_label:
            points.append((time_label, altitude, speed))
    if len(points) < 2:
        return None

    times = [point[0] for point in points]
    altitudes = [point[1] for point in points]
    speeds = [point[2] for point in points]

    figure = Figure(figsize=(7.2, 3.0))
    axes = figure.add_subplot(1, 1, 1)
    (altitude_line,) = axes.plot(times, altitudes, color="#2563EB", marker="o", markersize=4, linewidth=1.8, label="飞行高度（m）")
    axes.set_ylabel("高度（m）", color="#2563EB")
    axes.tick_params(axis="y", labelcolor="#2563EB")
    axes.tick_params(axis="x", labelsize=8, labelrotation=20)
    axes.grid(axis="y", linestyle="--", alpha=0.35)
    axes.set_axisbelow(True)
    axes.set_title("飞行高度与速度曲线", fontsize=11)

    speed_axes = axes.twinx()
    (speed_line,) = speed_axes.plot(times, speeds, color="#F59E0B", marker="s", markersize=4, linewidth=1.8, linestyle="--", label="飞行速度（m/s）")
    speed_axes.set_ylabel("速度（m/s）", color="#F59E0B")
    speed_axes.tick_params(axis="y", labelcolor="#F59E0B")

    lines = [altitude_line, speed_line]
    # 图例放到标题上方（bbox 坐标按 axes 高度换算），避免与标题、曲线重叠
    axes.legend(
        lines,
        [line.get_label() for line in lines],
        loc="lower center",
        bbox_to_anchor=(0.5, 1.16),
        ncols=2,
        fontsize=8,
        frameon=False,
    )
    return _figure_to_png(figure)


def build_chart_images(order: dict) -> dict[str, bytes]:
    """按渲染上下文生成图表 PNG；没有对应数据的图直接跳过（不产生 key）。"""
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


# =============================================================================
# 现场照片：URL / 本地路径 -> 压缩后内嵌
# =============================================================================
def photo_roots() -> list[Path]:
    """读 DOCXTPL_PHOTO_ROOTS 白名单目录（分号或逗号分隔），未配置时返回空列表；接口的 /health 也用它。"""
    roots = []
    for item in re.split(r"[;,\n]", os.getenv(PHOTO_ROOTS_ENV, "")):
        item = item.strip().strip('"')
        if item:
            roots.append(Path(item))
    return roots


def _normalize_site_photos(order: dict) -> list[dict]:
    """把 sitePhotos 归一为 [{url, caption, takenAt}]；元素写纯 url 字符串也接受。"""
    photos = order.get("sitePhotos")
    if not isinstance(photos, list):
        return []
    normalized = []
    for entry in photos:
        if isinstance(entry, str):
            entry = {"url": entry}
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url:
            continue
        normalized.append(
            {
                "url": url,
                "caption": str(entry.get("caption") or "").strip(),
                "takenAt": _format_datetime(entry.get("takenAt"), "%Y-%m-%d %H:%M"),
            }
        )
    return normalized


def _read_photo_bytes(url: str) -> bytes:
    """按 url 取图片字节：http(s) 直接下载，其他当本地路径处理并校验白名单。"""
    if url.lower().startswith(("http://", "https://")):
        request = urllib.request.Request(url, headers={"User-Agent": "order-docxtpl/1.0"})
        with urllib.request.urlopen(request, timeout=PHOTO_TIMEOUT_SECONDS) as response:
            content_type = str(response.headers.get("Content-Type") or "").lower()
            data = response.read(PHOTO_MAX_BYTES + 1)
        if len(data) > PHOTO_MAX_BYTES:
            raise ValueError(f"照片超过 {PHOTO_MAX_BYTES // 1024 // 1024}MB 上限")
        # 内网图床经常不返 Content-Type，这种情况交给后缀名与 Pillow 把关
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
    if not path.is_file():
        raise FileNotFoundError(f"照片文件不存在：{path}")
    if path.suffix.lower() not in PHOTO_SUFFIXES:
        raise ValueError(f"不支持的图片格式：{path.suffix or '无后缀'}")
    return path.read_bytes()


def _prepare_photo_image(data: bytes) -> bytes:
    """按 EXIF 转正并限制长边后统一转 JPEG；Pillow 解不了（数据损坏等）时原样返回。"""
    try:
        with Image.open(io.BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image)
            longest = max(image.size)
            if longest > PHOTO_MAX_EDGE:
                ratio = PHOTO_MAX_EDGE / longest
                image = image.resize((max(round(image.width * ratio), 1), max(round(image.height * ratio), 1)))
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, format="JPEG", quality=PHOTO_JPEG_QUALITY)
            return buffer.getvalue()
    except (OSError, ValueError):
        return data


def build_photo_rows(document: DocxTemplate, order: dict) -> tuple[list[list[dict]], list[str]]:
    """把现场照片两两配成表格行，返回（行数据, 失败说明）；单张失败不让整个报表导出失败。

    每行固定 2 个单元格（模板里用 row[0] / row[1] 取值），不足两张时补空单元格；
    一张照片也没有时返回一行空单元格，避免模板渲染出零行的表格。
    """
    cells = []
    errors: list[str] = []
    for photo in _normalize_site_photos(order):
        cell = {"img": "", "caption": photo["caption"], "takenAt": photo["takenAt"]}
        try:
            data = _prepare_photo_image(_read_photo_bytes(photo["url"]))
            cell["img"] = InlineImage(document, io.BytesIO(data), width=PHOTO_WIDTH)
        except Exception as exc:  # noqa: BLE001 - 照片源不可达的异常类型很多，统一降级为文字提示
            cell["caption"] = f"照片加载失败：{photo['url']}"
            errors.append(f"{photo['url']} → {type(exc).__name__}: {exc}")
        cells.append(cell)

    empty = {"img": "", "caption": "", "takenAt": ""}
    rows = [cells[index : index + 2] for index in range(0, len(cells), 2)] or [[dict(empty), dict(empty)]]
    for row in rows:
        while len(row) < 2:
            row.append(dict(empty))
    return rows, errors


def render_report(state: OrderState) -> dict:
    """节点 2：docxtpl 渲染 Word 模板（含 matplotlib 图表与现场照片）；导出 pdf 时再经 LibreOffice 转格式。"""
    template_path = Path(state["template_path"])
    if not template_path.is_file():
        raise FileNotFoundError(f"Word 模板不存在：{template_path.resolve()}")
    output_path = Path(state["output_path"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_format = state.get("output_format", "docx")

    document = DocxTemplate(str(template_path))
    context = dict(state["order"])
    charts = build_chart_images(context)
    # InlineImage 必须绑定 DocxTemplate 实例，所以图表图片只能在这里挂到上下文；无图时给空串避免渲染出 None
    for key, width in CHART_WIDTHS.items():
        png = charts.get(key)
        context[key] = InlineImage(document, io.BytesIO(png), width=width) if png else ""
    # 现场照片同理：先建好 DocxTemplate 再把内嵌图片挂进 photoRows
    photo_rows, photo_errors = build_photo_rows(document, context)
    context["photoRows"] = photo_rows
    document.render(context, jinja_env=RENDER_JINJA_ENV)
    chart_note = f"（含图表 {len(charts)} 张）" if charts else ""
    photo_count = sum(1 for row in photo_rows for cell in row if cell["img"])
    photo_note = f"，现场照片 {photo_count} 张" if photo_count else ""
    if photo_errors:
        photo_note += f"，{len(photo_errors)} 张加载失败"

    if output_format == "docx":
        document.save(str(output_path))
        message = f"docxtpl 渲染完成{chart_note}{photo_note}：{template_path.name} → {output_path.name}"
    elif output_format == "pdf":
        # 先渲染到临时目录的 docx，再转 PDF，中间文件不落到输出目录
        with tempfile.TemporaryDirectory(prefix="order-docxtpl-") as temp_dir:
            temp_docx = Path(temp_dir) / "report.docx"
            document.save(str(temp_docx))
            convert_docx_to_pdf(temp_docx, output_path)
        message = f"docxtpl 渲染完成{chart_note}{photo_note}并经 LibreOffice 转 PDF：{output_path.name}"
    else:
        raise ValueError(f"不支持的导出格式：{output_format}（可选 {' / '.join(SUPPORTED_FORMATS)}）")
    return {"render_message": message, "photo_errors": photo_errors}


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
                # 照片加载失败不影响导出，但要把原因告知运维（接口调用方看响应头 X-Photo-Failures）
                photo_errors = delta.get("photo_errors") or []
                if photo_errors:
                    print(f"[照片警告] {len(photo_errors)} 张现场照片未能插入：")
                    for error in photo_errors:
                        print(f"  - {error}")
                    print()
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
