"""MCP 工具的实现：搜索、列会话、读会话、拉一段讨论、两边对比、索引状态。

返回给模型的都是精简文本，不是原始 JSON：模型读得快，token 也省。每条结果都带会话 id 和轮次，
方便模型接着调 pull_thread 或 read_session 看原文。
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


def _query_hits(con: sqlite3.Connection, query: str, *, source: str = "all", project: str = "", since: str = "",
                until: str = "", include_thinking: bool = True, include_review: bool = False, limit: int = 48,
                session_rowid: int | None = None) -> tuple[list[sqlite3.Row], str]:
    """全文检索，按相关度返回命中的轮（带会话信息）。

    先要求全部关键词都出现（and），没有结果再退到任一关键词出现（or）。
    返回 (行, 实际用的模式)；模式为空字符串表示关键词里没有可搜索的文字。
    session_rowid 不为空时只在这一个会话里搜。
    """
    filt, fargs = _session_filters(source, project, since, until, include_review)
    if session_rowid is not None:
        filt += " and t.session_rowid = ?"
        fargs.append(session_rowid)
    cols = "{user answer process thinking tools}" if include_thinking else "{user answer process tools}"
    # 权重：用户原话 > 回答 > 过程说明、思考 > 工具
    sql = (
        "select t.*, s.source, s.session_id, s.title, s.project, s.kind as skind, s.n_turns,"
        " bm25(turns_fts, 6.0, 3.0, 2.0, 2.0, 0.5) as score"
        " from turns_fts f join turns t on t.id = f.rowid join sessions s on s.id = t.session_rowid"
        f" where turns_fts match ? {filt} order by score limit ?"
    )
    rows: list[sqlite3.Row] = []
    mode_used = ""
    for mode in ("and", "or"):
        expr = match_expr(query, mode)
        if not expr:
            return [], ""
        rows = con.execute(sql, [f"{cols} : ({expr})", *fargs, limit]).fetchall()
        mode_used = mode
        if rows or len(expr.split(" AND ")) == 1:
            break
    return rows, mode_used


def search_sessions(index: IndexStore, query: str, source: str = "all", project: str = "", since: str = "",
                    until: str = "", include_thinking: bool = True, include_review: bool = False,
                    top_k: int = 8) -> str:
    query = (query or "").strip()
    if not query:
        return "请给出要搜索的关键词。"
    top_k = max(1, min(int(top_k or 8), 30))
    words = highlight_words(query)
    with index.connect() as con:
        rows, mode_used = _query_hits(con, query, source=source, project=project, since=since, until=until,
                                      include_thinking=include_thinking, include_review=include_review,
                                      limit=top_k * 6)
    if not mode_used:
        return "关键词里没有可搜索的文字。"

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
    lines.append("\n要接着讨论，用 pull_thread(session_id=..., turn=轮次) 拉出那段讨论；"
                 "要逐页看原文，用 read_session(session_id=..., start_turn=轮次)。")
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


def _clip(text: str, limit: int | None) -> str:
    """超过上限就截断，并注明原长，模型知道还有内容可以去读。"""
    if not limit or len(text) <= limit:
        return text
    return text[:limit] + f"…[截断，原长 {len(text)} 字]"


def render_turn(t: Turn, include_thinking: bool = True, include_tools: bool = False,
                part_limit: int | None = None, mark: str = "") -> str:
    """把一轮渲染成文本。part_limit 不为空时压缩：用户原话、回答各截到这个长度，思考、过程说明截到一半。
    mark 是追加在标题行上的标记（起点、命中）。"""
    half = part_limit // 2 if part_limit else None
    head = f"—— 第 {t.index} 轮 {_date(t.started_at)}{mark}"
    if t.kind == "summary":
        head += "（上下文压缩后的续接摘要）"
    elif t.kind == "notice":
        head += "（非用户发起：后台通知 / 自动化 / 语音交接）"
    if t.interrupted:
        head += "（被用户打断）"
    out = [head]
    if t.user_text:
        out.append(f"【用户】\n{_clip(t.user_text, part_limit)}")
    if include_thinking and t.thinking:
        out.append("【思考】\n" + _clip("\n".join(t.thinking), half))
    if t.commentary:
        out.append("【过程说明】\n" + _clip("\n".join(t.commentary), half))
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
        out.append("【回答】\n" + _clip(t.answer_text, part_limit))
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


# ---------------- pull_thread：拉一段讨论 ----------------

PULL_PAGE_CHARS = 10000   # pull_thread 默认字数
PULL_PART_LIMIT = 1200    # 非重点轮里，用户原话、回答每部分的上限（思考、过程说明减半）
PULL_TURN_SHARE = 0.8     # 逐轮讨论最多占总字数的比例，剩下的留给结论、状态、待办线索
PULL_TOPIC_GAP = 1        # 给了关键词时，最后一个命中轮之后最多再带几轮，超过就认为话题已经转开
# 待办线索的关键词：按原文摘句，不做总结
TODO_WORDS = ("下一步", "接下来", "待你", "等你", "需要你", "你决定", "你确认", "你点头", "你同意", "还差", "还没做",
              "没做完", "未完成", "遗留", "待定", "待办", "TODO", "todo", "next step", "Next step")
TODO_MAX_LINES = 12
TODO_LINE_CHARS = 160


def _todo_clues(texts: list[str]) -> list[str]:
    """从回答原文里按关键词摘出“没做完、等决定、下一步”的句子。

    命中的是标题或以冒号结尾的引导句（如“## 待你决定的问题”）时，把紧跟的列表项一起带上。
    代码块和引用行（信件草稿、诗句、命令）里的字不算。
    """
    out: list[str] = []
    for text in texts:
        lines = text.splitlines()
        i = 0
        in_code = False
        while i < len(lines):
            ln = lines[i].strip()
            i += 1
            if ln.startswith("```"):
                in_code = not in_code
                continue
            if in_code or ln.startswith(">"):
                continue
            if not ln or not any(w in ln for w in TODO_WORDS):
                continue
            out.append(_clip(ln, TODO_LINE_CHARS))
            if ln.startswith("#") or ln.endswith(("：", ":")):
                taken = 0
                while i < len(lines) and taken < 6:
                    nxt = lines[i].strip()
                    if not nxt:
                        if taken:
                            break
                        i += 1
                        continue
                    if nxt.startswith("#"):
                        break
                    out.append("  " + _clip(nxt, TODO_LINE_CHARS))
                    taken += 1
                    i += 1
    return list(dict.fromkeys(out))[:TODO_MAX_LINES]


def _turn_list(nums: list[int], cap: int = 12) -> str:
    return "、".join(map(str, nums[:cap])) + ("等" if len(nums) > cap else "")


def pull_thread(index: IndexStore, session_id: str = "", turn: int | None = None, query: str = "", before: int = 2,
                include_thinking: bool = True, include_tools: bool = False, source: str = "all", project: str = "",
                max_chars: int = PULL_PAGE_CHARS) -> str:
    query = (query or "").strip()
    max_chars = max(2000, min(int(max_chars or PULL_PAGE_CHARS), 20000))
    before = max(0, min(int(2 if before is None else before), 10))
    notes: list[str] = []          # 怎么定位到这一段的
    others: list[sqlite3.Row] = []  # 只给描述时，其他候选会话
    hit_idx: set[int] = set()

    with index.connect() as con:
        if session_id:
            s = _find_session(con, session_id, source)
            if isinstance(s, str):
                return s
        elif query:
            rows, mode = _query_hits(con, query, source=source, project=project,
                                     include_thinking=include_thinking, limit=40)
            if not mode:
                return "关键词里没有可搜索的文字。"
            if not rows:
                return (f"没有找到和“{query}”相关的会话。可以换个说法，"
                        "或者先用 search_sessions / list_sessions 找到会话 id。")
            best = rows[0]
            s = con.execute("select * from sessions where id=?", (best["session_rowid"],)).fetchone()
            if turn is None:
                turn = best["idx"]
            seen = {best["session_rowid"]}
            for r in rows[1:]:
                if r["session_rowid"] not in seen:
                    seen.add(r["session_rowid"])
                    others.append(r)
                if len(others) >= 3:
                    break
            notes.append(f"按“{query}”自动定位到最相关的一轮"
                         + ("（没有同时包含全部关键词的结果，按部分关键词定位）" if mode == "or" else ""))
        else:
            return "请给出 session_id（可以加 turn 指定从哪一轮接），或者给 query 让我先搜。"

        if query:
            hrows, _ = _query_hits(con, query, include_thinking=include_thinking, include_review=True,
                                   limit=500, session_rowid=s["id"])
            hit_idx = {r["idx"] for r in hrows}
            if turn is None and hrows:
                turn = hrows[0]["idx"]
                notes.append(f"从这个会话里和“{query}”最相关的一轮接")
            elif turn is None:
                notes.append(f"这个会话里没有搜到“{query}”，改为拉出会话最后一段")
        rows = con.execute("select * from turns where session_rowid=? order by idx", (s["id"],)).fetchall()

    header = (f"[接续] [{_source_label(s['source'])}] {s['title'] or '无标题'}\n"
              f"会话 {s['session_id']} | {s['project'] or '无项目'} | {_date(s['started_at'])} → {_date(s['ended_at'])}"
              f" | 共 {s['n_turns']} 轮" + (f" | 模型 {s['model']}" if s["model"] else ""))
    if s["parent_id"]:
        header += f"\n所属主会话 {s['parent_id']}"
    if s["forked_from"]:
        header += f"\n从会话 {s['forked_from']} 分叉"
    if not rows:
        return header + "\n\n这个会话没有内容。"

    turns = [row_turn(r) for r in rows]
    n = len(turns)
    if turn is not None:
        turn = int(turn)
        anchor = next((i for i, t in enumerate(turns) if t.index >= turn), n - 1)  # 超出范围取最后一轮
        if turns[anchor].index != turn:
            notes.append(f"第 {turn} 轮不存在，改从第 {turns[anchor].index} 轮接")
        tail = False
    else:
        anchor, tail = n - 1, True

    def mark(i: int) -> str:
        m = " ◆起点" if (i == anchor and not tail) else ""
        return m + (" ★命中" if turns[i].index in hit_idx else "")

    def block(i: int, full: bool) -> str:
        return render_turn(turns[i], include_thinking, include_tools, None if full else PULL_PART_LIMIT, mark(i))

    # 选轮：起点（或会话最后一轮）完整给出，其余压缩；先往前带上文，再往后读到字数用完
    budget = int(max_chars * PULL_TURN_SHARE)
    anchor_full = block(anchor, True)
    chosen: dict[int, str] = {anchor: _clip(anchor_full, budget)}
    full_set = {anchor} if len(anchor_full) <= budget else set()   # 完整给出、没有截断的轮
    used = len(chosen[anchor])
    back = range(anchor - 1, -1, -1) if tail else range(anchor - 1, max(-1, anchor - before - 1), -1)
    for i in back:
        b = block(i, False)
        if used + len(b) > budget:
            break
        chosen[i], used = b, used + len(b)
    topic_end = None   # 给了关键词时，话题转开前的最后一轮
    if not tail:
        gap = 0
        for i in range(anchor + 1, n):
            if hit_idx:
                gap = 0 if turns[i].index in hit_idx else gap + 1
                if gap > PULL_TOPIC_GAP:
                    topic_end = turns[i - 1].index
                    break
            b = block(i, False)
            if used + len(b) > budget:
                break
            chosen[i], used = b, used + len(b)
    idxs = sorted(chosen)
    first, last = turns[idxs[0]], turns[idxs[-1]]

    # 段落最后一轮是压缩的：字数够就换成完整版
    if idxs[-1] != anchor:
        full_last = block(idxs[-1], True)
        if used - len(chosen[idxs[-1]]) + len(full_last) <= budget:
            used += len(full_last) - len(chosen[idxs[-1]])
            chosen[idxs[-1]] = full_last
            full_set.add(idxs[-1])

    # 最后的结论：这段里最后一个有回答的轮；回答在正文里没被截断就不重复
    concl_pos = next((i for i in reversed(idxs) if turns[i].answer), None)
    concl_turn = turns[concl_pos] if concl_pos is not None else None
    conclusion = ""
    if concl_turn is not None:
        if concl_pos in full_set or len(concl_turn.answer_text) <= PULL_PART_LIMIT:
            conclusion = f"见上面第 {concl_turn.index} 轮的回答（已完整给出）。"
        else:
            conclusion = _clip(concl_turn.answer_text, max(1000, max_chars - used - 1500))

    span = f"第 {first.index}–{last.index} 轮" if first.index != last.index else f"第 {first.index} 轮"
    if tail:
        head2 = f"本段：会话最后一段，{span}"
    else:
        head2 = f"本段：{span}，起点第 {turns[anchor].index} 轮"
    if notes:
        head2 += "（" + "；".join(notes) + "）"
    parts = [header, head2]
    if not tail and turns[anchor].user_text:
        question = re.sub(r"\s+", " ", turns[anchor].user_text)
        parts.append(f"起点问题：{_clip(question, 200)}")

    parts.append("\n【逐轮讨论】（起点和最后一轮尽量完整给出，其余各部分超长时截断"
                 + ("；★ 是命中关键词的轮" if hit_idx else "") + "）")
    parts.extend(chosen[i] for i in idxs)

    if conclusion:
        parts.append(f"\n【最后的结论】（第 {concl_turn.index} 轮）\n{conclusion}")
    else:
        parts.append("\n【最后的结论】这段里没有任何一轮给出最终回答。")

    files = list(dict.fromkeys(f for i in idxs for f in turns[i].files_changed))
    if files:
        parts.append("\n【改过的文件】\n" + "\n".join(f"- {f}" for f in files[:30])
                     + (f"\n- ……共 {len(files)} 个" if len(files) > 30 else ""))

    status: list[str] = []
    interrupted = [turns[i].index for i in idxs if turns[i].interrupted]
    if interrupted:
        status.append(f"被用户打断的轮：第 {_turn_list(interrupted)} 轮")
    if last.kind == "normal" and not last.answer:
        status.append(f"第 {last.index} 轮没有最终回答（可能被打断、还在进行，或者只做了操作没有总结）")
    if idxs[0] > 0:
        status.append(f"这段之前还有 {idxs[0]} 轮（第 {turns[0].index}–{turns[idxs[0] - 1].index} 轮）")
        earlier = sorted(i for i in hit_idx if i < first.index)
        if earlier:
            status.append(f"前面也提到“{query}”的轮：第 {_turn_list(earlier)} 轮")
    if idxs[-1] < n - 1:
        rest = turns[idxs[-1] + 1:]
        if topic_end is not None and topic_end == last.index:
            status.append(f"第 {last.index} 轮之后没再提到“{query}”，按话题转开处理，停在这里")
        rest_span = f"第 {rest[0].index}–{rest[-1].index} 轮" if len(rest) > 1 else f"第 {rest[0].index} 轮"
        status.append(f"这段之后会话还继续了 {len(rest)} 轮（{rest_span}，最后一轮在 {_date(rest[-1].started_at)}）")
        later = sorted(i for i in hit_idx if i > last.index)
        if later:
            status.append(f"后面又提到“{query}”的轮：第 {_turn_list(later)} 轮")
    else:
        status.append("这段一直读到了会话的最后一轮")
    parts.append("\n【状态】\n" + "\n".join(f"- {x}" for x in status))

    tail_turns = [turns[i] for i in idxs if turns[i].answer][-2:]
    clues = _todo_clues([t.answer_text for t in tail_turns]) if tail_turns else []
    if clues:
        parts.append("\n【待办线索】（按关键词从最后两轮回答里摘出的原句，不是总结；有没有做完要结合上下文判断）\n"
                     + "\n".join(f"- {c}" if not c.startswith("  ") else c for c in clues))

    if others:
        parts.append("\n【其他候选会话】（如果上面不是要找的那段，换成下面的会话 id）")
        for r in others:
            parts.append(f"- [{_source_label(r['source'])}] {_date(r['started_at'])} | {r['title'] or '无标题'}"
                         f" | 会话 {r['session_id']} 第 {r['idx']} 轮")

    hints = []
    if idxs[-1] < n - 1:
        nxt = turns[idxs[-1] + 1].index
        hints.append(f"往后接着读：pull_thread(session_id=\"{s['session_id']}\", turn={nxt}, before=0)"
                     f" 或 read_session(session_id=\"{s['session_id']}\", start_turn={nxt})")
    if any(i not in full_set and "…[截断，原长" in chosen[i] for i in idxs):
        hints.append("被截断的轮要看全文：read_session(session_id=..., start_turn=轮次, end_turn=轮次)")
    if hints:
        parts.append("\n" + "\n".join(hints))
    return "\n".join(parts)


# ---------------- compare_views：同一话题两边对比 ----------------

COMPARE_SESSIONS = 4   # 每边默认列几个会话


def compare_views(index: IndexStore, query: str, project: str = "", since: str = "", until: str = "",
                  include_thinking: bool = True, per_source: int = COMPARE_SESSIONS) -> str:
    query = (query or "").strip()
    if not query:
        return "请给出要对比的话题关键词。"
    per_source = max(1, min(int(per_source or COMPARE_SESSIONS), 10))
    words = highlight_words(query)
    groups: dict[str, list[list[sqlite3.Row]]] = {}
    modes: dict[str, str] = {}
    with index.connect() as con:
        for src in SOURCES:
            rows, mode = _query_hits(con, query, source=src, project=project, since=since, until=until,
                                     include_thinking=include_thinking, limit=per_source * 20)
            if not mode:
                return "关键词里没有可搜索的文字。"
            modes[src] = mode
            # 同一个会话的命中合成一条，按最相关的那一轮排序
            by_session: dict[int, list[sqlite3.Row]] = {}
            for r in rows:
                if r["session_rowid"] in by_session or len(by_session) < per_source:
                    by_session.setdefault(r["session_rowid"], []).append(r)
            groups[src] = list(by_session.values())

    lines = [f"“{query}”在两边的讨论：Claude {len(groups['claude'])} 个会话，Codex {len(groups['codex'])} 个会话"
             "（按相关度排序，每个会话合成一条）。"]
    for src in SOURCES:
        g = groups[src]
        lines.append(f"\n【{_source_label(src)}】"
                     + ("（没有同时包含全部关键词的结果，以下是部分命中）" if g and modes[src] == "or" else ""))
        if not g:
            lines.append("没有找到。可以换个说法，或者去掉筛选条件再试。")
            continue
        for k, rs in enumerate(g, 1):
            top = rs[0]
            t = row_turn(top)
            hit_turns = sorted({r["idx"] for r in rs})
            lines.append(f"{k}. {_date(t.started_at)} | {top['project'] or '无项目'} | {top['title'] or '无标题'}"
                         + ("（子代理）" if top["skind"] == "subagent" else ""))
            lines.append(f"   会话 {top['session_id']}  命中第 {_turn_list(hit_turns, 10)} 轮（共 {top['n_turns']} 轮）")
            if t.user_text:
                lines.append(f"   第 {t.index} 轮 用户：{_excerpt(t.user_text, words, 120)}")
            body = t.answer_text or "\n".join(t.commentary)
            if body:
                lines.append(f"   回答：{_excerpt(body, words, 250)}")
            if include_thinking and t.thinking:
                th = "\n".join(t.thinking)
                if any(w.lower() in th.lower() for w in words):
                    lines.append(f"   思考：{_excerpt(th, words, 150)}")
            for r in rs[1:3]:
                if r["user_text"]:
                    lines.append(f"   第 {r['idx']} 轮 用户：{_excerpt(r['user_text'], words, 80)}")

    timeline = [(min(r["started_at"] or "" for r in rs), src, rs[0]) for src in SOURCES for rs in groups[src]]
    if len(timeline) > 1:
        lines.append("\n【时间线】（按最早命中的那一轮排序）")
        for ts, src, top in sorted(timeline, key=lambda x: x[0]):
            lines.append(f"- {_date(ts)} [{_source_label(src)}] {top['title'] or '无标题'}（会话 {top['session_id'][:8]}）")
    lines.append(f"\n要展开某一段，用 pull_thread(session_id=..., turn=轮次, query=\"{query}\")。")
    return "\n".join(lines)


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
        "name": "pull_thread",
        "description": (
            "接着之前的讨论时用：一次拉出一段讨论，整理成“起点问题 → 逐轮讨论（用户、思考、过程说明、回答）→ 最后的结论"
            " → 改过的文件 → 状态（被打断、之后还有几轮、后面又提到这个话题的轮）→ 待办线索”。"
            "给 session_id + turn（来自 search_sessions 的结果）最准；同时给 query 会标出命中的轮；"
            "只给 session_id 拉会话最后一段；只给 query 自动取最相关的一轮，并列出其他候选会话。"
            "读完由你判断哪里没做完、哪边思路有问题，再接着讨论。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "会话 id，可只给前 8 位"},
                "turn": {"type": "integer", "description": "从第几轮接（起点），不给时拉会话最后一段"},
                "query": {"type": "string", "description": "话题关键词，空格分隔；用来定位起点、标出命中的轮"},
                "before": {"type": "integer", "description": "起点前带几轮上文，默认 2"},
                "include_thinking": {"type": "boolean", "description": "是否带思考，默认 true"},
                "include_tools": {"type": "boolean", "description": "是否带工具参数和结果，默认 false（只列工具名）"},
                "source": {"type": "string", "enum": ["all", "claude", "codex"],
                           "description": "只给 query 时，只在哪一边找，默认 all"},
                "project": {"type": "string", "description": "只给 query 时，限定项目目录，按包含匹配"},
                "max_chars": {"type": "integer", "description": "总字数上限，默认 10000，最多 20000"},
            },
        },
    },
    {
        "name": "compare_views",
        "description": (
            "对比同一话题在 Claude 和 Codex 两边各自是怎么讨论的：用同一组关键词分别搜两边，按来源分组列出"
            "（每个会话合成一条，带命中轮次和用户、回答、思考的摘录），最后附两边混排的时间线。"
            "用户说“两边各自怎么说的”“哪边思路对”“对比一下 Claude 和 Codex”时用；要细看某一段再调 pull_thread。"),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "话题关键词，空格分隔"},
                "project": _COMMON_FILTERS["project"],
                "since": _COMMON_FILTERS["since"],
                "until": _COMMON_FILTERS["until"],
                "include_thinking": {"type": "boolean", "description": "是否也搜思考过程，默认 true"},
                "per_source": {"type": "integer", "description": "每边列几个会话，默认 4，最多 10"},
            },
            "required": ["query"],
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
    "pull_thread": pull_thread,
    "compare_views": compare_views,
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
