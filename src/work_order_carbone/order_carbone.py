"""工单报表导出 demo：LangGraph 编排流程 + carbone-mcp 渲染 Word 模板（命令行入口）。

核心流程已抽到 order_report.py，方便 REST 接口（order_report_api.py）与命令行共用：
    State         —— 图里流转的状态（工单数据、模板路径、输出路径、渲染结果等）
    Node          —— 三个普通函数：prepare_order / render_report / verify_output
    Edge          —— 固定流转顺序，LangGraph 负责把每一步串起来并输出过程
真正的文档渲染交给 carbone-mcp（官方 Carbone MCP 服务，本地通过 npx 以 stdio 方式拉起），
调用其 render_document 工具完成「模板 + JSON 数据 → Word/PDF」。

本脚本只负责：解析命令行参数、加载工单 JSON、用 astream 逐步打印每一步过程。

前置条件：
    1. Node.js >= 20.3（npx -y carbone-mcp 首次运行会自动下载包）
    2. 配置 Carbone 凭证（二选一）：
       - 使用 Carbone Cloud：在 .env 或环境变量里设置 CARBONE_API_KEY
         （https://account.carbone.io 获取；测试密钥仅支持导出带水印 PDF）
       - 使用私有化 Carbone：设置 CARBONE_BASE_URL 即可免 Key
    3. 示例数据与模板（都在本目录）：
       order_sample.json    低空巡检工单 JSON 示例
       order_template.docx  Word 模板，含 {d.xxx} 占位符与 [i]/[i+1] 循环行

模板占位符速览（Carbone 语法）：
    {d.orderNo}                                普通字段
    {d.tasks[i].waypoint}                      循环首行（表格里写在第 1 行）
    {d.tasks[i+1].seq}                         循环结束行（整行会被删除，只需任意一格写一个）
    {d.issuedAt:formatD('YYYY-MM-DD HH:mm')}   日期格式化（Day.js 格式串）
    {d.stats.taskCount}                        由 prepare_order 节点计算后注入的统计字段

运行（PowerShell）：
    uv run python src/work_order_carbone/order_carbone.py
    uv run python src/work_order_carbone/order_carbone.py --format pdf
    uv run python src/work_order_carbone/order_carbone.py --order order_sample.json --output dist/report.docx
    uv run python src/work_order_carbone/order_carbone.py --list-tools   # 只列工具，不渲染
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

# 直接运行本脚本时把 src 加入 sys.path，保证未安装本项目也能导入 work_order_carbone
SRC_DIR = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from mcp import Client  # noqa: E402

from work_order_carbone.order_report import (  # noqa: E402
    DEFAULT_OUTPUT_DIR,
    DEFAULT_TEMPLATE_FILE,
    READ_TIMEOUT_SECONDS,
    SUPPORTED_FORMATS,
    OrderState,
    build_graph,
    build_server_params,
    check_credentials,
)

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_ORDER_FILE = BASE_DIR / "order_sample.json"


def _unique_output_path(path: Path) -> Path:
    """carbone-mcp 不会覆盖已有文件；这里自动加序号，避免重复运行时撞名。"""
    if not path.exists():
        return path
    for index in range(1, 1000):
        candidate = path.with_name(f"{path.stem}({index}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"同名输出文件过多：{path}")


async def _list_tools() -> None:
    """只连接 carbone-mcp 并列出工具，不执行渲染（用来确认环境是否连通）。"""
    check_credentials()
    async with Client(build_server_params(), read_timeout_seconds=READ_TIMEOUT_SECONDS) as client:
        tools = await client.list_tools()
        print(f"已连接 carbone-mcp，共 {len(tools.tools)} 个工具：")
        for tool in tools.tools:
            first_line = (tool.description or "").strip().splitlines()[0] if tool.description else ""
            print(f"- {tool.name}: {first_line}")


async def _run(args: argparse.Namespace) -> None:
    if args.list_tools:
        await _list_tools()
        return

    check_credentials()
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
    # stream_mode="updates"：每跑完一个节点就打印增量，方便观察每一步
    async for update in app.astream(state, stream_mode="updates"):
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
                print(f"[渲染报表] carbone-mcp 返回：{delta['render_message']}\n")
            elif node == "verify_output":
                print(f"[校验输出] 文件已生成：{state['output_path']}（{delta['output_size']} 字节）")

    print("=" * 40)
    print(f"导出完成：{state['output_path']}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="工单报表导出示例：LangGraph 编排 + carbone-mcp 渲染 Word 模板",
    )
    parser.add_argument("--order", type=Path, default=DEFAULT_ORDER_FILE, help="工单 JSON 文件，默认 order_sample.json")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE_FILE, help="Word 模板，默认 order_template.docx")
    parser.add_argument("--output", type=Path, help="导出文件路径（默认 output/低空巡检工单报表_<工单号>.<格式>）")
    parser.add_argument("--format", choices=SUPPORTED_FORMATS, help="导出格式，默认 docx；给了 --output 且后缀是 .pdf 时自动按 pdf")
    parser.add_argument("--list-tools", action="store_true", help="只连接 carbone-mcp 列出工具，不执行渲染")
    return parser.parse_args(argv)


def _root_cause(exc: BaseException) -> BaseException:
    """anyio 任务组会把单个子异常包成 ExceptionGroup，这里递归取出最里层的原始异常。"""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


def main() -> None:
    args = parse_args()
    try:
        asyncio.run(_run(args))
    except SystemExit:
        raise
    except Exception as exc:
        cause = _root_cause(exc)
        print(f"[运行失败] {type(cause).__name__}: {cause}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
