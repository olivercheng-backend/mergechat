"""路径和各项上限。路径都可以用环境变量覆盖，方便测试和换机器。"""

import os
from pathlib import Path

# Claude Code 的数据目录（默认 ~/.claude；可用 MERGECHAT_CLAUDE_HOME 或 CLAUDE_CONFIG_DIR 改）
CLAUDE_HOME = Path(os.environ.get("MERGECHAT_CLAUDE_HOME")
                   or os.environ.get("CLAUDE_CONFIG_DIR")
                   or Path.home() / ".claude")
CLAUDE_PROJECTS = CLAUDE_HOME / "projects"

# Codex 的数据目录（默认 ~/.codex；可用 MERGECHAT_CODEX_HOME 或 CODEX_HOME 改）
CODEX_HOME = Path(os.environ.get("MERGECHAT_CODEX_HOME")
                  or os.environ.get("CODEX_HOME")
                  or Path.home() / ".codex")
CODEX_SESSION_DIRS = (CODEX_HOME / "sessions", CODEX_HOME / "archived_sessions")

# 索引存放位置（M2 用）
INDEX_DIR = Path(os.environ.get("MERGECHAT_INDEX_DIR") or Path.home() / ".mergechat" / "index")

# 本地模型目录（M2b 语义检索用）
MODEL_ROOT = Path(os.environ.get("MERGECHAT_MODEL_ROOT") or Path.home() / ".mergechat" / "models")

# 解析时的截断上限（字数）
USER_TEXT_LIMIT = 20000      # 用户原话一般不截，防止粘贴了整份日志
ASSISTANT_TEXT_LIMIT = 20000  # 一段助手回复
THINKING_LIMIT = 20000        # 一段思考
TOOL_ARGS_LIMIT = 500         # 工具参数摘要
TOOL_RESULT_LIMIT = 800       # 工具结果摘要
