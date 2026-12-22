"""浏览器聊天后端（HTTP 桥）：接住前端聊天框请求，转发给 LLM + MCP SSE 服务端。

链路：
    浏览器（quan-cuas-web 聊天框）
        → POST /chat 携带 Authorization: Bearer <accessToken>
        → 本服务从请求头取出令牌，原样传给 sse_client(headers=...)
        → MCP SSE 服务端（mcp-server-sse）的 tool 从 ctx.headers 读取令牌
        → tool 调 quan-cuas-server 业务接口（/drone/simulation/start 等）

设计要点：
    1. 令牌只在请求期间存在于内存，不落盘、不写日志；
    2. 每个 /chat 请求建立一次 MCP SSE 连接並在同一请求任务内关闭，
       避免 anyio cancel scope 跨任务退出的问题；
    3. 多轮对话历史按 session_id 保存在本进程内存里，POST /reset 可清空；
    4. 复用 chat_session.ChatSession，与命令行客户端共用同一套工具调用循环。

启动（两个常驻终端）：
    终端 A：uv run mcp-server-sse          # MCP 服务端（SSE），默认 http://127.0.0.1:8000/sse
    终端 B：uv run web-chat                # 本聊天桥，默认 http://127.0.0.1:8001

接口：
    GET  /health                          健康检查
    POST /chat   {"session_id": "...", "question": "..."}
    POST /reset  {"session_id": "..."}    清空该会话的对话历史

环境变量：
    WEB_CHAT_HOST   可选，监听地址，默认 127.0.0.1
    WEB_CHAT_PORT   可选，监听端口，默认 8001
    MCP_URL / MCP_HOST / MCP_PORT / MCP_SSE_PATH   与 client_sse.py 相同
    LLM_API_KEY / LLM_MODEL / LLM_BASE_URL         见 llm_loop.py
"""

import asyncio
import os
import time
from dataclasses import dataclass, field
from uuid import uuid4

import uvicorn
from dotenv import load_dotenv
from mcp import Client
from mcp.client.sse import sse_client
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .chat_session import ChatSession
from .client_sse import build_url
from .llm_loop import BASE_URL, MODEL

# 允许 .env 提供 LLM_* / MCP_* / WEB_CHAT_* 配置；真实环境变量优先级更高
load_dotenv()

# 内存里最多保留多少个会话，超出时淘汰最久未使用的会话
MAX_SESSIONS = 100
# 每个会话最多保留多少轮 user 消息，超出按完整轮次裁剪
MAX_TURNS = 10


@dataclass
class SessionState:
    """一个浏览器会话在服务端的状态：对话历史 + 串行锁。"""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    messages: list[dict] = field(default_factory=list)
    last_used: float = 0.0


# session_id -> SessionState；单事件循环内同步读写，不需要额外加锁
_sessions: dict[str, SessionState] = {}


def _get_state(session_id: str) -> SessionState:
    """取出或创建会话状态，并按最近使用时间淘汰旧会话。"""
    state = _sessions.get(session_id)
    if state is None:
        if len(_sessions) >= MAX_SESSIONS:
            oldest = min(_sessions, key=lambda key: _sessions[key].last_used)
            _sessions.pop(oldest, None)
        state = SessionState()
        _sessions[session_id] = state
    state.last_used = time.monotonic()
    return state


def _trim_history(messages: list[dict]) -> list[dict]:
    """按完整的 user 轮次裁剪历史，避免把 assistant(tool_calls) 和 tool 消息拆散。"""
    user_indexes = [i for i, message in enumerate(messages) if message.get("role") == "user"]
    if len(user_indexes) <= MAX_TURNS:
        return messages
    return [messages[0], *messages[user_indexes[-MAX_TURNS :]]]


def _error_text(exc: BaseException) -> str:
    """展平 ExceptionGroup，给出可读的错误文本。"""
    if isinstance(exc, BaseExceptionGroup):
        return "；".join(_error_text(item) for item in exc.exceptions)
    return f"{type(exc).__name__}: {exc}"


async def health(_: Request) -> JSONResponse:
    """健康检查：同时暴露当前连接配置，方便排查。"""
    return JSONResponse(
        {
            "status": "ok",
            "mcp_url": build_url(),
            "model": MODEL,
            "llm_base_url": BASE_URL or "https://api.openai.com/v1",
        }
    )


async def chat(request: Request) -> JSONResponse:
    """接收聊天问题，携带透传令牌跑一轮 LLM + MCP 工具调用，返回最终回答。"""
    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(
            {"error": '请求体必须是 JSON：{"session_id": "...", "question": "..."}'},
            status_code=400,
        )
    if not isinstance(payload, dict):
        return JSONResponse({"error": "请求体必须是 JSON 对象"}, status_code=400)

    question = str(payload.get("question") or "").strip()
    if not question:
        return JSONResponse({"error": "question 不能为空"}, status_code=400)

    authorization = (request.headers.get("authorization") or "").strip()
    if not authorization:
        return JSONResponse(
            {
                "error": "缺少 Authorization 请求头：请把浏览器登录后的 accessToken "
                "以 `Authorization: Bearer <token>` 透传过来。"
            },
            status_code=401,
        )

    session_id = str(payload.get("session_id") or "").strip() or uuid4().hex
    state = _get_state(session_id)
    mcp_url = build_url()

    async with state.lock:
        try:
            # SSE 客户端连接时带上 Authorization，后续 messages/工具调用都会携带该 Header
            async with Client(
                sse_client(
                    mcp_url,
                    headers={"Authorization": authorization},
                    timeout=10.0,
                    sse_read_timeout=300.0,
                ),
                read_timeout_seconds=60,
            ) as client:
                # 复用对话层；恢复该 session_id 的历史，跑完后写回内存
                session = ChatSession(client, history=state.messages, verbose=False)
                answer = await session.ask(question)
                state.messages = _trim_history(session.messages)
        except (Exception, BaseExceptionGroup, SystemExit) as exc:
            return JSONResponse(
                {
                    "error": f"对话失败：{_error_text(exc)}",
                    "hint": f"请确认 MCP SSE 服务端已启动（uv run mcp-server-sse），"
                    f"当前地址 {mcp_url}；同时确认 .env 里的 LLM_API_KEY 等配置有效。",
                },
                status_code=502,
            )

    return JSONResponse(
        {
            "session_id": session_id,
            "answer": answer,
            "model": MODEL,
        }
    )


async def reset(request: Request) -> JSONResponse:
    """清空某个会话的对话历史（不会影响其他会话）。"""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    session_id = str((payload or {}).get("session_id") or "").strip() if isinstance(payload, dict) else ""
    if not session_id:
        return JSONResponse({"error": "session_id 不能为空"}, status_code=400)
    _sessions.pop(session_id, None)
    return JSONResponse({"ok": True, "session_id": session_id})


def create_app() -> Starlette:
    """构造 Starlette 应用；允许本地跨域，方便前端开发服务器直接联调。"""
    app = Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/chat", chat, methods=["POST"]),
            Route("/reset", reset, methods=["POST"]),
        ]
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app


def main() -> None:
    """控制台脚本入口：`uv run web-chat`。"""
    host = os.getenv("WEB_CHAT_HOST", "127.0.0.1")
    port = int(os.getenv("WEB_CHAT_PORT", "8001"))
    print(f"聊天桥已启动：http://{host}:{port}（POST /chat，GET /health；Ctrl+C 停止）", flush=True)
    print(f"依赖的 MCP SSE 服务端：{build_url()}（需另开终端运行 uv run mcp-server-sse）", flush=True)
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()
