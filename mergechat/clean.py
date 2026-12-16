"""清洗：去掉 base64、截断过长内容、过滤凭据、识别注入内容。

凭据过滤：API Key、Token、Cookie、密码一律不进索引，替换成占位符。
宁可多遮一点，也不能把密钥写进索引再被搜出来。
"""

import json
import re

# ---------- base64 和图片 ----------

_DATA_URI = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=\s]{20,}")
_LONG_B64 = re.compile(r"[A-Za-z0-9+/]{300,}={0,2}")


def strip_base64(text: str) -> str:
    text = _DATA_URI.sub("[base64 已省略]", text)
    return _LONG_B64.sub("[base64 已省略]", text)


# ---------- 凭据 ----------

_SECRET_PATTERNS: list[tuple[re.Pattern, str]] = [
    # 各家 API Key、访问令牌的固定前缀
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}"), "[密钥已隐藏]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"), "[密钥已隐藏]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "[密钥已隐藏]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"), "[密钥已隐藏]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[密钥已隐藏]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), "[密钥已隐藏]"),
    (re.compile(r"\bhf_[A-Za-z0-9]{30,}"), "[密钥已隐藏]"),
    # JWT
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"), "[令牌已隐藏]"),
    # Authorization 头
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*[\"']?(?:bearer|basic|token)\s+)[^\s\"',;]{8,}"), r"\1[令牌已隐藏]"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-+/=]{20,}"), "Bearer [令牌已隐藏]"),
    # Cookie 头：整行值都遮掉
    (re.compile(r"(?im)^(\s*(?:set-)?cookie\s*:\s*).+$"), r"\1[Cookie 已隐藏]"),
    (re.compile(r"(?i)([\"']cookie[\"']\s*:\s*[\"'])[^\"']{8,}"), r"\1[Cookie 已隐藏]"),
    # 键名像密钥的赋值：api_key = "...", "password": "...", TOKEN=...
    (re.compile(
        r"(?i)((?:api[_-]?key|apikey|secret(?:[_-]?key)?|access[_-]?token|refresh[_-]?token|auth[_-]?token|"
        r"session[_-]?token|id[_-]?token|client[_-]?secret|password|passwd|pwd|private[_-]?key|cookie)"
        r"[\"']?\s*[:=]\s*[\"']?)([^\s\"',;}{]{6,})"),
     r"\1[已隐藏]"),
    # PEM 私钥
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----"), "[私钥已隐藏]"),
]


class Cleaner:
    """带计数的清洗器：一个会话用一个实例，统计过滤了多少处凭据。"""

    def __init__(self) -> None:
        self.redactions = 0

    def redact(self, text: str) -> str:
        for pattern, repl in _SECRET_PATTERNS:
            text, n = pattern.subn(repl, text)
            self.redactions += n
        return text

    def clean(self, text: str, limit: int | None = None) -> str:
        """完整清洗：去 base64 → 过滤凭据 → 截断。"""
        if not text:
            return ""
        text = self.redact(strip_base64(text))
        return truncate(text, limit) if limit else text


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"…[已截断，原长 {len(text)} 字]"


