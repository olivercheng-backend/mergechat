"""在终端里直接试用四个工具，输出和模型通过 MCP 看到的完全一样。

    .venv\\Scripts\\python.exe scripts\\search.py 温湿度
    .venv\\Scripts\\python.exe scripts\\search.py 生产数据 弄没了 --source codex
    .venv\\Scripts\\python.exe scripts\\search.py --list --project myproject
    .venv\\Scripts\\python.exe scripts\\search.py --read 01a2f3c4 --start 3
    .venv\\Scripts\\python.exe scripts\\search.py --status
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mergechat import tools  # noqa: E402
from mergechat.index.indexer import default_index  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="*", help="搜索关键词")
    ap.add_argument("--source", default="all", choices=["all", "claude", "codex"])
    ap.add_argument("--project", default="")
    ap.add_argument("--since", default="")
    ap.add_argument("--until", default="")
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--list", action="store_true", help="列会话")
    ap.add_argument("--keyword", default="", help="--list 时按标题筛选")
    ap.add_argument("--read", default="", help="读会话：会话 id 或前缀")
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--tools", action="store_true", help="--read 时带工具参数和结果")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()

    index = default_index()
    if a.status:
        print(tools.index_status(index))
    elif a.read:
        print(tools.read_session(index, a.read, start_turn=a.start, include_tools=a.tools))
    elif a.list:
        print(tools.list_sessions(index, source=a.source, project=a.project, keyword=a.keyword,
                                  since=a.since, until=a.until))
    elif a.query:
        print(tools.search_sessions(index, " ".join(a.query), source=a.source, project=a.project,
                                    since=a.since, until=a.until, top_k=a.top))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
