"""stdio / SSE 两种客户端共用的底层：LLM 配置、工具 schema 转换、直连演示。

客户端文件只负责“怎么连上服务端”；连上之后的会话逻辑在 chat_session.py。
这样换传输方式时不需要复制粘贴代码。

环境变量（可写进项目根目录的 .env，该文件已被 .gitignore 忽略）：
    LLM_API_KEY    必填，服务商的 API Key（也接受 OPENAI_API_KEY）
    LLM_MODEL      可选，默认 gpt-6-sol
    LLM_BASE_URL   可选，留空则用 SDK 默认端点 https://api.openai.com/v1

只依赖 OpenAI 兼容协议，不绑定具体厂商：换模型只改 LLM_MODEL，
换服务商只改 LLM_BASE_URL + LLM_API_KEY，代码不用动。

quan-cuas 工具（启动/停止/查询无人机入侵演示）需要的登录 token 不在这里配置，
而是由浏览器通过 Authorization 请求头逐次透传到 MCP 服务端，见 server.py。
"""

import json
import os

from dotenv import load_dotenv
from mcp import Client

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
    "你是低空防御演示系统（quan-cuas-web）的智能助手，既能和用户闲聊，也能通过工具操作无人机入侵驱离演示。\n"
    "可用工具：\n"
    "- start_drone_simulation：启动「无人机入侵驱离演示」，效果等同用户在页面点击启动"
    "（两台模拟违规无人机从侦测圈外对角入侵并触发告警）。参数 zone_code、speed 可选，用户没提就不要编造。\n"
    "- stop_drone_simulation：停止正在进行的演示。\n"
    "- get_drone_simulation_status：查询演示当前状态（只读）。\n"
    "- add / sub / multiply / say_hello：算术与问候小工具。\n"
    "行为要求：\n"
    "1. 只有用户明确要求启动/开始/触发演示时，才调用 start_drone_simulation；"
    "用户只是询问、闲聊或问你有什么能力时不要主动调用。\n"
    "2. 查询演示状态用 get_drone_simulation_status；用户明确要求结束时用 stop_drone_simulation。\n"
    "3. 工具返回失败（例如缺少登录凭证、HTTP 401 未授权）时，如实说明原因和解决建议，"
    "绝不要谎称已经启动或操作成功。\n"
    "4. 涉及算术时必须调用工具计算，不要自己心算。\n"
    "5. 回答简洁友好，用中文，先给结论再补充必要说明。"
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


async def run_direct(client: Client) -> None:
    """不接大模型，直接调 MCP 工具，用来确认连接本身是通的。

    这里只调用无副作用的演示工具；不要加入 start_drone_simulation，
    否则会在真实登录态下意外触发后端无人机模拟。
    """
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


def parse_args(argv: list[str]) -> tuple[bool, str | None]:
    """解析命令行：`--direct` 直连演示；带了问题就单次问答；都没有则交互模式。"""
    if argv and argv[0] == "--direct":
        return True, None
    question = " ".join(argv).strip()
    return False, question or None
