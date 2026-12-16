"""Codex 会话解析。

Codex 新版把会话历史迁进了 SQLite，很多旧的 rollout 文件已经不在了，所以分两条路读：

1. 主路径：<CODEX_HOME>\\thread_history_1.sqlite 的 thread_items 表（每条是一个整理好的条目：
   userMessage、agentMessage、reasoning、commandExecution、fileChange……），配合 state_5.sqlite 的
   threads 表拿标题、工作目录、来源、模型。用户消息是原话，推理摘要也在这里。
2. 备用路径：SQLite 里没有条目的线程，读原始 rollout 文件（sessions\\ 和 archived_sessions\\ 下的
   rollout-*.jsonl 或压缩的 rollout-*.jsonl.zst）。

两个库都以只读方式打开，Codex 正在写入时也能读（WAL 模式）。
"""

import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from mergechat import config
from mergechat.clean import Cleaner, brief_json, codex_user_text, truncate
from mergechat.model import Session, ToolCall, Turn, normalize_project

_ROLLOUT_ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl(?:\.zst)?$")


def _iso_ms(ms) -> str:
    if not ms:
        return ""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _kind_from_source(source: str) -> tuple[str, str]:
    """threads.source / session_meta.source → (会话类型, 父会话 id)。"""
    s = source or ""
    if not s.startswith("{"):
        return "main", ""
    try:
        d = json.loads(s)
    except ValueError:
        return "main", ""
    sub = d.get("subagent") if isinstance(d, dict) else None
    if not isinstance(sub, dict):
        return "main", ""
    if sub.get("other") == "guardian":
        return "review", ""
    spawn = sub.get("thread_spawn")
    if isinstance(spawn, dict):
        return "subagent", spawn.get("parent_thread_id", "")
    return "subagent", ""


def _texts(items, key="text") -> list[str]:
    """推理摘要、内容可能是字符串列表，也可能是 {type, text} 列表。"""
    out = []
    for x in items or []:
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict) and x.get(key):
            out.append(x[key])
    return [t for t in out if t and t.strip()]


