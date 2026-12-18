"""SSE 客户端：连到已经跑起来的 SSE 服务端，再交给大模型通过工具调用使用它。

与 client_stdio.py 的区别只在“怎么连”：stdio 由客户端拉起子进程，
SSE 则连一个已经常驻的 HTTP 服务。连上之后的流程完全复用 chat_session.py。

用法（两个终端）：
    终端 A：uv run mcp-server-sse
    终端 B：uv run mcp-client-sse                  # 交互模式：一次连接，多轮提问
            uv run mcp-client-sse "帮我算一下 (123*456)+789"  # 单次问答
            uv run mcp-client-sse --direct

环境变量：
    MCP_URL       可选，完整地址，给了就忽略下面三项
    MCP_HOST      可选，默认 127.0.0.1
    MCP_PORT      可选，默认 8000
    MCP_SSE_PATH  可选，默认 /sse
"""

import asyncio
import os
import socket
import sys
from urllib.parse import urlsplit

from mcp import Client
from mcp.client.sse import sse_client

from .chat_session import run_client
from .llm_loop import parse_args


def build_url() -> str:
    """拼出 SSE 端点地址；MCP_URL 优先，便于连远端部署。"""
    explicit = os.getenv("MCP_URL")
    if explicit:
        return explicit
    host = os.getenv("MCP_HOST", "127.0.0.1")
    port = os.getenv("MCP_PORT", "8000")
    path = os.getenv("MCP_SSE_PATH", "/sse")
    if not path.startswith("/"):
        path = "/" + path
    return f"http://{host}:{port}{path}"


def ensure_reachable(url: str) -> None:
    """连之前先探一次 TCP，给出比 httpx 异常组更清楚的提示。"""
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
    except OSError as exc:
        raise SystemExit(
            f"连不上 {host}:{port}（{exc}）。\n"
            "先在另一个终端启动服务端：uv run mcp-server-sse"
        ) from exc


async def _run(direct: bool, question: str | None) -> None:
    url = build_url()
    print(f"连接 SSE 服务端: {url}")
    ensure_reachable(url)

    # 注意：Client 直接传 URL 字符串会走 streamable-http，
    # SSE 必须显式把 sse_client(url) 这个 Transport 传进去
    async with Client(sse_client(url), read_timeout_seconds=15) as client:
        await run_client(client, direct=direct, question=question)


def main() -> None:
    """命令行入口：`mcp-client-sse [--direct] [问题]`；无参数则进交互模式。"""
    direct, question = parse_args(sys.argv[1:])
    asyncio.run(_run(direct, question))


if __name__ == "__main__":
    main()
