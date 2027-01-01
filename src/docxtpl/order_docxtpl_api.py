"""工单报表导出 REST 接口（docxtpl 方案，Starlette）：把 order_docxtpl 的渲染能力开放给 Java 等外部程序调用。

链路：
    Java 程序
        → POST /render-order  请求体 {"order": {...}, "format": "docx" | "pdf"}
        → order_docxtpl.export_order_report（LangGraph：校验工单 → docxtpl 渲染 → 校验落盘）
        → 响应直接回文件二进制（Content-Disposition: attachment; filename=...）

接口约定与 work_order_carbone 的 order-report-api 一致，Java 侧只需换端口/地址：
    GET  /health          健康检查（模板是否存在、LibreOffice 是否可用）
    POST /render-order    接收工单 JSON，返回 docx/pdf 文件二进制

启动：
    uv run python src/docxtpl/order_docxtpl_api.py
    （src/docxtpl 与第三方库 docxtpl 同名，不能加 __init__.py 变为常规包，否则会遮蔽该库；
      因此不提供 `uv run xxx` 控制台脚本入口，直接用脚本路径启动。）

环境变量：
    DOCXTPL_API_HOST             可选，监听地址，默认 127.0.0.1
    DOCXTPL_API_PORT             可选，监听端口，默认 8003
    DOCXTPL_API_MAX_CONCURRENCY  可选，同时渲染的最大请求数，默认 2（绘图、渲染与转 PDF 都是 CPU 密集操作）
    DOCXTPL_PHOTO_ROOTS          可选，工单现场照片允许读取的本地目录白名单（分号或逗号分隔）；
                                 不配置则 sitePhotos 只能用 http(s) 地址
    SOFFICE_PATH                 可选，LibreOffice 的 soffice 可执行文件路径（导出 pdf 用）

注意：模板固定使用 src/docxtpl/order_template_docxtpl.docx，请求体不能指定任意模板路径。
报表中的图表（任务照片柱状图 / 结果占比饼图 / 飞行高度速度折线图）由 matplotlib 在渲染节点生成，
工单 JSON 缺少对应数据（如 flight.telemetry 少于 2 个点）时该图自动跳过，不影响导出。
工单 JSON 的 sitePhotos 为现场照片列表（url + caption + takenAt），照片逐张内嵌到「七、现场照片」；
单张照片拉不到不会让请求失败，响应头 X-Photo-Failures 给出失败数量（0 表示全部插入或本来就没传照片）。
"""

import asyncio
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

# 直接运行本脚本时目录本身已在 sys.path；被其他方式加载时兜底，保证能导入同目录的 order_docxtpl
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from order_docxtpl import (  # noqa: E402
    DEFAULT_TEMPLATE_FILE,
    SUPPORTED_FORMATS,
    export_order_report,
    find_soffice,
    photo_roots,
    prepare_order,
)

MEDIA_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}

# 渲染（docxtpl）与 LibreOffice 转 PDF 都吃 CPU，用信号量限制并发，避免请求堆积把机器压垮
_render_semaphore = asyncio.Semaphore(int(os.getenv("DOCXTPL_API_MAX_CONCURRENCY", "2")))


def _error_text(exc: BaseException) -> str:
    """展平 ExceptionGroup，给出可读的错误文本（与 order_report_api.py 一致）。"""
    if isinstance(exc, BaseExceptionGroup):
        return "；".join(_error_text(item) for item in exc.exceptions)
    return f"{type(exc).__name__}: {exc}"


