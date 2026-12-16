"""索引、四个工具、MCP 协议的测试：用模拟的 Claude 和 Codex 数据建一个临时索引。"""

import json
import os
import sqlite3
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from mergechat import server, tools
from mergechat.index.indexer import scan
from mergechat.index.store import IndexStore
from mergechat.index.terms import index_terms, match_expr

CSID = "aaaaaaaa-0000-0000-0000-000000000001"
TID = "01a00000-0000-7000-8000-00000000000a"
FORK = "01a00000-0000-7000-8000-00000000000b"


def _claude(home):
    proj = home / "projects" / "F--Demo"
    proj.mkdir(parents=True)
    recs = [
        {"type": "user", "sessionId": CSID, "cwd": "F:\\Demo", "timestamp": "2026-12-01T01:00:00Z", "uuid": "c1",
         "message": {"role": "user", "content": "温湿度监测的报警阈值怎么定？"}},
        {"type": "assistant", "sessionId": CSID, "cwd": "F:\\Demo", "timestamp": "2026-12-01T01:00:05Z", "uuid": "c2",
         "message": {"role": "assistant", "content": [{"type": "thinking", "thinking": "先看历史数据的分布"}]}},
        {"type": "assistant", "sessionId": CSID, "cwd": "F:\\Demo", "timestamp": "2026-12-01T01:00:09Z", "uuid": "c3",
         "message": {"role": "assistant", "content": [{"type": "text", "text": "按三倍标准差定上下限。"}]}},
    ]
    (proj / f"{CSID}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs), encoding="utf-8")


def _codex(home):
    home.mkdir(parents=True)
    st = sqlite3.connect(home / "state_5.sqlite")
    st.execute("create table threads (id text, source text, cwd text, title text, name text, model text,"
               " created_at_ms int, updated_at_ms int)")
    st.execute("insert into threads values (?,?,?,?,?,?,?,?)",
               (TID, "vscode", "\\\\?\\F:\\Demo", "工艺流程页面", None, "gpt-x", 1790000000000, 1790000100000))
    st.execute("insert into threads values (?,?,?,?,?,?,?,?)",
               (FORK, "vscode", "F:\\Demo", "分叉出来的", None, "gpt-x", 1790000200000, 1790000300000))
    st.commit()
    st.close()
    th = sqlite3.connect(home / "thread_history_1.sqlite")
    th.execute("create table thread_items (thread_id text, turn_id text, item_id text, rollout_ordinal int,"
               " created_at_ms int, item_json text, item_type text)")
    th.execute("create table thread_turns (thread_id text, turn_id text, status text)")
    rows = [
        (TID, "t1", "i1", {"type": "userMessage", "content": [{"type": "text", "text": "生产数据页面被你弄没了"}]}),
        (TID, "t1", "i2", {"type": "reasoning", "summary": ["**Restoring production page**"], "content": []}),
        (TID, "t1", "i3", {"type": "agentMessage", "text": "已恢复生产数据页面。", "phase": "final_answer"}),
        # 分叉线程复制了父线程的条目（同样的 item_id），另外有自己的新一轮
        (FORK, "t1", "i1", {"type": "userMessage", "content": [{"type": "text", "text": "生产数据页面被你弄没了"}]}),
        (FORK, "t1", "i3", {"type": "agentMessage", "text": "已恢复生产数据页面。", "phase": "final_answer"}),
        (FORK, "t2", "i9", {"type": "userMessage", "content": [{"type": "text", "text": "再加一个工艺流程页"}]}),
    ]
    for n, (tid, turn, iid, it) in enumerate(rows):
        th.execute("insert into thread_items values (?,?,?,?,?,?,?)",
                   (tid, turn, iid, n, 1790000000000 + n * 1000, json.dumps(it, ensure_ascii=False), it["type"]))
    th.commit()
    th.close()


@pytest.fixture()
def index(tmp_path):
    _claude(tmp_path / "claude")
    _codex(tmp_path / "codex")
    idx = IndexStore(tmp_path / "index" / "t.sqlite")
    r = scan(idx, claude_home=tmp_path / "claude", codex_home=tmp_path / "codex")
    assert r["changed"] == 3 and r["failed"] == 0
    idx.homes = (tmp_path / "claude", tmp_path / "codex")
    return idx


def test_terms():
    assert index_terms("温湿度监测 RAG检索") == "温湿 湿度 度监 监测 rag 检索"
    assert match_expr("温湿度 RAG检索") == '"温湿 湿度" AND "rag" AND "检索"'


def test_search_both_sides(index):
    out = tools.search_sessions(index, "温湿度")
    assert "[Claude]" in out and CSID in out and "三倍标准差" in out
    out = tools.search_sessions(index, "生产数据 弄没了", source="codex")
    assert TID in out and "已恢复生产数据页面" in out
    # 分叉线程里复制来的那一轮是重复轮，不重复出现
    assert FORK not in out
    assert "没有找到" in tools.search_sessions(index, "完全不存在的词组")


def test_search_thinking_and_filters(index):
    assert "Restoring" in tools.search_sessions(index, "Restoring production")
    assert "没有找到" in tools.search_sessions(index, "Restoring production", include_thinking=False)
    assert "没有找到" in tools.search_sessions(index, "温湿度", source="codex")
    assert CSID in tools.search_sessions(index, "温湿度", project="f:\\demo")


def test_list_and_read(index):
    out = tools.list_sessions(index)
    assert "共 3 个会话" in out and "工艺流程页面" in out
    out = tools.read_session(index, TID)
    assert "【用户】\n生产数据页面被你弄没了" in out and "【思考】" in out and "【回答】" in out
    assert "多个会话" in tools.read_session(index, TID[:12])   # 前缀对应两个会话时要求给完整 id
    assert "工艺流程" in tools.read_session(index, CSID[:8]) or "温湿度" in tools.read_session(index, CSID[:8])
    assert "找不到" in tools.read_session(index, "zzzzzzzz")


def test_incremental_scan(index):
    claude_home, codex_home = index.homes
    assert scan(index, claude_home=claude_home, codex_home=codex_home)["changed"] == 0
    f = next((claude_home / "projects" / "F--Demo").glob("*.jsonl"))
    with open(f, "a", encoding="utf-8") as fh:
        fh.write("\n" + json.dumps({"type": "user", "sessionId": CSID, "cwd": "F:\\Demo", "timestamp": "2026-12-01T02:00:00Z",
                                    "uuid": "c4", "message": {"role": "user", "content": "露点温度也加上"}},
                                   ensure_ascii=False))
    os.utime(f, None)
    assert scan(index, claude_home=claude_home, codex_home=codex_home)["changed"] == 1
    assert "露点温度" in tools.search_sessions(index, "露点")


def test_protocol(index):
    init = server.handle_message(index, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                         "params": {"protocolVersion": "2025-06-18", "capabilities": {}}})
    assert init["result"]["protocolVersion"] == "2025-06-18" and "tools" in init["result"]["capabilities"]
    assert server.handle_message(index, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [t["name"] for t in server.handle_message(index, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
             ["result"]["tools"]]
    assert names == ["search_sessions", "list_sessions", "read_session", "index_status"]
    r = server.handle_message(index, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                      "params": {"name": "search_sessions", "arguments": {"query": "温湿度"}}})
    assert not r["result"]["isError"] and CSID in r["result"]["content"][0]["text"]
    assert server.handle_message(index, {"jsonrpc": "2.0", "id": 4, "method": "nope"})["error"]["code"] == -32601
    bad = server.handle_message(index, {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "x"}})
    assert bad["error"]["code"] == -32602


def test_http_transport(index):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(index))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/mcp"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # 直连本机服务

    def post(body, origin=None):
        req = urllib.request.Request(url, json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Accept": "application/json, text/event-stream",
                                              **({"Origin": origin} if origin else {})})
        try:
            with opener.open(req) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    try:
        code, headers, body = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert code == 200 and headers["Mcp-Session-Id"] and json.loads(body)["result"]["serverInfo"]["name"] == "mergechat"
        assert post({"jsonrpc": "2.0", "method": "notifications/initialized"})[0] == 202
        code, _, body = post({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                              "params": {"name": "read_session", "arguments": {"session_id": CSID}}})
        assert code == 200 and "三倍标准差" in json.loads(body)["result"]["content"][0]["text"]
        assert post({"jsonrpc": "2.0", "id": 3, "method": "ping"}, origin="https://evil.example")[0] == 403
    finally:
        httpd.shutdown()
