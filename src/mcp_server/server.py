"""MCP 服务端定义：工具与资源都注册在模块级的 mcp 实例上。

这里只回答“能提供什么能力”，不关心怎么传输。
server_stdio.py / server_sse.py 各自只负责一种传输的启动方式，
所以加工具、加资源只需要改这一个文件。

quan-cuas 业务接口的鉴权约定（浏览器 Header 透传）：
    登录令牌不写进任何配置文件。浏览器把 accessToken 通过
    `Authorization: Bearer <token>` 发给 web_chat.py，再由 SSE 客户端
    透传到 MCP 服务端，工具函数从 `ctx.headers` 读取后转发给业务接口。
    注意：stdio 传输没有 HTTP 请求头，相关工具会提示缺少登录凭证；
    浏览器场景请使用 SSE 传输（mcp-server-sse + web-chat）。

环境变量：
    CUAS_API_BASE  可选，业务服务根地址，默认 https://uii-test.iwhere.com
"""

import json
import os
from collections.abc import Mapping
from typing import Any

import httpx2
from dotenv import load_dotenv
from mcp.server.mcpserver import Context, MCPServer

# 读取项目根目录的 .env（服务端进程/子进程不会自动继承 .env，这里主动加载）
load_dotenv()

# 客户端在握手时看到的服务端名称
mcp = MCPServer("mcpserver-demo")

# quan-cuas-server 业务接口路径（与 quan-cuas-web 前端生成的 api 保持一致）
CUAS_START_PATH = "/quan-cuas-server/drone/simulation/start"
CUAS_STOP_PATH = "/quan-cuas-server/drone/simulation/stop"
CUAS_STATUS_PATH = "/quan-cuas-server/drone/simulation/status"


def _api_base() -> str:
    """业务服务根地址；每次调用时读取，便于测试时临时覆盖环境变量。"""
    return os.getenv("CUAS_API_BASE", "https://uii-test.iwhere.com").rstrip("/")


def _get_header(headers: Mapping[str, str] | None, name: str) -> str | None:
    """大小写无关地读取请求头；ctx.headers 可能是 Starlette Headers 或普通 dict。"""
    if not headers:
        return None
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


def _extract_authorization(ctx: Context) -> str | None:
    """取出当前 MCP 请求的 Authorization 值，并统一成 Bearer 形式。

    该值来自 SSE 客户端连接时传入的 headers（浏览器 → web_chat → sse_client），
    不落盘、不写日志。ctx.headers 在 HTTP 类传输（SSE / streamable-http）才有值。
    """
    raw = (
        _get_header(ctx.headers, "authorization")
        or _get_header(ctx.headers, "x-cuas-authorization")
        or _get_header(ctx.headers, "x-cuas-token")
    )
    if not raw or not raw.strip():
        return None
    raw = raw.strip()
    if raw.lower().startswith("bearer "):
        return raw
    return f"Bearer {raw}"


def _format_cuas_payload(payload: Any) -> tuple[bool, str]:
    """把业务接口的 RObject 结果整理成给模型看的文本，返回 (是否成功, 文本)。"""
    if isinstance(payload, dict):
        code = payload.get("code")
        msg = str(payload.get("msg") or payload.get("message") or "").strip()
        data = payload.get("data")
        if code in (200, 0):
            parts = [msg or "操作成功"]
            if data not in (None, "", {}, []):
                parts.append(f"返回数据：{json.dumps(data, ensure_ascii=False)}")
            return True, "；".join(parts)
        detail = msg or json.dumps(payload, ensure_ascii=False)
        return False, f"业务接口返回失败（code={code}）：{detail}"
    return True, json.dumps(payload, ensure_ascii=False)


async def _request_cuas(
    ctx: Context,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """带上透传令牌调用 quan-cuas-server 接口，返回 (是否成功, 给模型看的文本)。"""
    authorization = _extract_authorization(ctx)
    if not authorization:
        return (
            False,
            "缺少登录凭证：没有收到 Authorization 请求头。"
            "请确认已登录 quan-cuas-web，且聊天请求通过 SSE/HTTP 传输并携带 "
            "`Authorization: Bearer <accessToken>`；stdio 传输无法透传请求头。",
        )

    url = f"{_api_base()}{path}"
    headers = {"Authorization": authorization, "Accept": "application/json"}
    try:
        async with httpx2.AsyncClient(timeout=15.0) as client:
            response = await client.request(method, url, headers=headers, params=params, json=body)
    except Exception as exc:  # 网络层错误：DNS、TLS、超时等
        return False, f"调用业务接口失败（{type(exc).__name__}）：{exc}"

    if response.status_code == 401:
        return False, "鉴权失败（HTTP 401）：登录凭证无效或已过期，请用户在页面上重新登录后再试。"
    if response.status_code == 403:
        return False, "没有权限（HTTP 403）：当前账号无权执行该操作。"
    if response.status_code >= 400:
        return False, f"业务接口返回 HTTP {response.status_code}：{response.text[:500]}"
    try:
        payload = response.json()
    except ValueError:
        return False, f"业务接口返回了非 JSON 内容：{response.text[:500]}"
    return _format_cuas_payload(payload)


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


@mcp.tool(structured_output=False)
async def start_drone_simulation(
    ctx: Context,
    zone_code: str | None = None,
    speed: float | None = None,
) -> str:
    """启动「无人机入侵驱离演示」，效果等同用户在 quan-cuas-web 首页点击启动。

    后端会模拟两台违规无人机从侦测圈外对角入侵并推送告警，页面告警看板、地图与
    泛红告警会自动刷新。仅在用户明确要求启动/开始/触发演示时调用；演示进行中
    重复调用会被后端幂等忽略。zone_code / speed 为可选参数，用户没指定时不要编造。
    """
    body: dict[str, Any] = {}
    if zone_code:
        body["zoneCode"] = zone_code
    if speed is not None:
        body["speed"] = speed
    ok, text = await _request_cuas(ctx, "POST", CUAS_START_PATH, body=body)
    if not ok:
        return text
    return (
        f"{text}；演示已启动（若页面已登录并保持 WebSocket 连接，"
        "告警看板、地图与告警提示会自动刷新）。"
    )


@mcp.tool(structured_output=False)
async def stop_drone_simulation(ctx: Context) -> str:
    """停止正在进行的「无人机入侵驱离演示」。仅在用户明确要求停止/结束演示时调用。"""
    _, text = await _request_cuas(ctx, "POST", CUAS_STOP_PATH, body={})
    return text


@mcp.tool(structured_output=False)
async def get_drone_simulation_status(ctx: Context) -> str:
    """查询「无人机入侵驱离演示」当前状态（是否进行中、阶段等）。只读，无副作用。"""
    _, text = await _request_cuas(ctx, "GET", CUAS_STATUS_PATH)
    return text


@mcp.resource("greeting://{name}")
def get_greeting(name: str) -> str:
    """Get a greeting message"""
    return f"Hello, {name}!"
