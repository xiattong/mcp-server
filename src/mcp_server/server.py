"""MCP 服务端实现：工具与资源都注册在模块级的 mcp 实例上。

这里是唯一的一份实现，根目录的 server.py / stdio_server.py 只是兼容入口。
"""

from mcp.server.mcpserver import MCPServer

# 客户端在握手时看到的服务端名称
mcp = MCPServer("mcpserver-demo")


@mcp.tool()
def add(a: int, b: int) -> int:
    """Add two numbers together"""
    return a + b


@mcp.tool()
def multiply(a: int, b: int) -> int:
    """Multiply two numbers together"""
    return a * b


@mcp.resource("greeting://{name}")
def get_greeting(name: str) -> str:
    """Get a greeting message"""
    return f"Hello, {name}!"
