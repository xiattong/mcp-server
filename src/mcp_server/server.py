"""MCP 服务端定义：工具与资源都注册在模块级的 mcp 实例上。

这里只回答“能提供什么能力”，不关心怎么传输。
server_stdio.py / server_sse.py 各自只负责一种传输的启动方式，
所以加工具、加资源只需要改这一个文件。
"""

from mcp.server.mcpserver import MCPServer

# 客户端在握手时看到的服务端名称
mcp = MCPServer("mcpserver-demo")


@mcp.tool()
def add(a: float, b: float) -> float:
    """Add two numbers together (supports decimals)"""
    return a + b


@mcp.tool()
def sub(a: float, b: float) -> float:
    """Subtract two numbers together (supports decimals)"""
    return a - b


@mcp.tool()
def multiply(a: float, b: float) -> float:
    """Multiply two numbers together (supports decimals)"""
    return a * b


@mcp.tool()
def say_hello(name: str) -> str:
    """Say hello to someone"""
    return f"Hello, {name}!"


@mcp.resource("greeting://{name}")
def get_greeting(name: str) -> str:
    """Get a greeting message"""
    return f"Hello, {name}!"
