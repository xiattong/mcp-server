"""LLM 客户端：启动本包的服务端，并交给 Qwen4-Max 通过工具调用真正使用它。

用法（PowerShell）：
    $env:DASHSCOPE_API_KEY = "sk-xxx"
    uv run mcp-client "帮我算一下 (123*456)+789"
    uv run mcp-client --direct          # 不接大模型，直接调工具看原始返回

    # 等价写法
    uv run python -m mcp_server.client "帮我算一下 (123*456)+789"

环境变量：
    DASHSCOPE_API_KEY     必填，阿里云百炼的 API Key
    QWEN_MODEL            可选，默认 qwen4-max
    DASHSCOPE_BASE_URL    可选，默认公网 OpenAI 兼容端点
"""

import asyncio
import json
import os
import sys

from mcp import Client, StdioServerParameters
from openai import AsyncOpenAI

MODEL = os.getenv("QWEN_MODEL", "qwen4-max")
BASE_URL = os.getenv("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")

# 工具调用最多往返几轮，防止模型陷入死循环
MAX_STEPS = 8

SYSTEM_PROMPT = (
    "你是一个严谨的助手。涉及算术时必须调用提供的工具来计算，"
    "不要自己心算，也不要编造结果。"
)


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


def mcp_tools_to_openai(mcp_tools) -> list[dict]:
    """把 MCP 的 Tool 定义翻译成 OpenAI function-calling 需要的 schema。

    MCP 的 inputSchema 本身就是标准 JSON Schema，可以直接塞进 parameters，
    两边唯一要做的就是套一层 {"type": "function", "function": {...}} 的壳。
    """
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.input_schema,
            },
        }
        for tool in mcp_tools
    ]


def result_to_text(result) -> str:
    """把 CallToolResult 压成一段字符串，喂回给模型。"""
    if result.structured_content is not None:
        return json.dumps(result.structured_content, ensure_ascii=False)
    return "".join(getattr(block, "text", repr(block)) for block in result.content)


async def call_tool(client: Client, name: str, arguments: dict) -> str:
    """执行一次 MCP 工具调用，返回文本结果。"""
    result = await client.call_tool(name, arguments)
    text = result_to_text(result)
    if result.is_error:
        return f"[工具执行失败] {text}"
    return text


async def chat(question: str) -> None:
    """让 Qwen4-Max 自己决定调哪个工具，循环直到它给出最终回答。"""
    api_key = os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        raise SystemExit(
            "未检测到 DASHSCOPE_API_KEY。PowerShell 里先执行：\n"
            '    $env:DASHSCOPE_API_KEY = "sk-xxx"'
        )

    llm = AsyncOpenAI(api_key=api_key, base_url=BASE_URL)

    async with Client(build_server_params(), read_timeout_seconds=15) as mcp_client:
        tools = await mcp_client.list_tools()
        openai_tools = mcp_tools_to_openai(tools.tools)
        print(f"已连接 MCP 服务端，暴露工具: {', '.join(t.name for t in tools.tools)}")
        print(f"模型: {MODEL}\n")

        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]

        for step in range(1, MAX_STEPS + 1):
            completion = await llm.chat.completions.create(
                model=MODEL,
                messages=messages,
                tools=openai_tools,
            )
            message = completion.choices[0].message

            # 手动拼 assistant 消息：不要 model_dump()，否则会把 reasoning_content
            # 这类思考链字段一起回传，部分模型会直接报错
            assistant_message: dict = {"role": "assistant", "content": message.content or ""}

            # 没有工具调用 → 模型已经给出最终答案
            if not message.tool_calls:
                messages.append(assistant_message)
                print(f"回答: {message.content}")
                return

            assistant_message["tool_calls"] = [call.model_dump() for call in message.tool_calls]
            messages.append(assistant_message)

            # 模型可能一次要求调多个工具，逐个执行后按 tool_call_id 回填
            for tool_call in message.tool_calls:
                name = tool_call.function.name
                try:
                    arguments = json.loads(tool_call.function.arguments or "{}")
                except json.JSONDecodeError:
                    output = f"[参数不是合法 JSON] {tool_call.function.arguments!r}"
                    arguments = None
                if arguments is not None:
                    print(f"  [第{step}轮] 调用 {name}({arguments})")
                    output = await call_tool(mcp_client, name, arguments)
                    print(f"  [第{step}轮] 返回 {output}")
                messages.append(
                    {"role": "tool", "tool_call_id": tool_call.id, "content": output}
                )

        print(f"已达到最大工具调用轮数 {MAX_STEPS}，放弃。")


async def direct_demo() -> None:
    """不接大模型，直接调 MCP 工具，用来确认服务端本身是通的。"""
    async with Client(build_server_params(), read_timeout_seconds=15) as client:
        info = client.server_info
        label = " ".join(part for part in ((info.name if info else "<unknown>"), (info.version if info else "")) if part)
        print(f"已连接: {label} (协议版本 {client.protocol_version})")

        tools = await client.list_tools()
        print("工具:", ", ".join(tool.name for tool in tools.tools))

        for tool_name, arguments in (
            ("add", {"a": 2, "b": 3}),
            ("multiply", {"a": 4, "b": 5}),
        ):
            result = await client.call_tool(tool_name, arguments)
            print(f"{tool_name}{arguments} -> {result_to_text(result)}")

        resource = await client.read_resource("greeting://Alice")
        for content in resource.contents:
            print("资源内容:", getattr(content, "text", content))


def main() -> None:
    """命令行入口：`mcp-client [--direct] [问题]`。"""
    args = sys.argv[1:]
    if args and args[0] == "--direct":
        asyncio.run(direct_demo())
        return
    question = " ".join(args) or "帮我算一下 (123*456)+789"
    asyncio.run(chat(question))


if __name__ == "__main__":
    main()
