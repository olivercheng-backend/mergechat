"""Claude Code 会话解析。

数据位置：<CLAUDE_HOME>\\projects\\<项目目录名>\\<会话id>.jsonl，
子代理：<CLAUDE_HOME>\\projects\\<项目目录名>\\<会话id>\\subagents\\*.jsonl。

每行一条记录，和对话有关的是 type 为 user / assistant 的记录：
- assistant 记录一般一条只带一个内容块：text（回复）、thinking（思考）、tool_use（工具调用）；
- user 记录有三种：用户真正输入的话、工具结果（tool_result）、客户端注入的内容（isMeta、system-reminder 等）。
另外 ai-title / custom-title 记录给出会话标题。
"""

import json
from collections import Counter
from pathlib import Path

from mergechat import config
from mergechat.clean import Cleaner, brief_json, claude_slash_command, strip_claude_injected
from mergechat.model import Session, ToolCall, Turn, normalize_project

# 会改文件的工具，参数里的路径记进“改动的文件”
_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_INTERRUPTED = "[Request interrupted by user"


class _Builder:
    """按记录顺序组装 Turn。"""

    def __init__(self, cleaner: Cleaner) -> None:
        self.cleaner = cleaner
        self.turns: list[Turn] = []
        self.cur: Turn | None = None
        self.texts: list[tuple[str, int]] = []   # 当前轮的助手文字，以及出现时已有几个工具调用
        self.pending: dict[str, ToolCall] = {}   # tool_use_id → 工具调用，等工具结果回来

    def start(self, kind: str, user_text: str, ts: str) -> Turn:
        self.finish()
        self.cur = Turn(index=len(self.turns), kind=kind, user_text=user_text, started_at=ts, ended_at=ts)
        return self.cur

    def ensure(self, ts: str) -> Turn:
        # 助手先开口（比如压缩续接后），没有用户消息也要有一轮来装
        return self.cur or self.start("normal", "", ts)

    def finish(self) -> None:
        t = self.cur
        if t is None:
            return
        n_tools = len(t.tools)
        for text, tools_before in self.texts:
            # 最后一次工具调用之后的文字是最终回答，之前的是过程说明
            (t.answer if tools_before == n_tools else t.commentary).append(text)
        if not t.is_empty:
            self.turns.append(t)
        self.cur, self.texts, self.pending = None, [], {}


def _blocks(content) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def _tool_result_text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for b in _blocks(content):
        if b.get("type") == "text":
            parts.append(b.get("text", ""))
        elif b.get("type") == "image":
            parts.append("[图片]")
    return "\n".join(parts)


def parse_file(path: str | Path, kind: str = "main", parent_id: str = "", session_id: str = "") -> Session:
    path = Path(path)
    cleaner = Cleaner()
    b = _Builder(cleaner)
    stats: Counter = Counter()
    cwds: Counter = Counter()
    session = Session(source="claude", session_id=path.stem, path=str(path), kind=kind, parent_id=parent_id)
    title_ai = title_custom = ""
    first_ts = last_ts = ""

    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                stats["bad_lines"] += 1
                continue
            rtype = rec.get("type")
            if rtype == "custom-title":
                title_custom = rec.get("customTitle") or title_custom
                continue
            if rtype == "ai-title":
                title_ai = rec.get("aiTitle") or title_ai
                continue
            if rtype not in ("user", "assistant"):
                continue

            ts = rec.get("timestamp", "")
            first_ts = first_ts or ts
            last_ts = ts or last_ts
            if rec.get("cwd"):
                cwds[rec["cwd"]] += 1
            if rec.get("gitBranch") and not session.git_branch:
                session.git_branch = rec["gitBranch"]
            # 会话 id 以文件名为准：子代理文件里的 sessionId 是主会话的，同名文件还要加后缀（见 discover）

            msg = rec.get("message") or {}
            if rtype == "assistant":
                _on_assistant(b, rec, msg, ts, session, stats)
            else:
                _on_user(b, rec, msg, ts, stats)

            if b.cur is not None:
                b.cur.ended_at = ts or b.cur.ended_at
                if rec.get("uuid"):
                    b.cur.message_ids.append(rec["uuid"])

    b.finish()
    session.session_id = session_id or path.stem
    session.turns = b.turns
    session.cwd = cwds.most_common(1)[0][0] if cwds else ""
    session.project = normalize_project(session.cwd)
    session.started_at, session.ended_at = first_ts, last_ts
    first_user = next((t.user_text for t in b.turns if t.user_text and t.kind == "normal"), "")
    session.title = title_custom or title_ai or first_user[:40].replace("\n", " ")
    stats["redactions"] = cleaner.redactions
    session.stats = dict(stats)
    return session


