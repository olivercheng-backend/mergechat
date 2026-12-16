from mergechat.clean import Cleaner, claude_slash_command, codex_user_text, strip_base64, strip_claude_injected
from mergechat.model import normalize_project


def test_secrets_are_redacted():
    c = Cleaner()
    text = (
        "key sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 和 ghp_abcdefghijklmnopqrstuvwxyz0123\n"
        'config: {"api_key": "abcd1234efgh5678", "password": "hunter22"}\n'
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz.0123456789\n"
        "Cookie: session=abc123; token=xyz789\n"
        "DASHSCOPE_API_KEY=sk-1234567890abcdefghij1234\n"
    )
    out = c.clean(text)
    for secret in ("ABCDEFGHIJKLMNOP", "ghp_abcdefghij", "abcd1234efgh5678", "hunter22",
                   "abcdefghijklmnopqrstuvwxyz.0123456789", "session=abc123", "sk-1234567890"):
        assert secret not in out, secret
    assert c.redactions >= 6


def test_plain_text_is_kept():
    c = Cleaner()
    text = "我们讨论一下 RAG 的混合检索，BM25 和向量用 RRF 合并。"
    assert c.clean(text) == text
    assert c.redactions == 0


def test_base64_and_truncate():
    b64 = "data:image/png;base64," + "A" * 500
    assert "AAAA" not in strip_base64(f"图 {b64} 后")
    out = Cleaner().clean("字" * 50, limit=10)
    assert out.startswith("字" * 10) and "原长 50 字" in out


def test_claude_injected_and_slash_command():
    raw = "<system-reminder>内部提醒</system-reminder>帮我看下这个函数<ide_opened_file>a.py</ide_opened_file>"
    assert strip_claude_injected(raw) == "帮我看下这个函数"
    cmd = "<command-name>/usage</command-name>\n<command-message>usage</command-message>\n<command-args></command-args>"
    assert claude_slash_command(cmd) == "/usage"
    assert claude_slash_command("普通消息") is None


def test_codex_user_text_variants():
    files = "# Files mentioned by the user:\n\n## a.png: C:/tmp/a.png\n\n## My request:\n帮我看图"
    assert codex_user_text(files) == ("帮我看图", "normal")

    browser = ("<in-app-browser-context source=\"x\">\n# In app browser:\n- url\n</in-app-browser-context>\n\n"
               "## My request for Codex:\n把 glb 放到 gitignore")
    assert codex_user_text(browser)[0] == "把 glb 放到 gitignore"

    ann = ("# Response annotations:\nx\n<response-annotations>\n[{\"text\":\"参数说明\"}]\n</response-annotations>\n\n"
           "## My request for Codex:\n按这个改")
    text, kind = codex_user_text(ann)
    assert text.endswith("按这个改") and "参数说明" in text and kind == "normal"

    reply = ('<send_user_message_question_reply>\n[{"question":"怎么保存？","answer":"先别改"}]\n'
             "</send_user_message_question_reply>")
    text, _ = codex_user_text(reply)
    assert "怎么保存？" in text and "先别改" in text

    hb = "<heartbeat>\n<automation_id>job-1</automation_id>\n<instructions>恢复工作</instructions>\n</heartbeat>"
    assert codex_user_text(hb) == ("[自动化任务 job-1] 恢复工作", "notice")

    rt = "<realtime_delegation>\n<transcript_delta>assistant: 你好</transcript_delta>\n</realtime_delegation>"
    text, kind = codex_user_text(rt)
    assert "assistant: 你好" in text and kind == "notice"

    assert codex_user_text("# AGENTS.md instructions for F:\\x\n<INSTRUCTIONS>...</INSTRUCTIONS>") == ("", "normal")
    assert codex_user_text("<environment_context>cwd</environment_context>") == ("", "normal")
    assert codex_user_text("继续") == ("继续", "normal")


def test_normalize_project():
    assert normalize_project("\\\\?\\F:\\MyProject") == "f:\\myproject"
    assert normalize_project("F:/MyProject/") == "f:\\myproject"
    assert normalize_project("file:///F:/MyApp") == "f:\\myapp"