def brief_json(value, limit: int) -> str:
    """把工具参数这类结构化内容压成一行短文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        s = value
    else:
        try:
            s = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            s = str(value)
    return truncate(s, limit)


# ---------- 注入内容 ----------

# Claude 用户消息里由客户端注入、不是用户亲手写的标签段
_CLAUDE_INJECTED_TAGS = ("system-reminder", "local-command-caveat", "ide_opened_file", "ide_selection")
_TAG_BLOCK = re.compile(r"<(%s)>[\s\S]*?</\1>" % "|".join(_CLAUDE_INJECTED_TAGS))


def strip_claude_injected(text: str) -> str:
    return _TAG_BLOCK.sub("", text).strip()


_COMMAND_NAME = re.compile(r"<command-name>([\s\S]*?)</command-name>")
_COMMAND_ARGS = re.compile(r"<command-args>([\s\S]*?)</command-args>")


def claude_slash_command(text: str) -> str | None:
    """用户敲的斜杠命令（如 /usage）被记成 <command-name> 标签，还原成 “/usage 参数”。"""
    m = _COMMAND_NAME.search(text)
    if not m:
        return None
    name = m.group(1).strip()
    if not name.startswith("/"):
        name = "/" + name
    a = _COMMAND_ARGS.search(text)
    args = a.group(1).strip() if a else ""
    return f"{name} {args}".strip()


# Codex 用户消息里由客户端注入的段落开头（整块都是注入内容）
_CODEX_INJECTED_PREFIXES = (
    "# AGENTS.md instructions",
    "<environment_context>",
    "<INSTRUCTIONS>",
    "<image",
    "</image>",
    "<guardian_context_omission>",
    "<user_instructions>",
    "<permissions instructions>",
    "<in-app-browser-context",
    "# In app browser:",
    ">>> ",
    "Host notice:",
    "Retained source order",
    "[1] Retained source order",
)
# 附件清单、浏览器状态、引用批注之后，“## My request:” / “## My request for Codex:” 后面才是用户原话
_MY_REQUEST = re.compile(r"^##\s*My request(?: for Codex)?:\s*$", re.M)
_ANNOTATIONS = re.compile(r"<response-annotations>\s*([\s\S]*?)\s*</response-annotations>")
_QUESTION_REPLY = re.compile(r"<send_user_message_question_reply>\s*([\s\S]*?)\s*</send_user_message_question_reply>")
_TRANSCRIPT_DELTA = re.compile(r"<transcript_delta>([\s\S]*?)</transcript_delta>")
_HEARTBEAT_ID = re.compile(r"<automation_id>([\s\S]*?)</automation_id>")
_HEARTBEAT_INSTR = re.compile(r"<instructions>([\s\S]*?)</instructions>")


def _question_reply(body: str) -> str:
    """Codex 向用户提问后，用户的选择被记成 JSON，还原成“问 / 答”。"""
    try:
        items = json.loads(body)
        lines = []
        for it in items if isinstance(items, list) else []:
            lines.append(f"（回答 Codex 的提问：{it.get('question', '')}）\n{it.get('answer', '')}")
        if lines:
            return "\n".join(lines)
    except (ValueError, AttributeError):
        pass
    return body


def codex_user_text(block_text: str) -> tuple[str, str]:
    """从 Codex 用户消息的一段文本里取出用户亲手写的部分。

    返回 (文本, 类型)：类型 normal 是用户发起的；notice 是语音交接、自动化任务这类非用户亲手输入的；
    整段都是注入内容时返回 ("", "normal")。
    """
    t = block_text.strip()
    if not t:
        return "", "normal"

    if t.startswith("<heartbeat>"):
        aid = _HEARTBEAT_ID.search(t)
        ins = _HEARTBEAT_INSTR.search(t)
        name = aid.group(1).strip() if aid else ""
        return f"[自动化任务 {name}] {ins.group(1).strip() if ins else ''}".strip(), "notice"

    if t.startswith("<realtime_delegation>"):
        m = _TRANSCRIPT_DELTA.search(t)
        return (f"[语音会话记录]\n{m.group(1).strip()}" if m else ""), "notice"

    m = _QUESTION_REPLY.search(t)
    if m:
        return _question_reply(m.group(1)), "normal"

    parts = _MY_REQUEST.split(t, maxsplit=1)
    if len(parts) == 2:
        request = parts[1].strip()
        ann = _ANNOTATIONS.search(parts[0])
        if ann:
            # 用户在上一条回复里划选了几段再提意见，划选内容是理解这句话的上下文
            request = f"（引用上文：{truncate(ann.group(1), 500)}）\n{request}"
        return request, "normal"

    if t.startswith(_CODEX_INJECTED_PREFIXES):
        return "", "normal"
    return t, "normal"
