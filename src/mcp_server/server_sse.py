"""MCP 服务端（SSE 传输）：复用 server.py 里的 mcp 实例，只换启动方式。

工具和资源只在 server.py 里定义一次，这里不做任何重复声明，
这样两种传输暴露的能力永远一致。

启动：
    uv run mcp-server-sse
    uv run python -m mcp_server.server_sse

客户端连接地址：http://127.0.0.1:8000/sse
环境变量：
    MCP_HOST      可选，监听地址，默认 127.0.0.1
    MCP_PORT      可选，监听端口，默认 8000
    MCP_SSE_PATH  可选，SSE 路径，默认 /sse

注意：SSE 是 HTTP 长连接，服务端要独立常驻，客户端不再自己拉子进程。
"""

import os

# 工具与资源都定义在 server.py 里，这里只换传输层
from .server import mcp


def main() -> None:
    """控制台脚本入口：以 SSE 传输启动服务端。"""
    host = os.getenv("MCP_HOST", "127.0.0.1")
    port = int(os.getenv("MCP_PORT", "8000"))
    sse_path = os.getenv("MCP_SSE_PATH", "/sse")

    print(f"SSE 服务端已启动：http://{host}:{port}{sse_path}（Ctrl+C 停止）", flush=True)
    mcp.run(transport="sse", host=host, port=port, sse_path=sse_path)


if __name__ == "__main__":
    main()