def _on_assistant(b: _Builder, rec: dict, msg: dict, ts: str, session: Session, stats: Counter) -> None:
    model = msg.get("model") or ""
    if model and not model.startswith("<"):
        session.model = model
    turn = b.ensure(ts)
    for blk in _blocks(msg.get("content")):
        t = blk.get("type")
        if t == "text":
            text = b.cleaner.clean(blk.get("text", ""), config.ASSISTANT_TEXT_LIMIT)
            if text.strip():
                b.texts.append((text, len(turn.tools)))
        elif t == "thinking":
            stats["thinking_blocks"] += 1
            text = (blk.get("thinking") or "").strip()
            if text:
                stats["thinking_with_text"] += 1
                turn.thinking.append(b.cleaner.clean(text, config.THINKING_LIMIT))
        elif t == "tool_use":
            stats["tool_calls"] += 1
            inp = blk.get("input") or {}
            call = ToolCall(name=blk.get("name", ""), call_id=blk.get("id", ""),
                            args=b.cleaner.clean(brief_json(inp, config.TOOL_ARGS_LIMIT * 4), config.TOOL_ARGS_LIMIT))
            turn.tools.append(call)
            if call.call_id:
                b.pending[call.call_id] = call
            if call.name in _EDIT_TOOLS and isinstance(inp, dict):
                fp = inp.get("file_path") or inp.get("notebook_path")
                if fp and fp not in turn.files_changed:
                    turn.files_changed.append(fp)


def _on_user(b: _Builder, rec: dict, msg: dict, ts: str, stats: Counter) -> None:
    if rec.get("isCompactSummary"):
        # 上下文压缩后的续接摘要：内容本身很有价值（是前面讨论的浓缩），单独成一轮
        text = _tool_result_text(msg.get("content"))
        turn = b.start("summary", "[上下文压缩后的续接摘要]", ts)
        b.texts.append((b.cleaner.clean(text, config.ASSISTANT_TEXT_LIMIT), 0))
        stats["compact_summaries"] += 1
        return
    if rec.get("isMeta"):
        stats["meta_skipped"] += 1
        return

    user_parts: list[str] = []
    images = 0
    kind = "normal"
    for blk in _blocks(msg.get("content")):
        t = blk.get("type")
        if t == "tool_result":
            call = b.pending.get(blk.get("tool_use_id", ""))
            if call is not None:
                call.result = b.cleaner.clean(_tool_result_text(blk.get("content")), config.TOOL_RESULT_LIMIT)
                call.is_error = bool(blk.get("is_error"))
        elif t in ("image", "document"):
            images += 1
        elif t == "text":
            raw = blk.get("text", "")
            if raw.lstrip().startswith(_INTERRUPTED):
                if b.cur is not None:
                    b.cur.interrupted = True
                continue
            if raw.lstrip().startswith("<local-command-stdout>") or raw.lstrip().startswith("<local-command-stderr>"):
                continue
            cmd = claude_slash_command(raw)
            if cmd is not None:
                user_parts.append(cmd)
                continue
            if raw.lstrip().startswith("<task-notification>"):
                kind = "notice"
                user_parts.append("[后台任务通知] " + raw.strip())
                continue
            text = strip_claude_injected(raw)
            if text:
                user_parts.append(text)

    if user_parts:
        text = "\n".join(user_parts) + ("\n[图片]" * images if images else "")
        b.start(kind, b.cleaner.clean(text, config.USER_TEXT_LIMIT), ts)
        stats["user_messages"] += 1


def discover(projects_dir: Path | None = None) -> list[tuple[Path, str, str, str]]:
    """列出全部会话文件：(路径, 类型, 父会话 id, 会话 id)。

    会话中途换了工作目录时，Claude Code 会在另一个项目目录下写一个同名文件。同名文件里修改时间最早的
    保留原 id，其余的加上“@项目目录名”，两份都进索引（重复的消息在建索引时去重）。
    """
    root = projects_dir or config.CLAUDE_PROJECTS
    out: list[tuple[Path, str, str, str]] = []
    if not root.exists():
        return out
    mains: dict[str, list[Path]] = {}
    for proj in sorted(p for p in root.iterdir() if p.is_dir()):
        for f in sorted(proj.glob("*.jsonl")):
            mains.setdefault(f.stem, []).append(f)
        for f in sorted(proj.glob("*/subagents/*.jsonl")):
            out.append((f, "subagent", f.parent.parent.name, f.stem))
    for stem, files in mains.items():
        files.sort(key=lambda p: (p.stat().st_mtime_ns, str(p)))
        for i, f in enumerate(files):
            out.append((f, "main", "", stem if i == 0 else f"{stem}@{f.parent.name}"))
    return out
