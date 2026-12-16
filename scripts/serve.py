"""启动 MCP 服务。

    .venv\\Scripts\\python.exe scripts\\serve.py              # 常驻 HTTP 服务，http://127.0.0.1:47821/mcp
    .venv\\Scripts\\python.exe scripts\\serve.py --port 47900
    .venv\\Scripts\\python.exe scripts\\serve.py --stdio      # 备用：由客户端拉起，标准输入输出通信

日志写到索引目录上一级的 logs\\mcp_日期.log（默认 ~/.mergechat/logs）；stdio 模式下标准输出只走协议消息。
"""

import argparse
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mergechat import config  # noqa: E402
from mergechat.index.indexer import default_index  # noqa: E402
from mergechat.server import serve_http, serve_stdio  # noqa: E402

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def lower_priority() -> None:
    """进程优先级设为“低于正常”，后台更新索引时不和前台程序抢 CPU。"""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.SetPriorityClass(k32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)


def setup_logging(to_stderr: bool) -> None:
    log_dir = config.INDEX_DIR.parent / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    logger = logging.getLogger("mergechat")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    fh = logging.FileHandler(log_dir / f"mcp_{time.strftime('%Y-%m-%d')}.log", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if to_stderr:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        logger.addHandler(sh)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stdio", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("MERGECHAT_PORT", "47821")))
    ap.add_argument("--refresh", type=float, default=60.0, help="后台增量更新间隔（秒）")
    a = ap.parse_args()

    lower_priority()
    setup_logging(to_stderr=True)
    log = logging.getLogger("mergechat")
    log.info("启动（进程 %d，%s 模式）", os.getpid(), "stdio" if a.stdio else "HTTP")
    index = default_index()
    try:
        if a.stdio:
            serve_stdio(index, a.refresh)
        else:
            serve_http(index, a.host, a.port, a.refresh)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        log.error("启动失败：%s（端口 %d 可能已被占用，服务也许已经在运行）", e, a.port)
        raise SystemExit(1)
    finally:
        log.info("退出（进程 %d）", os.getpid())


if __name__ == "__main__":
    main()
