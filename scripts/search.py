"""在终端里直接试用四个工具，输出和模型通过 MCP 看到的完全一样。

    .venv\\Scripts\\python.exe scripts\\search.py 温湿度
    .venv\\Scripts\\python.exe scripts\\search.py 生产数据 弄没了 --source codex
    .venv\\Scripts\\python.exe scripts\\search.py --list --project myproject
    .venv\\Scripts\\python.exe scripts\\search.py --read 01a2f3c4 --start 3
    .venv\\Scripts\\python.exe scripts\\search.py --pull 01a2f3c4 --turn 3
    .venv\\Scripts\\python.exe scripts\\search.py --pull 生产数据 弄没了
    .venv\\Scripts\\python.exe scripts\\search.py --compare 温湿度
    .venv\\Scripts\\python.exe scripts\\search.py --status

--pull 后面跟会话 id 就拉这个会话（不给 --turn 拉最后一段，再跟关键词会标出命中的轮）；
--pull 后面直接跟关键词就先搜，取最相关的一轮。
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
    ap.add_argument("--tools", action="store_true", help="--read / --pull 时带工具参数和结果")
    ap.add_argument("--pull", action="store_true", help="拉一段讨论：第一个参数是会话 id 或关键词")
    ap.add_argument("--turn", type=int, default=None, help="--pull 时从第几轮接")
    ap.add_argument("--before", type=int, default=2, help="--pull 时起点前带几轮")
    ap.add_argument("--chars", type=int, default=tools.PULL_PAGE_CHARS, help="--pull 时的总字数上限")
    ap.add_argument("--compare", action="store_true", help="两边对比：后面跟关键词")
    ap.add_argument("--status", action="store_true")
    a = ap.parse_args()

    index = default_index()
    if a.status:
        print(tools.index_status(index))
    elif a.pull and a.query:
        first, rest = a.query[0], a.query[1:]
        # 第一个参数像会话 id（只有十六进制和横线、至少 6 位）就当会话 id，否则全部当关键词
        if len(first) >= 6 and all(c in "0123456789abcdef-" for c in first.lower()):
            print(tools.pull_thread(index, session_id=first, turn=a.turn, query=" ".join(rest), before=a.before,
                                    include_tools=a.tools, max_chars=a.chars))
        else:
            print(tools.pull_thread(index, query=" ".join(a.query), turn=a.turn, before=a.before,
                                    source=a.source, project=a.project, include_tools=a.tools, max_chars=a.chars))
    elif a.compare and a.query:
        print(tools.compare_views(index, " ".join(a.query), project=a.project, since=a.since, until=a.until))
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