def _safe_filename_part(value: str) -> str:
    """清理文件名中的非法字符（工单号可能来自外部数据）。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", value).strip(" .")
    return cleaned or "report"


def _soffice_status() -> tuple[str | None, bool]:
    """探测 LibreOffice；健康检查用，探测失败不抛异常。"""
    try:
        return str(find_soffice()), True
    except RuntimeError:
        return None, False


async def health(_: Request) -> JSONResponse:
    """健康检查：同时暴露模板、LibreOffice 与本地照片白名单状态，方便排查。"""
    soffice_path, soffice_available = _soffice_status()
    return JSONResponse(
        {
            "status": "ok",
            "engine": "docxtpl",
            "template": str(DEFAULT_TEMPLATE_FILE),
            "template_exists": DEFAULT_TEMPLATE_FILE.is_file(),
            "soffice_path": soffice_path,
            "soffice_available": soffice_available,
            "supported_formats": list(SUPPORTED_FORMATS),
            # 为空时 sitePhotos 只接受 http(s)，调用方可据此判断本地路径照片会不会被拒
            "photo_roots": [str(root) for root in photo_roots()],
        }
    )


async def render_order(request: Request) -> Response:
    """接收工单 JSON，跑完整渲染流程后直接返回文件二进制。"""
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            {"error": '请求体必须是 JSON：{"order": {...}, "format": "docx"}（format 可选，默认 docx）'},
            status_code=400,
        )
    if not isinstance(payload, dict):
        return JSONResponse({"error": "请求体必须是 JSON 对象"}, status_code=400)

    order = payload.get("order")
    if not isinstance(order, dict):
        return JSONResponse({"error": "order 必须是工单 JSON 对象"}, status_code=400)

    output_format = str(payload.get("format") or "docx").strip().lower()
    if output_format not in SUPPORTED_FORMATS:
        return JSONResponse(
            {"error": f"不支持的导出格式：{output_format}（可选 {' / '.join(SUPPORTED_FORMATS)}）"},
            status_code=400,
        )

    # 渲染前先做一次工单校验：字段缺失属于调用方数据问题，返回 400 而不是 502
    try:
        prepared_order = prepare_order({"order": order})["order"]
    except ValueError as exc:
        return JSONResponse({"error": f"工单数据不合法：{exc}"}, status_code=400)

    if not DEFAULT_TEMPLATE_FILE.is_file():
        return JSONResponse(
            {"error": f"Word 模板不存在：{DEFAULT_TEMPLATE_FILE}"},
            status_code=500,
        )
    if output_format == "pdf":
        try:
            find_soffice()
        except RuntimeError as exc:
            return JSONResponse(
                {"error": str(exc), "hint": "请安装 LibreOffice 或设置 SOFFICE_PATH；也可以改用 format=docx"},
                status_code=503,
            )

    order_no = str(prepared_order.get("orderNo") or "report")
    download_name = f"低空巡检工单报表_{_safe_filename_part(order_no)}.{output_format}"

    # 每次请求用独立临时目录，避免并发下输出文件撞名；响应前读出字节并清理
    temp_dir = tempfile.mkdtemp(prefix="order-docxtpl-report-")
    output_path = Path(temp_dir) / f"{uuid4().hex}.{output_format}"
    try:
        async with _render_semaphore:
            # export_order_report 是同步阻塞函数（docxtpl 渲染 + 照片拉取 + LibreOffice 子进程），放到线程池避免卡住事件循环
            state = await asyncio.to_thread(
                export_order_report,
                prepared_order,
                output_path,
                template_path=DEFAULT_TEMPLATE_FILE,
                output_format=output_format,
            )
        content = output_path.read_bytes()
        photo_failures = len(state.get("photo_errors") or [])
    except (Exception, BaseExceptionGroup, SystemExit) as exc:
        return JSONResponse(
            {
                "error": f"渲染失败：{_error_text(exc)}",
                "hint": "请确认模板存在且内容合法；导出 pdf 还需 LibreOffice（soffice / SOFFICE_PATH）可用。",
            },
            status_code=502,
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    headers = {
        # filename 用 ASCII 兜底，filename* 按 RFC 5987 放中文名
        "Content-Disposition": (
            f'attachment; filename="report.{output_format}"; '
            f"filename*=UTF-8''{quote(download_name)}"
        ),
        "Content-Length": str(len(content)),
        # 照片加载失败时报表仍正常返回，Java 侧可选读该头告警，避开解析文档内容
        "X-Photo-Failures": str(photo_failures),
    }
    return Response(content=content, media_type=MEDIA_TYPES[output_format], headers=headers)


def create_app() -> Starlette:
    """构造 Starlette 应用（Java 侧通过 HTTP 调用，无需 CORS）。"""
    return Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/render-order", render_order, methods=["POST"]),
        ]
    )


def main() -> None:
    """脚本入口：`uv run python src/docxtpl/order_docxtpl_api.py`。"""
    host = os.getenv("DOCXTPL_API_HOST", "127.0.0.1")
    port = int(os.getenv("DOCXTPL_API_PORT", "18003"))
    print(f"工单报表接口（docxtpl）已启动：http://{host}:{port}（POST /render-order，GET /health；Ctrl+C 停止）", flush=True)
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()
