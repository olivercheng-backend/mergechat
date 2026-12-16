"""索引、六个工具、MCP 协议的测试：用模拟的 Claude 和 Codex 数据建一个临时索引。"""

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


def test_pull_thread_basic(index):
    # 给会话和轮次：起点完整给出，带思考、结论、状态
    out = tools.pull_thread(index, session_id=TID, turn=0)
    assert "[接续] [Codex]" in out and "◆起点" in out and "生产数据页面被你弄没了" in out
    assert "Restoring production page" in out and "【最后的结论】" in out and "读到了会话的最后一轮" in out
    # 只给关键词：自动定位，列出命中标记
    out = tools.pull_thread(index, query="温湿度")
    assert CSID in out and "三倍标准差" in out and "★命中" in out and "自动定位" in out
    # 只给会话：拉最后一段；分叉线程最后一轮没有回答，要在状态里说出来
    out = tools.pull_thread(index, session_id=FORK)
    assert "会话最后一段" in out and "再加一个工艺流程页" in out and "没有最终回答" in out
    assert "找不到" in tools.pull_thread(index, session_id="zzzzzzzz")
    assert "没有找到" in tools.pull_thread(index, query="完全不存在的词组")
    assert "请给出" in tools.pull_thread(index)


def _long_claude(home, n=12):
    """一个 n 轮的长会话：第 3、4、9 轮提到“露点”，每轮回答都很长。"""
    proj = home / "projects" / "F--Long"
    proj.mkdir(parents=True)
    recs = []
    for i in range(n):
        topic = "露点温度的报警" if i in (3, 4, 9) else "别的事情"
        ts = f"2026-12-02T{i:02d}:00:00Z"
        recs.append({"type": "user", "sessionId": LSID, "cwd": "F:\\Long", "timestamp": ts, "uuid": f"u{i}",
                     "message": {"role": "user", "content": f"第{i}个问题，关于{topic}"}})
        answer = f"第{i}轮回答。" + "很长的解释。" * 400
        if i == 4:
            answer += "\n\n## 待你决定的问题\n\n1. 阈值用多少\n2. 要不要短信通知\n\n```\n下一步 这是代码里的字\n```"
        recs.append({"type": "assistant", "sessionId": LSID, "cwd": "F:\\Long", "timestamp": ts, "uuid": f"a{i}",
                     "message": {"role": "assistant", "content": [{"type": "text", "text": answer}]}})
    (proj / f"{LSID}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in recs), encoding="utf-8")


LSID = "bbbbbbbb-0000-0000-0000-000000000002"


@pytest.fixture()
def long_index(tmp_path):
    _long_claude(tmp_path / "claude")
    (tmp_path / "codex").mkdir()
    idx = IndexStore(tmp_path / "index" / "t.sqlite")
    scan(idx, claude_home=tmp_path / "claude", codex_home=tmp_path / "codex")
    return idx


def test_pull_thread_window(long_index):
    out = tools.pull_thread(long_index, session_id=LSID, turn=3, query="露点")
    # 往前带 2 轮上文，命中的 3、4 轮之后只多带 1 轮，话题转开就停
    assert "本段：第 1–5 轮，起点第 3 轮" in out
    assert "—— 第 6 轮" not in out and "话题转开" in out
    assert "后面又提到“露点”的轮：第 9 轮" in out and "这段之前还有 1 轮" in out
    # 中间轮被压缩，并提示怎么看全文
    assert "…[截断，原长" in out and "read_session" in out
    # 待办线索：带上标题下面的列表项，代码块里的字不算
    assert "待你决定的问题" in out and "阈值用多少" in out and "这是代码里的字" not in out.split("【待办线索】")[1]
    assert len(out) <= 10000 * 1.1
    # 不给关键词：一直往后读到字数用完，并提示下一页从哪接
    out = tools.pull_thread(long_index, session_id=LSID, turn=0, max_chars=6000)
    assert "往后接着读：pull_thread" in out
    # 轮次超出范围：改从最后一轮接
    assert "改从第 11 轮接" in tools.pull_thread(long_index, session_id=LSID, turn=99)


def test_todo_clues():
    clues = tools._todo_clues(["已完成。\n下一步：\n- 写测试\n- 提交\n\n> 引用里的下一步不算\n其他内容"])
    assert clues == ["下一步：", "  - 写测试", "  - 提交"]


def test_compare_views(index):
    out = tools.compare_views(index, "温湿度 生产数据")
    claude_part, codex_part = out.split("【Claude】")[1].split("【Codex】")
    assert CSID in claude_part and TID in codex_part and "部分命中" in claude_part
    assert "【时间线】" in out and "pull_thread" in out
    out = tools.compare_views(index, "温湿度")
    assert "没有找到" in out.split("【Codex】")[1] and CSID in out
    assert "请给出" in tools.compare_views(index, "")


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
    assert names == ["search_sessions", "list_sessions", "read_session", "pull_thread", "compare_views", "index_status"]
    r = server.handle_message(index, {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
                                      "params": {"name": "pull_thread", "arguments": {"session_id": TID, "turn": 0}}})
    assert not r["result"]["isError"] and "◆起点" in r["result"]["content"][0]["text"]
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
