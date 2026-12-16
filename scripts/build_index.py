"""建索引 / 增量更新索引。第一次全量约 1–2 分钟，之后只处理有变化的会话。

    .venv\\Scripts\\python.exe scripts\\build_index.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mergechat.index.indexer import default_index, scan  # noqa: E402
from mergechat.tools import index_status  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    index = default_index()
    print(f"索引文件：{index.path}")
    result = scan(index, progress=True)
    print(f"本次更新 {result.get('changed', 0)} 个来源，{result.get('turns', 0)} 轮，"
          f"失败 {result.get('failed', 0)} 个，用时 {result['seconds']} 秒\n")
    print(index_status(index))


if __name__ == "__main__":
    main()
