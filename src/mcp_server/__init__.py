"""mcp-server：基于 mcp 2.x MCPServer 的示例服务端。

能力定义在 server.py；默认入口以 stdio 传输启动（server_stdio.py），
也可 `python -m mcp_server`；SSE 传输的实现见 server_sse.py。
"""

from .server import mcp
from .server_stdio import main

__all__ = ["main", "mcp"]
