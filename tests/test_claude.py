import json

from mergechat.sources import claude

SID = "11111111-2222-3333-4444-555555555555"


def _rec(rtype, content, ts, uuid, **extra):
    r = {"type": rtype, "sessionId": SID, "cwd": "F:\\Demo", "gitBranch": "main", "timestamp": ts,
         "uuid": uuid, "message": {"role": rtype, "content": content}}
    r.update(extra)
    return r


def _write(path, records):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n坏行{\n", encoding="utf-8")


def test_parse_turns(tmp_path):
    f = tmp_path / f"{SID}.jsonl"
    _write(f, [
        {"type": "ai-title", "aiTitle": "演示会话", "sessionId": SID},
        _rec("user", "<system-reminder>提醒</system-reminder>帮我改一下 a.py", "t1", "u1"),
        _rec("user", [{"type": "text", "text": "[Image: source: x.png]"}], "t1", "m1", isMeta=True),
        _rec("assistant", [{"type": "thinking", "thinking": "先读文件再改"}], "t2", "a1"),
        _rec("assistant", [{"type": "thinking", "thinking": ""}], "t2", "a1b"),
        _rec("assistant", [{"type": "text", "text": "我先读一下文件。"}], "t2", "a2"),
        _rec("assistant", [{"type": "tool_use", "id": "tu1", "name": "Edit",
                            "input": {"file_path": "F:\\Demo\\a.py", "old_string": "x", "new_string": "y"}}],
             "t3", "a3"),
        _rec("user", [{"type": "tool_result", "tool_use_id": "tu1", "content": "改好了 api_key=abcdef123456"}],
             "t3", "u2"),
        _rec("assistant", [{"type": "text", "text": "已经改好。"}], "t4", "a4"),
        _rec("user", [{"type": "text", "text": "再看看 b.py"}, {"type": "image", "source": {}}], "t5", "u3"),
        _rec("assistant", [{"type": "text", "text": "好的"}], "t6", "a5"),
        _rec("user", [{"type": "text", "text": "[Request interrupted by user]"}], "t6", "u4"),
        _rec("user", "<command-name>/usage</command-name>\n<command-args></command-args>", "t7", "u5"),
        _rec("user", "This session is being continued from a previous conversation. 摘要内容", "t8", "u6",
             isCompactSummary=True),
    ])
    s = claude.parse_file(f)
    assert s.session_id == SID and s.title == "演示会话" and s.project == "f:\\demo" and s.git_branch == "main"
    assert s.stats["bad_lines"] == 1

    t0, t1, t2, t3 = s.turns
    assert t0.user_text == "帮我改一下 a.py"
    assert t0.thinking == ["先读文件再改"]
    assert t0.commentary == ["我先读一下文件。"] and t0.answer == ["已经改好。"]
    assert t0.tools[0].name == "Edit" and "abcdef123456" not in t0.tools[0].result
    assert t0.files_changed == ["F:\\Demo\\a.py"]
    assert s.stats["thinking_blocks"] == 2 and s.stats["thinking_with_text"] == 1

    assert t1.user_text == "再看看 b.py\n[图片]" and t1.interrupted and t1.answer == ["好的"]
    assert t2.user_text == "/usage"
    assert t3.kind == "summary" and "摘要内容" in t3.answer_text
    assert "a1" in t0.message_ids


def test_discover_subagents(tmp_path):
    proj = tmp_path / "F--Demo"
    (proj / SID / "subagents").mkdir(parents=True)
    (proj / f"{SID}.jsonl").write_text("", encoding="utf-8")
    (proj / SID / "subagents" / "agent-abc.jsonl").write_text("", encoding="utf-8")
    # 同一个会话中途换了目录，另一个项目目录下有同名文件
    other = tmp_path / "F--Other"
    other.mkdir()
    import os
    (other / f"{SID}.jsonl").write_text("", encoding="utf-8")
    os.utime(other / f"{SID}.jsonl", (2_000_000_000, 2_000_000_000))
    found = claude.discover(tmp_path)
    assert sorted((p.parent.name, k, parent, sid) for p, k, parent, sid in found) == sorted([
        ("F--Demo", "main", "", SID),
        ("F--Other", "main", "", f"{SID}@F--Other"),
        ("subagents", "subagent", SID, "agent-abc")])
