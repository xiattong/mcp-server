"""stdio 客户端：把服务端作为子进程拉起，再交给大模型通过工具调用真正使用它。

工具调用循环等与传输无关的逻辑在 llm_loop.py / chat_session.py 里，
本文件只负责“怎么连”。

用法（PowerShell）：
    uv run mcp-client                          # 交互模式：一次连接，多轮提问
    uv run mcp-client "帮我算一下 (123*456)+789"  # 单次问答
    uv run mcp-client --direct                 # 不接大模型，直接调工具看原始返回

    # 等价写法
    uv run python -m mcp_server.client_stdio

交互模式命令：/reset 清空上下文，/exit 或 Ctrl+C 退出。
配置见 llm_loop.py 的模块说明（LLM_API_KEY / LLM_MODEL / LLM_BASE_URL）。
"""

import asyncio
import sys

from mcp import Client, StdioServerParameters

from .chat_session import run_client
from .llm_loop import parse_args


def build_server_params() -> StdioServerParameters:
    """构造启动服务端的子进程参数。

    用 `-m mcp_server` 而不是脚本路径：包已安装进虚拟环境，
    这样在任意工作目录下都能起得来。
    """
    return StdioServerParameters(
        # 用当前解释器启动，保证子进程与客户端在同一个虚拟环境里
        command=sys.executable,
        # -u 关闭输出缓冲，避免 JSON-RPC 消息滞留在管道中
        args=["-u", "-m", "mcp_server"],
        env={
            # Windows 控制台默认 GBK，显式指定 UTF-8，防止中文内容乱码
            "PYTHONIOENCODING": "utf-8",
        },
    )


async def _run(direct: bool, question: str | None) -> None:
    async with Client(build_server_params(), read_timeout_seconds=15) as client:
        await run_client(client, direct=direct, question=question)


def main() -> None:
    """命令行入口：`mcp-client [--direct] [问题]`；无参数则进交互模式。"""
    direct, question = parse_args(sys.argv[1:])
    asyncio.run(_run(direct, question))


if __name__ == "__main__":
    main()
