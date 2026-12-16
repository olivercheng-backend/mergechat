"""增量扫描：找出有变化的数据来源，只重新解析这些。

指纹：
- Claude 会话文件、Codex rollout 文件：修改时间 + 大小；
- Codex SQLite 线程：条目数 + 最大序号 + 最后条目时间 + 线程标题（改名也要更新）。

第一次全量建索引按会话开始时间排序写入，保证原始会话先入库，分叉 / 续接复制的轮次被识别成重复。
"""

import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from mergechat import config
from mergechat.index.store import IndexStore
from mergechat.model import Session
from mergechat.sources import claude, codex

log = logging.getLogger("mergechat")


def _file_fp(p: Path) -> str:
    st = p.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _pending(fps: dict[str, str], claude_home: Path | None, codex_home: Path | None):
    """列出要重新解析的来源：[(来源键, 新指纹, 解析函数)]。"""
    todo = []
    for path, kind, parent, sid in claude.discover(claude_home / "projects" if claude_home else None):
        key = f"claude:{path}"
        try:
            fp = _file_fp(path)
        except OSError:
            continue
        if fps.get(key) != fp:
            todo.append((key, fp, lambda p=path, k=kind, pa=parent, i=sid:
                         claude.parse_file(p, kind=k, parent_id=pa, session_id=i)))

    store = codex.CodexStore(codex_home)
    with_items: set[str] = set()
    metas: dict[str, dict] = {}
    if store.available():
        metas = store.threads()
        with store._connect(store.history_db) as con:
            rows = con.execute("select thread_id, count(*), max(rollout_ordinal), max(created_at_ms)"
                               " from thread_items group by thread_id").fetchall()
        for tid, n, mx, last in rows:
            with_items.add(tid)
            m = metas.get(tid, {})
            fp = f"{n}:{mx}:{last}:{m.get('name') or m.get('title') or ''}"
            key = f"codex-thread:{tid}"
            if fps.get(key) != fp:
                todo.append((key, fp, lambda t=tid: store.parse_thread(t, metas.get(t))))

    for tid, path in codex.discover_rollouts(codex_home).items():
        if tid in with_items:
            continue
        key = f"codex-rollout:{path}"
        try:
            fp = _file_fp(path)
        except OSError:
            continue
        if fps.get(key) != fp:
            todo.append((key, fp, lambda p=path, t=tid: codex.parse_rollout(p, metas.get(t))))
    return todo


def scan(index: IndexStore, claude_home: Path | None = None, codex_home: Path | None = None,
         progress: bool = False) -> dict:
    """扫描一遍，返回本次更新的统计。"""
    t0 = time.time()
    with index.write_lock:
        with index.connect() as con:
            todo = _pending(index.fingerprints(con), claude_home, codex_home)
        if not todo:
            return {"changed": 0, "seconds": round(time.time() - t0, 1)}

        # 先全部解析，再按开始时间顺序写入
        parsed: list[tuple[str, str, Session]] = []
        failed = 0
        for i, (key, fp, parse) in enumerate(todo, 1):
            try:
                parsed.append((key, fp, parse()))
            except Exception:   # 单个来源坏了不影响其他来源
                failed += 1
                log.exception("解析失败：%s", key)
            if progress and i % 100 == 0:
                print(f"  已解析 {i}/{len(todo)}", flush=True)
        parsed.sort(key=lambda x: x[2].started_at or "")

        now = _now()
        turns = 0
        con = index.connect()
        try:
            for i, (key, fp, s) in enumerate(parsed, 1):
                with con:   # 每个会话一个事务，中途中断也不会留下半个会话
                    index.upsert_session(con, s, key)
                    index.set_fingerprint(con, key, fp, now)
                turns += len(s.turns)
                if progress and i % 100 == 0:
                    print(f"  已写入 {i}/{len(parsed)}", flush=True)
            with con:
                con.execute("insert into meta values ('last_scan', ?) on conflict(key) do update set value=excluded.value",
                            (now,))
        finally:
            con.close()
    return {"changed": len(parsed), "failed": failed, "turns": turns, "seconds": round(time.time() - t0, 1)}


def default_index() -> IndexStore:
    return IndexStore(config.INDEX_DIR / "mergechat.sqlite")
