"""M1 验收：用全部真实会话跑一遍解析，输出统计。

    .venv\\Scripts\\python.exe scripts\\scan_stats.py
    .venv\\Scripts\\python.exe scripts\\scan_stats.py --show 3    # 另外抽 3 个会话打印前几轮，人工核对

只读原始会话，不写任何文件。
"""

import argparse
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mergechat.sources import iter_all  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=0, help="随机抽几个主会话打印前三轮")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    t0 = time.time()
    agg: dict[tuple, Counter] = defaultdict(Counter)
    seen_ids: dict[str, str] = {}       # 消息 id → 最早出现的会话
    sessions = []
    for s in sorted(iter_all(), key=lambda x: x.started_at or ""):
        sessions.append(s)
        c = agg[(s.source, s.kind)]
        c["会话"] += 1
        c["轮"] += len(s.turns)
        c["空会话"] += not s.turns
        for k in ("user_messages", "tool_calls", "redactions", "bad_lines", "bad_items", "read_error",
                  "thinking_blocks", "thinking_with_text", "reasoning_items", "reasoning_with_text",
                  "compact_summaries", "compactions"):
            c[k] += s.stats.get(k, 0)
        for k, v in s.stats.items():
            if k.startswith("unknown_item:"):
                c[k] += v
        for t in s.turns:
            c["带思考的轮"] += bool(t.thinking)
            c["被打断的轮"] += t.interrupted
            c[f"类型:{t.kind}"] += 1
            c["文字(万字)"] += len(t.user_text) + sum(map(len, t.answer + t.commentary + t.thinking)) \
                + sum(len(x.args) + len(x.result) for x in t.tools)
            # 跨会话重复：这一轮的消息 id 全都在更早的会话里出现过
            if t.message_ids and all(i in seen_ids and seen_ids[i] != s.session_id for i in t.message_ids):
                c["重复轮(分叉/续接复制)"] += 1
            for i in t.message_ids:
                seen_ids.setdefault(i, s.session_id)

    print(f"解析用时 {time.time() - t0:.1f} 秒\n")
    keys = sorted({k for c in agg.values() for k in c})
    order = ["会话", "空会话", "轮", "user_messages", "带思考的轮", "thinking_blocks", "thinking_with_text",
             "reasoning_items", "reasoning_with_text", "tool_calls", "被打断的轮", "重复轮(分叉/续接复制)",
             "redactions", "文字(万字)"]
    keys = order + [k for k in keys if k not in order]
    groups = sorted(agg)
    print("指标".ljust(26) + "".join(f"{a}/{b}".rjust(16) for a, b in groups))
    for k in keys:
        vals = [agg[g].get(k, 0) for g in groups]
        if not any(vals):
            continue
        if k == "文字(万字)":
            vals = [round(v / 10000) for v in vals]
        print(k.ljust(26) + "".join(str(v).rjust(16) for v in vals))

    projects = Counter((s.source, s.project) for s in sessions if s.kind == "main")
    both = sorted({p for _, p in projects} & {p for src, p in projects if src == "claude"}
                  & {p for src, p in projects if src == "codex"})
    print(f"\n两边都有主会话的项目（{len(both)} 个）：")
    for p in both:
        print(f"  {p}  Claude {projects[('claude', p)]} 个 / Codex {projects[('codex', p)]} 个")

    if args.show:
        mains = [s for s in sessions if s.kind == "main" and len(s.turns) >= 3]
        for s in random.sample(mains, min(args.show, len(mains))):
            print(f"\n==== [{s.source}] {s.title} | {s.project} | {s.started_at} | {len(s.turns)} 轮")
            for t in s.turns[:3]:
                print(f"  -- 第 {t.index} 轮 ({t.kind}{', 被打断' if t.interrupted else ''})")
                print(f"     用户：{t.user_text[:120]!r}")
                if t.thinking:
                    print(f"     思考：{t.thinking[0][:120]!r}")
                if t.commentary:
                    print(f"     过程：{t.commentary[0][:100]!r}")
                print(f"     回答：{t.answer_text[:120]!r}")
                print(f"     工具：{[x.name for x in t.tools][:8]}  改动文件：{t.files_changed[:3]}")


if __name__ == "__main__":
    main()
