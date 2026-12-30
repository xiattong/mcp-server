"""工单报表导出 REST 接口（Starlette）：把 order_carbone 渲染能力开放给 Java 等外部程序调用。

链路：
    Java 程序
        → POST /render-order  请求体 {"order": {...}, "format": "docx" | "pdf"}
        → order_report.export_order_report（LangGraph：校验工单 → carbone-mcp 渲染 → 校验落盘）
        → 响应直接回文件二进制（Content-Disposition: attachment; filename=...）

接口：
    GET  /health          健康检查（模板是否存在、Carbone 配置是否就绪）
    POST /render-order    接收工单 JSON，返回 docx/pdf 文件二进制

启动：
    uv run order-report-api
    uv run python -m work_order_carbone.order_report_api
    uv run python src/work_order_carbone/order_report_api.py

环境变量：
    ORDER_API_HOST             可选，监听地址，默认 127.0.0.1
    ORDER_API_PORT             可选，监听端口，默认 8002
    ORDER_API_MAX_CONCURRENCY  可选，同时渲染的最大请求数，默认 2（每次渲染都会拉起一个 npx 子进程）
    CARBONE_API_KEY / CARBONE_BASE_URL   见 .env.example

注意：模板固定使用 src/work_order_carbone/order_template.docx，请求体不能指定任意模板路径。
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
from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

# 直接运行本脚本时把 src 加入 sys.path，保证未安装本项目也能导入 work_order_carbone
SRC_DIR = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from work_order_carbone.order_report import (  # noqa: E402
    CARBONE_API_KEY,
    CARBONE_BASE_URL,
    CARBONE_CLOUD_URL,
    DEFAULT_TEMPLATE_FILE,
    SUPPORTED_FORMATS,
    check_credentials,
    export_order_report,
    prepare_order,
)

# 允许 .env 提供 ORDER_API_* / CARBONE_* 配置；真实环境变量优先级更高
load_dotenv()

MEDIA_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}

# 每次渲染都会拉起一个 carbone-mcp 子进程，用信号量限制并发，避免请求堆积把机器压垮
_render_semaphore = asyncio.Semaphore(int(os.getenv("ORDER_API_MAX_CONCURRENCY", "2")))


def _error_text(exc: BaseException) -> str:
    """展平 ExceptionGroup，给出可读的错误文本（与 web_chat.py 一致）。"""
    if isinstance(exc, BaseExceptionGroup):
        return "；".join(_error_text(item) for item in exc.exceptions)
    return f"{type(exc).__name__}: {exc}"


def _safe_filename_part(value: str) -> str:
    """清理文件名中的非法字符（工单号可能来自外部数据）。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", value).strip(" .")
    return cleaned or "report"


async def health(_: Request) -> JSONResponse:
    """健康检查：同时暴露模板与 Carbone 配置状态，方便排查；不回显 Key 本身。"""
    return JSONResponse(
        {
            "status": "ok",
            "template": str(DEFAULT_TEMPLATE_FILE),
            "template_exists": DEFAULT_TEMPLATE_FILE.is_file(),
            "carbone_base_url": (CARBONE_BASE_URL or CARBONE_CLOUD_URL).rstrip("/"),
            "carbone_api_key_configured": bool(CARBONE_API_KEY),
            "supported_formats": list(SUPPORTED_FORMATS),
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

    try:
        check_credentials()
    except RuntimeError as exc:
        return JSONResponse(
            {"error": str(exc), "hint": "请在 .env 中配置 CARBONE_API_KEY 或 CARBONE_BASE_URL"},
            status_code=503,
        )
    if not DEFAULT_TEMPLATE_FILE.is_file():
        return JSONResponse(
            {"error": f"Word 模板不存在：{DEFAULT_TEMPLATE_FILE}"},
            status_code=500,
        )

    order_no = str(prepared_order.get("orderNo") or "report")
    download_name = f"低空巡检工单报表_{_safe_filename_part(order_no)}.{output_format}"

    # 每次请求用独立临时目录，避免并发下输出文件撞名；响应前读出字节并清理
    temp_dir = tempfile.mkdtemp(prefix="order-report-")
    output_path = Path(temp_dir) / f"{uuid4().hex}.{output_format}"
    try:
        async with _render_semaphore:
            await export_order_report(
                prepared_order,
                output_path,
                template_path=DEFAULT_TEMPLATE_FILE,
                output_format=output_format,
            )
        content = output_path.read_bytes()
    except (Exception, BaseExceptionGroup, SystemExit) as exc:
        return JSONResponse(
            {
                "error": f"渲染失败：{_error_text(exc)}",
                "hint": "请确认 Node.js >= 20.3 可用、CARBONE_API_KEY / CARBONE_BASE_URL 有效，且模板存在。",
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
    """控制台脚本入口：`uv run order-report-api`。"""
    host = os.getenv("ORDER_API_HOST", "127.0.0.1")
    port = int(os.getenv("ORDER_API_PORT", "8002"))
    print(f"工单报表接口已启动：http://{host}:{port}（POST /render-order，GET /health；Ctrl+C 停止）", flush=True)
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()
