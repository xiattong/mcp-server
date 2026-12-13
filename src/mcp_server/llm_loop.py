"""stdio / SSE 两种客户端共用的逻辑：LLM 配置、工具 schema 转换、工具调用循环。

客户端文件只负责“怎么连上服务端”，连上之后的流程都在这里，
这样换传输方式时不需要复制粘贴两百行代码。

环境变量（可写进项目根目录的 .env，该文件已被 .gitignore 忽略）：
    LLM_API_KEY    必填，服务商的 API Key（也接受 OPENAI_API_KEY）
    LLM_MODEL      可选，默认 gpt-6-sol
    LLM_BASE_URL   可选，留空则用 SDK 默认端点 https://api.openai.com/v1

只依赖 OpenAI 兼容协议，不绑定具体厂商：换模型只改 LLM_MODEL，
换服务商只改 LLM_BASE_URL + LLM_API_KEY，代码不用动。
"""

import json
import os

from dotenv import load_dotenv
from mcp import Client
from openai import AsyncOpenAI

# 读取项目根目录的 .env；override=False，真实环境变量优先级更高
load_dotenv()

# 通用 LLM 配置：任何提供 OpenAI 兼容端点的服务商都能直接用
MODEL = os.getenv("LLM_MODEL", "gpt-6-sol")
# 留空表示用 SDK 内置默认端点（api.openai.com），也适用于 Azure / 百炼 / Ollama 等
BASE_URL = os.getenv("LLM_BASE_URL") or None
# 兼容 openai SDK 惯用的 OPENAI_API_KEY
API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")

# 工具调用最多往返几轮，防止模型陷入死循环
MAX_STEPS = 8

SYSTEM_PROMPT = (
    "你是一个严谨的助手。涉及算术时必须调用提供的工具来计算，"
    "不要自己心算，也不要编造结果。"
)

DEFAULT_QUESTION = "帮我算一下 (123*456)+789;再和xiattong说hello"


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


async def run_chat(client: Client, question: str) -> None:
    """让大模型自己决定调哪个工具，循环直到它给出最终回答。"""
    if not API_KEY:
        raise SystemExit(
            "未检测到 LLM_API_KEY。PowerShell 里先执行：\n"
            '    $env:LLM_API_KEY = "sk-xxx"\n'
            "或者把 .env.example 复制成 .env 后填入。"
        )

    # base_url=None 时由 SDK 使用默认端点，换服务商无需改代码
    llm = AsyncOpenAI(api_key=API_KEY, base_url=BASE_URL)

    tools = await client.list_tools()
    openai_tools = mcp_tools_to_openai(tools.tools)
    print(f"已连接 MCP 服务端，暴露工具: {', '.join(t.name for t in tools.tools)}")
    print(f"模型: {MODEL}  端点: {BASE_URL or '默认(api.openai.com)'}\n")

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
                output = await call_tool(client, name, arguments)
                print(f"  [第{step}轮] 返回 {output}")
            messages.append({"role": "tool", "tool_call_id": tool_call.id, "content": output})

    print(f"已达到最大工具调用轮数 {MAX_STEPS}，放弃。")


async def run_direct(client: Client) -> None:
    """不接大模型，直接调 MCP 工具，用来确认连接本身是通的。"""
    info = client.server_info
    name = info.name if info else "<unknown>"
    version = info.version if info else ""
    label = " ".join(part for part in (name, version) if part)
    print(f"已连接: {label} (协议版本 {client.protocol_version})")

    tools = await client.list_tools()
    print("工具:", ", ".join(tool.name for tool in tools.tools))

    for tool_name, arguments in (
        ("add", {"a": 2, "b": 3}),
        ("multiply", {"a": 4, "b": 5}),
        ("say_hello", {"name": "xiattong"}),
    ):
        result = await client.call_tool(tool_name, arguments)
        print(f"{tool_name}{arguments} -> {result_to_text(result)}")

    resource = await client.read_resource("greeting://Alice")
    for content in resource.contents:
        print("资源内容:", getattr(content, "text", content))


def parse_args(argv: list[str]) -> tuple[bool, str]:
    """解析命令行：`--direct` 走直连模式，其余全部当问题。"""
    if argv and argv[0] == "--direct":
        return True, ""
    return False, " ".join(argv) or DEFAULT_QUESTION
