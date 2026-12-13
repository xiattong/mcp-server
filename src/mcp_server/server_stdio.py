"""MCP 服务端（stdio 传输）：能力定义在 server.py，这里只负责以 stdio 启动。

启动：mcp.run(transport="stdio")，由客户端以子进程方式拉起（client_stdio.py）。
环境变量不需要——stdio 不涉及地址和端口。
"""

# 工具与资源都定义在 server.py 里，这里只换传输层
# 从同一包下的 server.py 里，把 mcp 这个名字取出来，放到当前（包的）命名空间里
from .server import mcp


def main() -> None:
    """控制台脚本入口：以 stdio 传输启动服务端。"""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
