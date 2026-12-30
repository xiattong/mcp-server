"""LangGraph 入门 demo：输入一个作家名字，按这位作家的风格讲一个笑话。

图的流程：输入作家名 → 拆解文风 → 按文风写笑话 → 审稿 → 不合格就带着意见重写。

用到的 LangGraph 概念：
    State         —— 图里流转的状态（作者、文风要点、笑话、审稿意见、尝试次数）
    Node          —— 每个步骤就是一个普通函数，读 state，返回要更新的字段
    Edge          —— 节点之间的固定流转顺序
    Conditional   —— 审稿节点后的条件边：通过就结束，不通过且还有次数就回到写作节点重写

节点里直接用 OpenAI 兼容协议（复用项目的 LLM_API_KEY / LLM_MODEL / LLM_BASE_URL），
不引入 langchain-openai，换模型或服务商仍然只改 .env。

运行：
    uv run python src/lang_graph/joke_demo.py 鲁迅
    uv run python src/lang_graph/joke_demo.py        # 不带参数会提示输入作家名
"""

import json
import os
import sys
from typing import Literal, TypedDict

from dotenv import load_dotenv
from langgraph.graph import END, START, StateGraph
from openai import OpenAI

# 读取项目根目录的 .env；真实环境变量优先级更高（与 mcp_server/llm_loop.py 一致）
load_dotenv()

MODEL = os.getenv("LLM_MODEL", "gpt-6-sol")
BASE_URL = os.getenv("LLM_BASE_URL") or None
API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")

# 最多写几版：第 1 版 + 最多 2 次按审稿意见重写，防止模型互相拉扯陷入死循环
MAX_ATTEMPTS = 3


class JokeState(TypedDict, total=False):
    """在节点之间流转的状态。total=False 允许启动时只给 author，其余由节点逐步补全。"""

    author: str  # 输入：作家名字
    style: str  # 文风要点（analyze_style 产出）
    joke: str  # 当前这版笑话（write_joke 产出）
    critique: str  # 上一版的审稿意见（judge_joke 产出；空串表示通过）
    passed: bool  # 审稿是否通过
    attempts: int  # 已经写了几版


_llm: OpenAI | None = None


def _get_llm() -> OpenAI:
    """懒加载 OpenAI 兼容客户端；缺 Key 时给出和聊天客户端一致的提示。"""
    global _llm
    if _llm is None:
        if not API_KEY:
            raise SystemExit(
                "未检测到 LLM_API_KEY。PowerShell 里先执行：\n"
                '    $env:LLM_API_KEY = "sk-xxx"\n'
                "或者把 .env.example 复制成 .env 后填入。"
            )
        _llm = OpenAI(api_key=API_KEY, base_url=BASE_URL)
    return _llm


def _chat(system: str, user: str) -> str:
    """发一轮对话，返回模型文本；节点里所有 LLM 调用都走这里。"""
    completion = _get_llm().chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    return (completion.choices[0].message.content or "").strip()


def analyze_style(state: JokeState) -> dict:
    """节点 1：把作家的语言风格拆成几条可执行的要点，给后面的写作节点用。"""
    author = state["author"]
    style = _chat(
        system="你是一位文学评论家，擅长准确提炼作家的语言风格。",
        user=(
            f"请用 3~5 条中文短句概括作家「{author}」最鲜明的语言风格特点"
            "（用词、句式、语气、修辞、常见题材等），每条一行，只输出这些要点。"
        ),
    )
    return {"style": style}


def write_joke(state: JokeState) -> dict:
    """节点 2：按文风写笑话；如果带着上一版审稿意见进来，则有针对性地重写。"""
    prompt = (
        f"请模仿作家「{state['author']}」的语言风格讲一个中文笑话。\n"
        f"该作家的风格要点：\n{state.get('style', '')}\n\n"
        "要求：\n"
        "1. 笑话要真的好笑、有包袱，篇幅 100~200 字；\n"
        "2. 风格要明显像这位作家，而不是只套个名字；\n"
        "3. 内容健康，不涉及真人隐私，不冒犯特定群体；\n"
        "4. 只输出笑话正文，不要标题和解释。"
    )
    critique = (state.get("critique") or "").strip()
    if critique:
        prompt += f"\n\n上一版被审稿打回，问题与修改意见如下（必须针对性改掉）：\n{critique}"

    joke = _chat(system="你是一位擅长模仿名家文风的幽默作家。", user=prompt)
    return {
        "joke": joke,
        "critique": "",  # 本轮意见已消费，清空以免下一轮误用
        "passed": False,
        "attempts": state.get("attempts", 0) + 1,
    }