def _mcp_result_text(result) -> str:
    if not isinstance(result, dict):
        return brief_json(result, config.TOOL_RESULT_LIMIT * 4)
    parts = [c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
    return "\n".join(parts) if parts else brief_json(result, config.TOOL_RESULT_LIMIT * 4)


class _Turns:
    """Codex 两条路径共用的组装器：按条目顺序往当前轮里装。"""

    def __init__(self, cleaner: Cleaner, review: bool) -> None:
        self.cleaner = cleaner
        self.review = review
        self.turns: list[Turn] = []
        self.cur: Turn | None = None
        self.stats: Counter = Counter()

    def start(self, ts: str = "") -> Turn:
        self.finish()
        self.cur = Turn(index=len(self.turns), started_at=ts, ended_at=ts)
        return self.cur

    def ensure(self, ts: str = "") -> Turn:
        return self.cur or self.start(ts)

    def finish(self) -> None:
        if self.cur is not None and not self.cur.is_empty:
            self.cur.index = len(self.turns)
            self.turns.append(self.cur)
        self.cur = None

    def has_output(self) -> bool:
        c = self.cur
        return c is not None and bool(c.answer or c.commentary or c.tools or c.thinking)

    # ---- 各类内容 ----

    def user(self, raw_texts: list[str], images: int, ts: str, new_turn_if_answered: bool) -> None:
        if self.review:
            # 审查员线程的“用户消息”是 Codex 发来的审批请求，原样保留一段
            text = truncate("\n".join(t.strip() for t in raw_texts if t.strip()), 2000)
            kind = "normal"
        else:
            parts, kind = [], "normal"
            for raw in raw_texts:
                t, k = codex_user_text(raw)
                if t:
                    parts.append(t)
                if k == "notice":
                    kind = "notice"
            text = "\n".join(parts)
        if images:
            text = (text + "\n" + "[图片]" * images).strip()
        if not text:
            return
        if self.cur is None or (new_turn_if_answered and self.has_output()):
            self.start(ts)
        turn = self.cur
        turn.kind = kind if not turn.user_text else turn.kind
        cleaned = self.cleaner.clean(text, config.USER_TEXT_LIMIT)
        turn.user_text = f"{turn.user_text}\n{cleaned}".strip() if turn.user_text else cleaned
        self.stats["user_messages"] += 1

    def agent(self, text: str, phase: str | None, ts: str) -> None:
        text = self.cleaner.clean(text or "", config.ASSISTANT_TEXT_LIMIT)
        if not text.strip():
            return
        turn = self.ensure(ts)
        (turn.commentary if phase == "commentary" else turn.answer).append(text)

    def reasoning(self, summary, content, ts: str) -> None:
        self.stats["reasoning_items"] += 1
        texts = _texts(summary) + _texts(content)
        if texts:
            self.stats["reasoning_with_text"] += 1
            self.ensure(ts).thinking.append(self.cleaner.clean("\n".join(texts), config.THINKING_LIMIT))

    def tool(self, name: str, args, result="", is_error=False, ts: str = "", call_id: str = "") -> ToolCall:
        self.stats["tool_calls"] += 1
        args_s = args if isinstance(args, str) else brief_json(args, config.TOOL_ARGS_LIMIT * 4)
        res_s = result if isinstance(result, str) else brief_json(result, config.TOOL_RESULT_LIMIT * 4)
        call = ToolCall(name=name, call_id=call_id,
                        args=self.cleaner.clean(args_s, config.TOOL_ARGS_LIMIT),
                        result=self.cleaner.clean(res_s, config.TOOL_RESULT_LIMIT),
                        is_error=is_error)
        self.ensure(ts).tools.append(call)
        return call

    def files(self, paths: list[str], ts: str = "") -> None:
        turn = self.ensure(ts)
        for p in paths:
            if p and p not in turn.files_changed:
                turn.files_changed.append(p)


# ====================== 主路径：SQLite ======================

class CodexStore:
    """读 Codex 的两个 SQLite 库。"""

    def __init__(self, home: Path | None = None) -> None:
        self.home = home or config.CODEX_HOME
        self.state_db = self.home / "state_5.sqlite"
        self.history_db = self.home / "thread_history_1.sqlite"

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def available(self) -> bool:
        return self.state_db.exists() and self.history_db.exists()

    def threads(self) -> dict[str, dict]:
        with self._connect(self.state_db) as con:
            return {r["id"]: dict(r) for r in con.execute("select * from threads")}

    def thread_ids_with_items(self) -> set[str]:
        with self._connect(self.history_db) as con:
            return {r[0] for r in con.execute("select distinct thread_id from thread_items")}

    def parse_thread(self, thread_id: str, meta: dict | None = None) -> Session:
        meta = meta or {}
        kind, parent = _kind_from_source(meta.get("source", ""))
        parent = parent or meta.get("attached_thread_parent_id") or ""
        cwd = meta.get("cwd") or ""
        session = Session(
            source="codex", session_id=thread_id, path=str(self.history_db), kind=kind,
            cwd=cwd, project=normalize_project(cwd),
            title=(meta.get("name") or meta.get("title") or "").strip(),
            started_at=_iso_ms(meta.get("created_at_ms") or (meta.get("created_at") or 0) * 1000),
            ended_at=_iso_ms(meta.get("updated_at_ms") or (meta.get("updated_at") or 0) * 1000),
            model=meta.get("model") or "", git_branch=meta.get("git_branch") or "", parent_id=parent,
        )
        cleaner = Cleaner()
        tb = _Turns(cleaner, review=(kind == "review"))
        with self._connect(self.history_db) as con:
            status = {r["turn_id"]: r["status"] for r in
                      con.execute("select turn_id, status from thread_turns where thread_id=?", (thread_id,))}
            rows = con.execute(
                "select turn_id, item_id, created_at_ms, item_type, item_json from thread_items "
                "where thread_id=? order by rollout_ordinal, rowid", (thread_id,)).fetchall()

        cur_turn_id = None
        exec_cwds: Counter = Counter()
        for r in rows:
            ts = _iso_ms(r["created_at_ms"])
            if r["item_type"] == "commandExecution" and not cwd:
                exec_cwds[json.loads(r["item_json"]).get("cwd") or ""] += 1
            if r["turn_id"] != cur_turn_id:
                # 每个 turn_id 是 Codex 的一轮：一次用户输入加上 Codex 的全部处理
                cur_turn_id = r["turn_id"]
                tb.start(ts)
                if status.get(cur_turn_id) == "interrupted":
                    tb.cur.interrupted = True
            try:
                item = json.loads(r["item_json"])
            except ValueError:
                tb.stats["bad_items"] += 1
                continue
            _apply_item(tb, r["item_type"], item, ts)
            if tb.cur is not None:
                tb.cur.ended_at = ts
                tb.cur.message_ids.append(r["item_id"])
        tb.finish()
        session.turns = tb.turns
        # state_5 里没登记的线程：时间取首末轮，工作目录取命令执行最常用的目录
        if tb.turns:
            session.started_at = session.started_at or tb.turns[0].started_at
            session.ended_at = session.ended_at or tb.turns[-1].ended_at
        exec_cwds.pop("", None)
        if not cwd and exec_cwds:
            session.cwd = exec_cwds.most_common(1)[0][0]
            session.project = normalize_project(session.cwd)
        if not session.title:
            first = next((t.user_text for t in tb.turns if t.user_text), "")
            session.title = first[:40].replace("\n", " ")
        tb.stats["redactions"] = cleaner.redactions
        session.stats = dict(tb.stats)
        return session


def _apply_item(tb: _Turns, itype: str, it: dict, ts: str) -> None:
    """把 thread_items 里的一个条目装进当前轮。"""
    if itype == "userMessage":
        texts, images = [], 0
        for b in it.get("content") or []:
            if b.get("type") == "text":
                texts.append(b.get("text", ""))
            elif b.get("type") in ("image", "localImage"):
                images += 1
        tb.user(texts, images, ts, new_turn_if_answered=False)
    elif itype == "agentMessage":
        tb.agent(it.get("text", ""), it.get("phase"), ts)
    elif itype == "reasoning":
        tb.reasoning(it.get("summary"), it.get("content"), ts)
    elif itype == "commandExecution":
        code = it.get("exitCode")
        tb.tool("命令", it.get("command", ""), it.get("aggregatedOutput") or "",
                is_error=bool(code) or it.get("status") == "failed", ts=ts)
    elif itype == "fileChange":
        changes = it.get("changes") or []
        paths = [c.get("path", "") for c in changes if isinstance(c, dict)]
        diffs = "\n".join(c.get("diff", "") for c in changes if isinstance(c, dict))
        tb.tool("文件改动", ", ".join(paths), diffs, ts=ts)
        tb.files(paths, ts)
    elif itype == "mcpToolCall":
        tb.tool(f"{it.get('server', '')}.{it.get('tool', '')}", it.get("arguments"),
                _mcp_result_text(it.get("result")) if it.get("result") else (it.get("error") or ""),
                is_error=bool(it.get("error")) or it.get("status") == "failed", ts=ts)
    elif itype == "dynamicToolCall":
        res = "\n".join(c.get("text", "") for c in it.get("contentItems") or [] if isinstance(c, dict))
        tb.tool(f"{it.get('namespace', '')}.{it.get('tool', '')}", it.get("arguments"), res,
                is_error=it.get("success") is False, ts=ts)
    elif itype == "webSearch":
        titles = [x.get("title", "") for x in it.get("results") or [] if isinstance(x, dict)]
        tb.tool("网页搜索", it.get("query") or it.get("action"), "\n".join(t for t in titles if t), ts=ts)
    elif itype == "imageView":
        tb.tool("查看图片", it.get("path", ""), ts=ts)
    elif itype == "imageGeneration":
        tb.tool("生成图片", it.get("revisedPrompt", ""), it.get("savedPath") or it.get("failure") or "", ts=ts)
    elif itype in ("collabAgentToolCall", "subAgentActivity"):
        tb.tool("子代理", {k: v for k, v in it.items() if k not in ("type", "id")}, ts=ts)
    elif itype == "contextCompaction":
        tb.stats["compactions"] += 1
    elif itype in ("sleep", "functionCallOutput"):
        pass
    else:
        tb.stats[f"unknown_item:{itype}"] += 1


# ====================== 备用路径：rollout 文件 ======================

def _open_rollout(path: Path):
    if path.suffix == ".zst":
        from compression import zstd   # Python 3.14 标准库
        return zstd.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, encoding="utf-8", errors="replace")


