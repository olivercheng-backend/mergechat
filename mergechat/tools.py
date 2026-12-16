"""MCP 工具的实现：搜索、列会话、读会话、索引状态。

返回给模型的都是精简文本，不是原始 JSON：模型读得快，token 也省。每条结果都带会话 id 和轮次，
方便模型接着调 read_session 看原文。
"""

import json
import re
import sqlite3
from datetime import datetime

from mergechat.index.store import IndexStore, row_turn
from mergechat.index.terms import highlight_words, match_expr
from mergechat.model import Turn, normalize_project

SEARCH_SNIPPET = 300      # 每条结果摘录字数
READ_PAGE_CHARS = 6000    # read_session 每页字数
SOURCES = ("claude", "codex")


def _date(ts: str) -> str:
    """记录里是 UTC 时间，显示时换成本机时区（北京时间）。"""
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ts[:16].replace("T", " ")


def _source_label(source: str) -> str:
    return {"claude": "Claude", "codex": "Codex"}.get(source, source)


def _excerpt(text: str, words: list[str], size: int) -> str:
    """在文字里找到第一个命中的词，截取它前后的一段。"""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= size:
        return text
    low = text.lower()
    pos = -1
    for w in words:
        pos = low.find(w.lower())
        if pos >= 0:
            break
    if pos < 0:
        return text[:size] + "…"
    start = max(0, pos - size // 3)
    end = min(len(text), start + size)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _session_filters(source: str, project: str, since: str, until: str, include_review: bool) -> tuple[str, list]:
    where, args = [], []
    if source in SOURCES:
        where.append("s.source = ?")
        args.append(source)
    if project:
        where.append("s.project like ?")
        args.append(f"%{normalize_project(project)}%")
    if since:
        where.append("coalesce(t.started_at, s.started_at) >= ?")
        args.append(since)
    if until:
        where.append("coalesce(t.started_at, s.started_at) < ?")
        args.append(until + "\uffff" if len(until) <= 10 else until)
    if not include_review:
        where.append("s.kind != 'review'")
    return (" and " + " and ".join(where)) if where else "", args


def search_sessions(index: IndexStore, query: str, source: str = "all", project: str = "", since: str = "",
                    until: str = "", include_thinking: bool = True, include_review: bool = False,
                    top_k: int = 8) -> str:
    query = (query or "").strip()
    if not query:
        return "请给出要搜索的关键词。"
    top_k = max(1, min(int(top_k or 8), 30))
    filt, fargs = _session_filters(source, project, since, until, include_review)
    cols = "{user answer process thinking tools}" if include_thinking else "{user answer process tools}"
    # 权重：用户原话 > 回答 > 过程说明、思考 > 工具
    sql = (
        "select t.*, s.source, s.session_id, s.title, s.project, s.kind as skind, s.n_turns,"
        " bm25(turns_fts, 6.0, 3.0, 2.0, 2.0, 0.5) as score"
        " from turns_fts f join turns t on t.id = f.rowid join sessions s on s.id = t.session_rowid"
        f" where turns_fts match ? {filt} order by score limit ?"
    )
    words = highlight_words(query)
    rows: list[sqlite3.Row] = []
    mode_used = "and"
    with index.connect() as con:
        for mode in ("and", "or"):
            expr = match_expr(query, mode)
            if not expr:
                return "关键词里没有可搜索的文字。"
            rows = con.execute(sql, [f"{cols} : ({expr})", *fargs, top_k * 6]).fetchall()
            mode_used = mode
            if rows or len(expr.split(" AND ")) == 1:
                break

    # 同一个会话最多出 3 条，给其他会话留位置
    per_session: dict[str, int] = {}
    hits = []
    for r in rows:
        key = f"{r['source']}:{r['session_id']}"
        if per_session.get(key, 0) >= 3:
            continue
        per_session[key] = per_session.get(key, 0) + 1
        hits.append(r)
        if len(hits) >= top_k:
            break
    if not hits:
        return f"没有找到和“{query}”相关的会话。可以换个说法，或者去掉筛选条件再试。"

    lines = [f"搜索“{query}”找到 {len(hits)} 条" + ("（没有同时包含全部关键词的结果，以下是部分命中）" if mode_used == "or" else "") + "："]
    for n, r in enumerate(hits, 1):
        t = row_turn(r)
        lines.append(
            f"\n{n}. [{_source_label(r['source'])}{'·子代理' if r['skind'] == 'subagent' else ''}] {_date(t.started_at)}"
            f" | {r['project'] or '无项目'} | {r['title'] or '无标题'}")
        lines.append(f"   会话 {r['session_id']}  第 {t.index} 轮（共 {r['n_turns']} 轮）")
        if t.user_text:
            lines.append(f"   用户：{_excerpt(t.user_text, words, SEARCH_SNIPPET // 2)}")
        body = t.answer_text or "\n".join(t.commentary)
        if body:
            lines.append(f"   回答：{_excerpt(body, words, SEARCH_SNIPPET)}")
        if include_thinking and t.thinking:
            th = "\n".join(t.thinking)
            if any(w.lower() in th.lower() for w in words):
                lines.append(f"   思考：{_excerpt(th, words, SEARCH_SNIPPET // 2)}")
    lines.append("\n要看原文，用 read_session(session_id=..., start_turn=轮次)。")
    return "\n".join(lines)


def list_sessions(index: IndexStore, source: str = "all", project: str = "", keyword: str = "", since: str = "",
                  until: str = "", include_review: bool = False, include_subagents: bool = False,
                  limit: int = 20, offset: int = 0) -> str:
    limit = max(1, min(int(limit or 20), 100))
    where, args = ["1=1"], []
    if source in SOURCES:
        where.append("source = ?")
        args.append(source)
    if project:
        where.append("project like ?")
        args.append(f"%{normalize_project(project)}%")
    if keyword:
        where.append("title like ?")
        args.append(f"%{keyword}%")
    if since:
        where.append("ended_at >= ?")
        args.append(since)
    if until:
        where.append("started_at < ?")
        args.append(until + "\uffff" if len(until) <= 10 else until)
    kinds = ["'main'"] + (["'review'"] if include_review else []) + (["'subagent'"] if include_subagents else [])
    where.append(f"kind in ({','.join(kinds)})")
    where.append("n_turns > 0")
    sql = (f"select * from sessions where {' and '.join(where)} order by ended_at desc limit ? offset ?")
    with index.connect() as con:
        rows = con.execute(sql, [*args, limit, int(offset or 0)]).fetchall()
        total = con.execute(f"select count(*) from sessions where {' and '.join(where)}", args).fetchone()[0]
    if not rows:
        return "没有符合条件的会话。"
    lines = [f"共 {total} 个会话，按最近活动排序，显示第 {offset + 1}–{offset + len(rows)} 个："]
    for r in rows:
        lines.append(
            f"- [{_source_label(r['source'])}] {_date(r['started_at'])} → {_date(r['ended_at'])} | {r['n_turns']} 轮"
            f" | {r['project'] or '无项目'}\n  {r['title'] or '无标题'}\n  会话 {r['session_id']}")
    if total > offset + len(rows):
        lines.append(f"\n还有更多，下一页用 offset={offset + len(rows)}。")
    return "\n".join(lines)


def _find_session(con: sqlite3.Connection, session_id: str, source: str) -> sqlite3.Row | str:
    sid = (session_id or "").strip()
    if len(sid) < 6:
        return "会话 id 至少给 6 位。"
    args: list = [sid + "%"]
    extra = ""
    if source in SOURCES:
        extra = " and source = ?"
        args.append(source)
    rows = con.execute(f"select * from sessions where session_id = ?{extra} limit 1", [sid, *args[1:]]).fetchall()
    if not rows:
        rows = con.execute(f"select * from sessions where session_id like ?{extra} limit 3", args).fetchall()
    if not rows:
        return f"找不到会话 {sid}。先用 search_sessions 或 list_sessions 找到会话 id。"
    if len(rows) > 1:
        return "这个 id 前缀对应多个会话，请给完整 id：" + "、".join(r["session_id"] for r in rows)
    return rows[0]


def render_turn(t: Turn, include_thinking: bool = True, include_tools: bool = False) -> str:
    head = f"—— 第 {t.index} 轮 {_date(t.started_at)}"
    if t.kind == "summary":
        head += "（上下文压缩后的续接摘要）"
    elif t.kind == "notice":
        head += "（非用户发起：后台通知 / 自动化 / 语音交接）"
    if t.interrupted:
        head += "（被用户打断）"
    out = [head]
    if t.user_text:
        out.append(f"【用户】\n{t.user_text}")
    if include_thinking and t.thinking:
        out.append("【思考】\n" + "\n".join(t.thinking))
    if t.commentary:
        out.append("【过程说明】\n" + "\n".join(t.commentary))
    if include_tools and t.tools:
        out.append("【工具】\n" + "\n".join(
            f"- {x.name}：{x.args}" + (f"\n  → {x.result}" if x.result else "") + ("（出错）" if x.is_error else "")
            for x in t.tools))
    elif t.tools:
        names: dict[str, int] = {}
        for x in t.tools:
            names[x.name] = names.get(x.name, 0) + 1
        out.append("【工具】" + "、".join(f"{k}×{v}" if v > 1 else k for k, v in names.items()))
    if t.files_changed:
        out.append("【改动文件】" + "、".join(t.files_changed))
    if t.answer:
        out.append("【回答】\n" + t.answer_text)
    return "\n".join(out)


def read_session(index: IndexStore, session_id: str, start_turn: int = 0, end_turn: int | None = None,
                 include_thinking: bool = True, include_tools: bool = False, source: str = "all",
                 max_chars: int = READ_PAGE_CHARS) -> str:
    max_chars = max(1000, min(int(max_chars or READ_PAGE_CHARS), 20000))
    with index.connect() as con:
        s = _find_session(con, session_id, source)
        if isinstance(s, str):
            return s
        start = max(0, int(start_turn or 0))
        sql = "select * from turns where session_rowid=? and idx >= ?"
        args: list = [s["id"], start]
        if end_turn is not None:
            sql += " and idx <= ?"
            args.append(int(end_turn))
        rows = con.execute(sql + " order by idx", args).fetchall()

    header = (f"[{_source_label(s['source'])}] {s['title'] or '无标题'}\n"
              f"会话 {s['session_id']} | {s['project'] or '无项目'} | {_date(s['started_at'])} → {_date(s['ended_at'])}"
              f" | 共 {s['n_turns']} 轮" + (f" | 模型 {s['model']}" if s["model"] else ""))
    if s["parent_id"]:
        header += f"\n所属主会话 {s['parent_id']}"
    if s["forked_from"]:
        header += f"\n从会话 {s['forked_from']} 分叉"
    parts, used, next_turn = [header], len(header), None
    for r in rows:
        block = render_turn(row_turn(r), include_thinking, include_tools)
        if used + len(block) > max_chars and len(parts) > 1:
            next_turn = r["idx"]
            break
        if len(block) > max_chars:
            block = block[:max_chars] + f"…[这一轮太长，已截断，原长 {len(block)} 字]"
        parts.append(block)
        used += len(block)
    if len(parts) == 1:
        return header + f"\n\n第 {start} 轮之后没有内容。"
    if next_turn is not None:
        parts.append(f"\n（未完，下一页用 start_turn={next_turn}）")
    return "\n\n".join(parts)


def index_status(index: IndexStore) -> str:
    with index.connect() as con:
        by = con.execute("select source, kind, count(*), sum(n_turns) from sessions group by source, kind").fetchall()
        dup = con.execute("select count(*) from turns where dup=1").fetchone()[0]
        last = con.execute("select value from meta where key='last_scan'").fetchone()
        latest = con.execute("select source, max(ended_at) from sessions group by source").fetchall()
    size_mb = sum(p.stat().st_size for p in index.path.parent.glob(index.path.name + "*")) / 1e6
    lines = [f"索引文件 {index.path}（{size_mb:.0f} MB），最近一次更新 {_date(last[0]) if last else '从未'}"]
    for r in by:
        lines.append(f"- {_source_label(r[0])} / {r[1]}：{r[2]} 个会话，{r[3] or 0} 轮")
    lines.append(f"- 重复轮（分叉 / 续接复制，不参与搜索）：{dup}")
    for r in latest:
        lines.append(f"- {_source_label(r[0])} 最新会话活动：{_date(r[1])}")
    return "\n".join(lines)


# ---------------- 工具描述（MCP tools/list 用） ----------------

_COMMON_FILTERS = {
    "source": {"type": "string", "enum": ["all", "claude", "codex"], "description": "只看哪一边，默认 all"},
    "project": {"type": "string", "description": "项目目录（如 F:\\MyProject），按包含匹配，可只写一部分"},
    "since": {"type": "string", "description": "起始时间，ISO 格式，如 2026-12-01"},
    "until": {"type": "string", "description": "截止时间（不含），如 2026-12-15"},
}

TOOLS = [
    {
        "name": "search_sessions",
        "description": (
            "搜索用户在 Claude Code 和 Codex 两边的全部历史会话（用户原话、回答、过程说明、思考、工具调用）。"
            "用户说“之前聊过”“去看下 Codex/Claude 里关于 xxx 的聊天”“接着那次讨论”时先用它找到会话。"
            "关键词用原文里可能出现的词，多个词用空格分开；结果给出会话 id 和轮次，再用 read_session 读原文。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "关键词，空格分隔"},
                **_COMMON_FILTERS,
                "include_thinking": {"type": "boolean", "description": "是否也搜思考过程，默认 true"},
                "include_review": {"type": "boolean", "description": "是否包含 Codex 自动审批的审查员线程，默认 false"},
                "top_k": {"type": "integer", "description": "返回条数，默认 8，最多 30"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "list_sessions",
        "description": (
            "按时间倒序列出两边的会话（标题、项目、时间、轮数、会话 id）。适合“昨天 Codex 那个”“最近在 MyProject"
            " 里聊的”这类按时间或项目找的说法。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                **_COMMON_FILTERS,
                "keyword": {"type": "string", "description": "标题里包含的文字"},
                "include_subagents": {"type": "boolean", "description": "是否列出子代理会话，默认 false"},
                "include_review": {"type": "boolean", "description": "是否列出审查员线程，默认 false"},
                "limit": {"type": "integer", "description": "条数，默认 20"},
                "offset": {"type": "integer", "description": "翻页起点，默认 0"},
            },
        },
    },
    {
        "name": "read_session",
        "description": (
            "分页读取一次会话的清洗后原文：用户原话、思考、过程说明、工具、改动文件、回答。"
            "接着讨论前先用它把那段对话读完整；长会话按提示用 start_turn 翻页。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "会话 id，可只给前 8 位"},
                "start_turn": {"type": "integer", "description": "从第几轮开始，默认 0"},
                "end_turn": {"type": "integer", "description": "读到第几轮（含），默认读到页满"},
                "include_thinking": {"type": "boolean", "description": "是否带思考，默认 true"},
                "include_tools": {"type": "boolean", "description": "是否带工具参数和结果，默认 false（只列工具名）"},
                "source": {"type": "string", "enum": ["all", "claude", "codex"]},
                "max_chars": {"type": "integer", "description": "每页字数，默认 6000"},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "index_status",
        "description": "查看会话索引的状态：会话数、轮数、最近更新时间。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

_IMPL = {
    "search_sessions": search_sessions,
    "list_sessions": list_sessions,
    "read_session": read_session,
    "index_status": index_status,
}


def call_tool(index: IndexStore, name: str, arguments: dict | None) -> str:
    fn = _IMPL.get(name)
    if fn is None:
        raise KeyError(name)
    args = dict(arguments or {})
    allowed = set(TOOLS[[t["name"] for t in TOOLS].index(name)]["inputSchema"].get("properties", {}))
    args = {k: v for k, v in args.items() if k in allowed}
    return fn(index, **args)


def tools_json() -> str:
    return json.dumps(TOOLS, ensure_ascii=False, indent=2)