def _parse_verdict(raw: str) -> dict:
    """解析审稿节点要求的 JSON；模型偶尔加代码围栏或废话，尽量兜底。"""
    text = raw.strip()
    if text.startswith("```"):
        # 去掉 ```json ... ``` 围栏
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start : end + 1])
        return {"pass": bool(data.get("pass")), "reason": str(data.get("reason") or "").strip()}
    except (ValueError, TypeError, AttributeError):
        # 解析不了就当作通过：还有次数上限兜底，没必要为了格式问题反复重写
        return {"pass": True, "reason": ""}


def judge_joke(state: JokeState) -> dict:
    """节点 3：审稿。达标返回 passed=True；否则把具体修改意见写回 critique。"""
    raw = _chat(
        system="你是严格的审稿编辑，只输出 JSON，不要任何多余文字。",
        user=(
            f"请审阅下面这个「模仿作家「{state['author']}」风格」的笑话是否达标。\n"
            f"文风要点：\n{state.get('style', '')}\n\n"
            f"笑话：\n{state.get('joke', '')}\n\n"
            "判断标准：1) 能让人会心一笑；2) 风格确实像这位作家；3) 内容健康。\n"
            '只输出 JSON，格式：{"pass": true 或 false, "reason": "不通过时的具体修改意见，通过则写空字符串"}'
        ),
    )
    print(f"[审稿] {raw}\n")
    verdict = _parse_verdict(raw)
    return {"passed": verdict["pass"], "critique": verdict["reason"]}


def should_revise(state: JokeState) -> Literal["rewrite", "end"]:
    """条件边：通过就结束；不通过且还没写满 MAX_ATTEMPTS 版就回炉重写。"""
    if state.get("passed") or state.get("attempts", 0) >= MAX_ATTEMPTS:
        return "end"
    return "rewrite"


def build_graph():
    """组装流程图并编译成可执行对象。"""
    graph = StateGraph(JokeState)
    graph.add_node("analyze_style", analyze_style)
    graph.add_node("write_joke", write_joke)
    graph.add_node("judge_joke", judge_joke)

    graph.add_edge(START, "analyze_style")
    graph.add_edge("analyze_style", "write_joke")
    graph.add_edge("write_joke", "judge_joke")
    graph.add_conditional_edges(
        "judge_joke",
        should_revise,
        {"rewrite": "write_joke", "end": END},
    )
    return graph.compile()


def main() -> None:
    author = " ".join(sys.argv[1:]).strip()
    if not author:
        try:
            author = input("请输入作家名字（例如：鲁迅）：").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
    if not author:
        print("没有输入作家名字，退出。")
        return

    print(f"模型: {MODEL}  端点: {BASE_URL or '默认(api.openai.com)'}\n")

    app = build_graph()
    state: JokeState = {"author": author, "attempts": 0}
    try:
        # stream_mode="updates"：每跑完一个节点就返回该节点的增量更新，
        # 方便在终端里看清这张图的每一步在做什么
        for update in app.stream(state, stream_mode="updates"):
            for node, delta in update.items():
                state.update(delta)
                if node == "analyze_style":
                    print(f"[分析文风] {author}\n{delta['style']}\n")
                elif node == "write_joke":
                    print(f"[写作第 {delta['attempts']} 版]\n{delta['joke']}\n")
                elif node == "judge_joke":
                    verdict = "通过" if delta["passed"] else "不通过，准备重写"
                    print(f"[审稿] {verdict}")
                    if delta.get("critique"):
                        print(f"意见：{delta['critique']}\n")
                    else:
                        print()
    except Exception as exc:
        print(f"[运行失败] {type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc

    print("=" * 40)
    print(f"最终笑话（{author} 风格，共写了 {state.get('attempts', 0)} 版）：\n{state.get('joke', '')}")


if __name__ == "__main__":
    main()