def rollout_thread_id(path: Path) -> str:
    m = _ROLLOUT_ID.search(path.name)
    return m.group(1) if m else path.stem


def parse_rollout(path: str | Path, meta: dict | None = None) -> Session:
    path = Path(path)
    cleaner = Cleaner()
    session = Session(source="codex", session_id=rollout_thread_id(path), path=str(path))
    tb: _Turns | None = None
    pending: dict[str, ToolCall] = {}
    first_ts = last_ts = ""
    bad = 0

    with _open_rollout(path) as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                bad += 1
                continue
            rtype = rec.get("type")
            p = rec.get("payload") or {}
            ts = rec.get("timestamp", "")
            first_ts = first_ts or ts
            last_ts = ts or last_ts

            if rtype == "session_meta":
                session.session_id = p.get("id") or session.session_id
                session.cwd = p.get("cwd") or session.cwd
                kind, parent = _kind_from_source(json.dumps(p["source"]) if isinstance(p.get("source"), dict)
                                                 else str(p.get("source") or ""))
                session.kind = kind
                session.parent_id = p.get("parent_thread_id") or parent
                session.forked_from = p.get("forked_from_id") or ""
                git = p.get("git") or {}
                session.git_branch = git.get("branch", "") if isinstance(git, dict) else ""
                continue
            if tb is None:
                tb = _Turns(cleaner, review=(session.kind == "review"))
            if rtype == "turn_context":
                session.model = p.get("model") or session.model
                session.cwd = session.cwd or p.get("cwd", "")
                continue
            if rtype == "event_msg":
                et = p.get("type")
                if et == "task_started":
                    tb.start(ts)
                elif et == "turn_aborted" and tb.cur is not None:
                    tb.cur.interrupted = True
                elif et == "item_completed":
                    item = p.get("item") or {}
                    if item.get("type") == "FileChange":
                        tb.files(list((item.get("changes") or {}).keys()), ts)
                continue
            if rtype != "response_item":
                continue

            pt = p.get("type")
            if pt == "message":
                role = p.get("role")
                if role == "user":
                    texts = [b.get("text", "") for b in p.get("content") or [] if b.get("type") == "input_text"]
                    images = sum(1 for b in p.get("content") or [] if b.get("type") == "input_image")
                    tb.user(texts, images, ts, new_turn_if_answered=True)
                elif role == "assistant":
                    text = "\n".join(b.get("text", "") for b in p.get("content") or []
                                     if b.get("type") == "output_text")
                    tb.agent(text, p.get("phase"), ts)
            elif pt == "reasoning":
                tb.reasoning(p.get("summary"), p.get("content"), ts)
            elif pt in ("function_call", "custom_tool_call"):
                call = tb.tool(p.get("name", ""), p.get("arguments") if pt == "function_call" else p.get("input"),
                               ts=ts, call_id=p.get("call_id", ""))
                if call.call_id:
                    pending[call.call_id] = call
            elif pt in ("function_call_output", "custom_tool_call_output"):
                call = pending.get(p.get("call_id", ""))
                if call is not None:
                    out = p.get("output")
                    if isinstance(out, list):
                        out = "\n".join(b.get("text", "") for b in out if isinstance(b, dict))
                    elif isinstance(out, dict):
                        out = out.get("content") or brief_json(out, config.TOOL_RESULT_LIMIT * 4)
                    call.result = cleaner.clean(str(out or ""), config.TOOL_RESULT_LIMIT)
            elif isinstance(pt, str) and pt.endswith("_call"):
                tb.tool(pt, {k: v for k, v in p.items() if k not in ("type", "id", "status")}, ts=ts)
            if tb.cur is not None:
                tb.cur.ended_at = ts
                if p.get("id"):
                    tb.cur.message_ids.append(p["id"])

    if tb is None:
        tb = _Turns(cleaner, review=False)
    tb.finish()
    session.turns = tb.turns
    session.project = normalize_project(session.cwd)
    session.started_at, session.ended_at = first_ts, last_ts
    meta = meta or {}
    first = next((t.user_text for t in tb.turns if t.user_text), "")
    session.title = (meta.get("name") or meta.get("title") or first[:40]).replace("\n", " ").strip()
    tb.stats["bad_lines"] = bad
    tb.stats["redactions"] = cleaner.redactions
    session.stats = dict(tb.stats)
    return session


