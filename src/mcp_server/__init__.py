"""mcp-server：基于 mcp 2.x MCPServer 的示例服务端。

安装后可用 `mcp-server` 命令启动（stdio 传输），也可 `python -m mcp_server`。
"""

from .server import mcp

__all__ = ["main", "mcp"]


def main() -> None:
    """控制台脚本入口：以 stdio 传输启动服务端。"""
    mcp.run(transport="stdio")
