import json
import sqlite3

from mergechat.sources import codex

TID = "01a00000-0000-7000-8000-000000000001"
GID = "01a00000-0000-7000-8000-000000000002"
RID = "01a00000-0000-7000-8000-000000000003"


def _make_home(tmp_path):
    home = tmp_path / ".codex"
    home.mkdir()
    st = sqlite3.connect(home / "state_5.sqlite")
    st.execute("create table threads (id text, rollout_path text, created_at int, updated_at int, source text, "
               "cwd text, title text, name text, model text, git_branch text, created_at_ms int, "
               "updated_at_ms int, attached_thread_parent_id text)")
    st.execute("insert into threads values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (TID, "", 1, 2, "vscode", "\\\\?\\F:\\Demo", "演示线程", None, "gpt-x", "main", 1000, 2000, None))
    st.execute("insert into threads values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (GID, "", 1, 2, '{"subagent":{"other":"guardian"}}', "F:\\Demo", "", None, "", "", 0, 0, None))
    st.commit()
    st.close()

    th = sqlite3.connect(home / "thread_history_1.sqlite")
    th.execute("create table thread_items (thread_id text, turn_id text, item_id text, rollout_ordinal int, "
               "created_at_ms int, item_json text, item_type text)")
    th.execute("create table thread_turns (thread_id text, turn_id text, status text)")
    items = [
        ("turn1", "i1", {"type": "userMessage", "content": [
            {"type": "text", "text": "# Files mentioned by the user:\n\n## a.png: x\n\n## My request:\n看下这个报错"},
            {"type": "localImage", "path": "x.png"}]}),
        ("turn1", "i2", {"type": "reasoning", "summary": ["**Checking the traceback**"], "content": []}),
        ("turn1", "i3", {"type": "reasoning", "summary": [], "content": []}),
        ("turn1", "i4", {"type": "agentMessage", "text": "我先跑一下测试。", "phase": "commentary"}),
        ("turn1", "i5", {"type": "commandExecution", "command": "pytest", "aggregatedOutput": "1 failed",
                         "exitCode": 1, "status": "completed", "cwd": "F:\\Demo"}),
        ("turn1", "i6", {"type": "fileChange", "status": "completed", "changes": [
            {"path": "F:\\Demo\\a.py", "kind": {"type": "update"}, "diff": "@@ -1 +1 @@\n-x\n+y"}]}),
        ("turn1", "i7", {"type": "agentMessage", "text": "修好了。", "phase": "final_answer"}),
        ("turn2", "i8", {"type": "userMessage", "content": [{"type": "text", "text": "继续"}]}),
        ("turn2", "i9", {"type": "agentMessage", "text": "好", "phase": "final_answer"}),
        ("turn2", "i10", {"type": "mysteryItem"}),
    ]
    for n, (turn, iid, it) in enumerate(items):
        th.execute("insert into thread_items values (?,?,?,?,?,?,?)",
                   (TID, turn, iid, n, 1_000_000 + n, json.dumps(it, ensure_ascii=False), it["type"]))
    th.execute("insert into thread_turns values (?,?,?)", (TID, "turn2", "interrupted"))
    th.commit()
    th.close()
    return home


def _write_rollout(home):
    d = home / "sessions" / "2026" / "12" / "01"
    d.mkdir(parents=True)
    lines = [
        {"type": "session_meta", "timestamp": "t0", "payload": {
            "id": RID, "cwd": "\\\\?\\F:\\Demo", "source": "vscode", "forked_from_id": TID, "git": {"branch": "dev"}}},
        {"type": "turn_context", "timestamp": "t0", "payload": {"model": "gpt-y", "cwd": "F:\\Demo"}},
        {"type": "event_msg", "timestamp": "t1", "payload": {"type": "task_started"}},
        {"type": "response_item", "timestamp": "t1", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "# AGENTS.md instructions for F:\\Demo\n<INSTRUCTIONS>x</INSTRUCTIONS>"},
            {"type": "input_text", "text": "<environment_context>cwd</environment_context>"}]}},
        {"type": "response_item", "timestamp": "t1", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": "帮我加个测试"}]}},
        {"type": "response_item", "timestamp": "t2", "payload": {
            "type": "reasoning", "id": "rs1", "summary": [{"type": "summary_text", "text": "**Planning tests**"}],
            "encrypted_content": "gAAAA"}},
        {"type": "response_item", "timestamp": "t2", "payload": {
            "type": "custom_tool_call", "id": "c1", "call_id": "call1", "name": "exec", "input": "run('pytest')"}},
        {"type": "response_item", "timestamp": "t3", "payload": {
            "type": "custom_tool_call_output", "call_id": "call1", "output": [{"type": "input_text", "text": "ok"}]}},
        {"type": "response_item", "timestamp": "t3", "payload": {
            "type": "message", "role": "assistant", "id": "m1", "phase": "final_answer",
            "content": [{"type": "output_text", "text": "加好了"}]}},
        {"type": "event_msg", "timestamp": "t3", "payload": {"type": "turn_aborted"}},
    ]
    body = "\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n"
    from compression import zstd
    path = d / f"rollout-2026-12-01T00-00-00-{RID}.jsonl.zst"
    path.write_bytes(zstd.compress(body.encode("utf-8")))
    return path


def test_parse_thread_from_sqlite(tmp_path):
    home = _make_home(tmp_path)
    store = codex.CodexStore(home)
    meta = store.threads()
    s = store.parse_thread(TID, meta[TID])
    assert s.kind == "main" and s.title == "演示线程" and s.project == "f:\\demo" and s.model == "gpt-x"
    t0, t1 = s.turns
    assert t0.user_text == "看下这个报错\n[图片]"
    assert t0.thinking == ["**Checking the traceback**"]
    assert t0.commentary == ["我先跑一下测试。"] and t0.answer == ["修好了。"]
    assert [x.name for x in t0.tools] == ["命令", "文件改动"] and t0.tools[0].is_error
    assert t0.files_changed == ["F:\\Demo\\a.py"]
    assert t1.user_text == "继续" and t1.interrupted
    assert s.stats["reasoning_items"] == 2 and s.stats["reasoning_with_text"] == 1
    assert s.stats["unknown_item:mysteryItem"] == 1


def test_guardian_is_review(tmp_path):
    home = _make_home(tmp_path)
    store = codex.CodexStore(home)
    assert codex._kind_from_source(store.threads()[GID]["source"]) == ("review", "")
    assert codex._kind_from_source('{"subagent":{"thread_spawn":{"parent_thread_id":"p1"}}}') == ("subagent", "p1")


def test_rollout_fallback_zst(tmp_path):
    home = _make_home(tmp_path)
    path = _write_rollout(home)
    s = codex.parse_rollout(path)
    assert s.session_id == RID and s.forked_from == TID and s.model == "gpt-y" and s.git_branch == "dev"
    (t,) = s.turns
    assert t.user_text == "帮我加个测试"
    assert t.thinking == ["**Planning tests**"] and t.answer == ["加好了"]
    assert t.tools[0].name == "exec" and t.tools[0].result == "ok" and t.interrupted


def test_iter_sessions_prefers_sqlite(tmp_path):
    home = _make_home(tmp_path)
    _write_rollout(home)
    got = {s.session_id: s for s in codex.iter_sessions(home)}
    # TID 走 SQLite；RID 只有 rollout 文件，走备用路径；GID 没有条目也没有文件，不出现
    assert set(got) == {TID, RID}
    assert got[TID].path.endswith("thread_history_1.sqlite")
    assert got[RID].path.endswith(".zst")