def discover_rollouts(home: Path | None = None) -> dict[str, Path]:
    """线程 id → rollout 文件。同一线程既有 .jsonl 又有 .zst 时取未压缩的。"""
    home = home or config.CODEX_HOME
    out: dict[str, Path] = {}
    for d in (home / "sessions", home / "archived_sessions"):
        if not d.exists():
            continue
        for f in d.rglob("rollout-*.jsonl*"):
            if not (f.name.endswith(".jsonl") or f.name.endswith(".jsonl.zst")):
                continue
            tid = rollout_thread_id(f)
            if tid not in out or out[tid].suffix == ".zst":
                out[tid] = f
    return out


def iter_sessions(home: Path | None = None):
    """遍历全部 Codex 会话：SQLite 里有条目的走主路径，其余有 rollout 文件的走备用路径。"""
    store = CodexStore(home)
    metas: dict[str, dict] = {}
    with_items: set[str] = set()
    if store.available():
        metas = store.threads()
        with_items = store.thread_ids_with_items()
        for tid in sorted(with_items):
            yield store.parse_thread(tid, metas.get(tid))
    for tid, f in sorted(discover_rollouts(home).items()):
        if tid in with_items:
            continue
        try:
            yield parse_rollout(f, metas.get(tid))
        except (OSError, EOFError, ValueError) as e:
            # 文件损坏或压缩包不完整：记一条空会话，标题写明原因，统计里能看到
            yield Session(source="codex", session_id=tid, path=str(f), title=f"[读取失败] {str(e)[:120]}",
                          stats={"read_error": 1})
