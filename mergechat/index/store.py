"""索引库：一个 SQLite 文件，存清洗后的会话和全文索引。

表：
- sources   每个数据来源（一个 Claude 文件 / 一个 Codex 线程 / 一个 rollout 文件）的指纹，用来判断要不要重新解析；
- sessions  会话元数据；
- turns     每一轮的清洗后内容（列表字段存 JSON）；dup=1 表示是分叉 / 续接复制出来的重复轮，不参与搜索；
- msg_ids   原始消息 id → 最早出现它的轮，用来判断重复；
- turns_fts 全文索引（只存切分后的片段，不存原文，原文在 turns 里），rowid 对应 turns.id。

原始会话文件被删掉（比如 Claude Code 到期清理）时，索引里的会话保留，这样旧聊天仍然搜得到。
"""

import json
import sqlite3
import threading
from dataclasses import asdict
from pathlib import Path

from mergechat import config
from mergechat.index.terms import index_terms
from mergechat.model import Session, ToolCall, Turn

SCHEMA_VERSION = "1"

_SCHEMA = """
create table if not exists meta (key text primary key, value text);
create table if not exists sources (key text primary key, fingerprint text, updated_at text);
create table if not exists sessions (
    id integer primary key,
    source text not null, session_id text not null, kind text, cwd text, project text, title text,
    started_at text, ended_at text, model text, git_branch text, parent_id text, forked_from text,
    path text, n_turns integer, stats text, src_key text,
    unique (source, session_id)
);
create index if not exists sessions_ended on sessions (ended_at);
create index if not exists sessions_src on sessions (src_key);
create table if not exists turns (
    id integer primary key,
    session_rowid integer not null references sessions (id),
    idx integer, kind text, started_at text, ended_at text, interrupted integer, dup integer default 0,
    user_text text, answer text, commentary text, thinking text, tools text, files text
);
create index if not exists turns_session on turns (session_rowid, idx);
create table if not exists msg_ids (msg_id text primary key, turn_id integer);
create virtual table if not exists turns_fts using fts5(
    user, answer, process, thinking, tools,
    content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 2'
);
"""


def _tools_text(tools: list[ToolCall]) -> str:
    return "\n".join(f"{t.name} {t.args} {t.result}" for t in tools)


class IndexStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or (config.INDEX_DIR / "mergechat.sqlite"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.write_lock = threading.Lock()   # 同一进程里只允许一个写入方
        with self.connect() as con:
            con.executescript(_SCHEMA)
            con.execute("insert or ignore into meta values ('schema_version', ?)", (SCHEMA_VERSION,))

    def connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("pragma journal_mode=wal")
        con.execute("pragma synchronous=normal")
        return con

    # ---------------- 写入 ----------------

    def fingerprints(self, con: sqlite3.Connection) -> dict[str, str]:
        return {r["key"]: r["fingerprint"] for r in con.execute("select key, fingerprint from sources")}

    def set_fingerprint(self, con: sqlite3.Connection, key: str, fp: str, now: str) -> None:
        con.execute("insert into sources values (?,?,?) on conflict(key) do update set fingerprint=excluded.fingerprint,"
                    " updated_at=excluded.updated_at", (key, fp, now))

    def upsert_session(self, con: sqlite3.Connection, s: Session, src_key: str) -> None:
        """写入一个会话：先删掉它旧的轮次，再整批写入新的。"""
        row = con.execute("select id from sessions where source=? and session_id=?",
                          (s.source, s.session_id)).fetchone()
        if row:
            sid = row["id"]
            self._delete_turns(con, sid)
            con.execute(
                "update sessions set kind=?, cwd=?, project=?, title=?, started_at=?, ended_at=?, model=?,"
                " git_branch=?, parent_id=?, forked_from=?, path=?, n_turns=?, stats=?, src_key=? where id=?",
                (s.kind, s.cwd, s.project, s.title, s.started_at, s.ended_at, s.model, s.git_branch, s.parent_id,
                 s.forked_from, s.path, len(s.turns), json.dumps(s.stats, ensure_ascii=False), src_key, sid))
        else:
            sid = con.execute(
                "insert into sessions (source, session_id, kind, cwd, project, title, started_at, ended_at, model,"
                " git_branch, parent_id, forked_from, path, n_turns, stats, src_key)"
                " values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (s.source, s.session_id, s.kind, s.cwd, s.project, s.title, s.started_at, s.ended_at, s.model,
                 s.git_branch, s.parent_id, s.forked_from, s.path, len(s.turns),
                 json.dumps(s.stats, ensure_ascii=False), src_key)).lastrowid

        for t in s.turns:
            self._insert_turn(con, sid, t)

    def _delete_turns(self, con: sqlite3.Connection, sid: int) -> None:
        ids = [r[0] for r in con.execute("select id from turns where session_rowid=?", (sid,))]
        for tid in ids:
            con.execute("delete from turns_fts where rowid=?", (tid,))
        con.execute("delete from msg_ids where turn_id in (select id from turns where session_rowid=?)", (sid,))
        con.execute("delete from turns where session_rowid=?", (sid,))

    def _insert_turn(self, con: sqlite3.Connection, sid: int, t: Turn) -> None:
        # 这一轮的消息 id 全都已经属于别的轮：是分叉 / 续接复制出来的，标记重复，不进全文索引
        ids = [i for i in dict.fromkeys(t.message_ids) if i]
        dup = 0
        if ids:
            q = ",".join("?" * len(ids))
            known = con.execute(f"select count(*) from msg_ids where msg_id in ({q})", ids).fetchone()[0]
            dup = int(known == len(ids))
        tid = con.execute(
            "insert into turns (session_rowid, idx, kind, started_at, ended_at, interrupted, dup, user_text, answer,"
            " commentary, thinking, tools, files) values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, t.index, t.kind, t.started_at, t.ended_at, int(t.interrupted), dup, t.user_text,
             json.dumps(t.answer, ensure_ascii=False), json.dumps(t.commentary, ensure_ascii=False),
             json.dumps(t.thinking, ensure_ascii=False),
             json.dumps([asdict(x) for x in t.tools], ensure_ascii=False),
             json.dumps(t.files_changed, ensure_ascii=False))).lastrowid
        con.executemany("insert or ignore into msg_ids values (?, ?)", [(i, tid) for i in ids])
        if not dup:
            con.execute(
                "insert into turns_fts (rowid, user, answer, process, thinking, tools) values (?,?,?,?,?,?)",
                (tid, index_terms(t.user_text), index_terms("\n".join(t.answer)),
                 index_terms("\n".join(t.commentary)), index_terms("\n".join(t.thinking)),
                 index_terms(_tools_text(t.tools))))


def row_turn(r: sqlite3.Row) -> Turn:
    """turns 表的一行还原成 Turn。"""
    return Turn(
        index=r["idx"], kind=r["kind"], started_at=r["started_at"] or "", ended_at=r["ended_at"] or "",
        user_text=r["user_text"] or "", answer=json.loads(r["answer"] or "[]"),
        commentary=json.loads(r["commentary"] or "[]"), thinking=json.loads(r["thinking"] or "[]"),
        tools=[ToolCall(**x) for x in json.loads(r["tools"] or "[]")],
        files_changed=json.loads(r["files"] or "[]"), interrupted=bool(r["interrupted"]))
