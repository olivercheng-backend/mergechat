"""统一的数据模型：两边的会话都解析成 Session 和 Turn。"""

from dataclasses import dataclass, field
from typing import Literal

Source = Literal["claude", "codex"]
# main：用户直接对话的会话；subagent：主会话派出的子代理；review：Codex 自动审批的审查员线程
SessionKind = Literal["main", "subagent", "review"]
# normal：用户发起的一轮；summary：上下文压缩后的续接摘要；notice：后台任务通知等非用户发起的一轮
TurnKind = Literal["normal", "summary", "notice"]


@dataclass
class ToolCall:
    name: str
    args: str = ""            # 参数摘要（已清洗、已截断）
    result: str = ""          # 结果摘要（已清洗、已截断）
    is_error: bool = False
    call_id: str = ""


@dataclass
class Turn:
    index: int                              # 在会话里的序号，从 0 开始
    kind: TurnKind = "normal"
    started_at: str = ""                    # ISO 时间（UTC，原样保留）
    ended_at: str = ""
    user_text: str = ""
    answer: list[str] = field(default_factory=list)      # 最终回答
    commentary: list[str] = field(default_factory=list)  # 过程说明（干活过程中给用户的话）
    thinking: list[str] = field(default_factory=list)    # 思考：Claude thinking 正文 / Codex 推理摘要
    tools: list[ToolCall] = field(default_factory=list)
    files_changed: list[str] = field(default_factory=list)
    interrupted: bool = False
    message_ids: list[str] = field(default_factory=list)  # 原始消息 id，用于跨文件去重

    @property
    def answer_text(self) -> str:
        return "\n\n".join(self.answer)

    @property
    def is_empty(self) -> bool:
        return not (self.user_text or self.answer or self.commentary or self.thinking or self.tools)


@dataclass
class Session:
    source: Source
    session_id: str
    path: str                               # 原始文件路径
    kind: SessionKind = "main"
    cwd: str = ""
    project: str = ""                       # 归一化后的工作目录，用来对齐两边的同一个项目
    title: str = ""
    started_at: str = ""
    ended_at: str = ""
    model: str = ""
    git_branch: str = ""
    parent_id: str = ""                     # 子代理 / 审查员所属的主会话
    forked_from: str = ""                   # 分叉来源会话
    turns: list[Turn] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)  # 解析统计：坏行数、过滤掉的凭据数等


def normalize_project(cwd: str) -> str:
    """把工作目录归一化，两边写法不同（大小写、斜杠、file:// 前缀）也能对上。"""
    p = (cwd or "").strip()
    if p.startswith("file:///"):
        p = p[len("file:///"):]
    # Codex 记的是 Windows 长路径写法 \\?\F:\xxx
    for prefix in ("\\\\?\\", "//?/"):
        if p.startswith(prefix):
            p = p[len(prefix):]
    # Windows 路径不分大小写，统一小写
    return p.replace("/", "\\").rstrip("\\").lower()
