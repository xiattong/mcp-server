"""对话层会话：把「一次提问」升级成「一个连接上的多轮对话」。

三层会话的分工：
    Client        —— 连接层：起 stdio 子进程 / 连 SSE，握手与回收
    ClientSession —— 协议层：list_tools / call_tool / read_resource（Client 的内部件）
    ChatSession   —— 对话层（本文件）：持有 LLM 客户端与 messages 历史

MCP 的协议会话不记 LLM 的对话历史，那部分由本类维护：
    await session.ask("问题")   追加一轮 user → 跑工具调用循环 → 返回最终回答
    session.reset()             清空历史，回到只有 system 提示词的状态

web_chat.py 复用本类：每个 HTTP 请求新建一次 MCP 连接，把上次保存的 messages
通过 history 传进来，跑完后取 session.messages 存回内存，实现多轮对话。
"""

import asyncio
import json

from mcp import Client
from openai import AsyncOpenAI

from .llm_loop import (
    API_KEY,
    BASE_URL,
    MAX_STEPS,
    MODEL,
    SYSTEM_PROMPT,
    call_tool,
    mcp_tools_to_openai,
    run_direct,
)

HELP = "输入问题回车发送；/reset 清空对话历史，/exit 或 Ctrl+C 退出。"


class ChatSession:
    """一个 MCP 连接上的多轮对话会话。"""

    def __init__(
        self,
        client: Client,
        *,
        history: list[dict] | None = None,
        verbose: bool = True,
    ) -> None:
        if not API_KEY:
            raise RuntimeError(
                "未检测到 LLM_API_KEY。PowerShell 里先执行：\n"
                '    $env:LLM_API_KEY = "sk-xxx"\n'
                "或者把 .env.example 复制成 .env 后填入。"
            )
        self.client = client
        # verbose=False 时不在服务端控制台刷中间输出（web_chat 使用）
        self.verbose = verbose
        # base_url=None 时由 SDK 使用默认端点，换服务商无需改代码
        self.llm = AsyncOpenAI(api_key=API_KEY, base_url=BASE_URL)
        # system 提示词固定在第 0 位，其后是历次问答（user / assistant / tool）
        if history:
            self.messages: list[dict] = [dict(message) for message in history]
        else:
            self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        self._openai_tools: list[dict] | None = None

    async def _ensure_tools(self) -> list[dict]:
        """首次提问时拉取并缓存工具 schema；同一个连接内工具列表不变。"""
        if self._openai_tools is None:
            tools = await self.client.list_tools()
            self._openai_tools = mcp_tools_to_openai(tools.tools)
            if self.verbose:
                print(f"已连接 MCP 服务端，暴露工具: {', '.join(t.name for t in tools.tools)}")
                print(f"模型: {MODEL}  端点: {BASE_URL or '默认(api.openai.com)'}\n")
        return self._openai_tools

    async def ask(self, question: str) -> str:
        """问一个问题并返回最终回答；失败时回滚本轮，不污染历史。"""
        tools = await self._ensure_tools()
        snapshot = list(self.messages)
        self.messages.append({"role": "user", "content": question})
        try:
            return await self._run_loop(tools)
        except BaseException:
            # 半截的工具调用消息留在历史里会让下一轮 API 报错，整体回滚
            self.messages = snapshot
            raise

    async def _run_loop(self, tools: list[dict]) -> str:
        for step in range(1, MAX_STEPS + 1):
            completion = await self.llm.chat.completions.create(
                model=MODEL,
                messages=self.messages,
                tools=tools,
            )
            message = completion.choices[0].message

            # 手动拼 assistant 消息：不要 model_dump()，否则会把 reasoning_content
            # 这类思考链字段一起回传，部分模型会直接报错
            assistant_message: dict = {"role": "assistant", "content": message.content or ""}

            # 没有工具调用 → 模型已经给出最终答案
            if not message.tool_calls:
                self.messages.append(assistant_message)
                return message.content or ""

            assistant_message["tool_calls"] = [call.model_dump() for call in message.tool_calls]
            self.messages.append(assistant_message)

            # 模型可能一次要求调多个工具，逐个执行后按 tool_call_id 回填
            for tool_call in message.tool_calls:
                name = tool_call.function.name
                try:
                    arguments = json.loads(tool_call.function.arguments or "{}")
                except json.JSONDecodeError:
                    output = f"[参数不是合法 JSON] {tool_call.function.arguments!r}"
                    arguments = None
                if arguments is not None:
                    if self.verbose:
                        print(f"  [第{step}轮] 调用 {name}({arguments})")
                    output = await call_tool(self.client, name, arguments)
                    if self.verbose:
                        print(f"  [第{step}轮] 返回 {output}")
                self.messages.append(
                    {"role": "tool", "tool_call_id": tool_call.id, "content": output}
                )

        if self.verbose:
            print(f"已达到最大工具调用轮数 {MAX_STEPS}，放弃。")
        return ""

    def reset(self) -> None:
        """清空对话历史，只保留 system 提示词。"""
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]


async def run_interactive(client: Client) -> None:
    """交互模式：一个连接 + 一个 ChatSession，在终端里连续多轮提问。"""
    try:
        session = ChatSession(client)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    print(HELP + "\n")
    while True:
        try:
            # input() 是阻塞调用，放进线程执行，避免卡住事件循环
            question = (await asyncio.to_thread(input, "你问> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return

        if not question:
            continue
        if question in ("/exit", "/quit"):
            return
        if question == "/reset":
            session.reset()
            print("已清空对话历史。\n")
            continue

        try:
            answer = await session.ask(question)
        except Exception as exc:
            # 单轮失败不退出会话，历史已在 ask() 里回滚
            print(f"[本轮失败] {type(exc).__name__}: {exc}\n")
            continue
        print(f"回答: {answer}\n")


async def run_client(client: Client, *, direct: bool, question: str | None) -> None:
    """stdio / SSE 两个客户端共用的分发：直连演示 / 单次问答 / 交互模式。"""
    if direct:
        await run_direct(client)
    elif question:
        try:
            session = ChatSession(client)
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from exc
        print(f"回答: {await session.ask(question)}")
    else:
        await run_interactive(client)
