"""MCP 服务：只用 Python 标准库实现 MCP 协议（JSON-RPC 2.0）。

两种传输方式，处理逻辑共用 handle_message：
- HTTP（常驻服务，推荐）：POST http://127.0.0.1:<端口>/mcp，按 Streamable HTTP 规范直接返回 JSON；
  后台线程每 60 秒增量更新一次索引，Claude Code 和 Codex 连同一个服务。
- stdio：客户端自己拉起进程，按行收发 JSON。备用，给不支持 HTTP 的客户端用。

只监听本机地址；带 Origin 头且不是本机来源的请求一律拒绝（防 DNS 重绑定攻击）。
"""

import json
import logging
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from mergechat import tools
from mergechat.index.indexer import scan
from mergechat.index.store import IndexStore

log = logging.getLogger("mergechat")

SERVER_NAME = "mergechat"
SERVER_VERSION = "0.3.0"
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "用户在 Claude Code 和 Codex 两边的全部历史会话都在这里，可以搜索和阅读。"
    "用户说“之前聊过”“去看下 Codex（或 Claude）里关于 xxx 的聊天”“接着那次讨论”时："
    "先用 search_sessions（按内容）或 list_sessions（按时间、项目）找到会话，"
    "再用 pull_thread 拉出那段讨论（逐轮讨论、思考、结论、改过的文件、状态、待办线索），读完再接着讨论或评判；"
    "上下文不够再用 read_session 翻页。要对比 Claude 和 Codex 各自怎么讨论同一件事、哪边思路更好，用 compare_views。"
    "结果里出现你当前正在进行的这次对话时，跳过它。"
)

# JSON-RPC 错误码
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


def _error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def handle_message(index: IndexStore, msg: dict) -> dict | None:
    """处理一条 JSON-RPC 消息；通知（没有 id）返回 None。"""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return _error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "不是合法的 JSON-RPC 请求")
    method, msg_id, params = msg["method"], msg.get("id"), msg.get("params") or {}
    is_notification = "id" not in msg

    if method.startswith("notifications/"):
        return None
    if is_notification:
        return None

    if method == "initialize":
        wanted = params.get("protocolVersion")
        version = wanted if wanted in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
        return _result(msg_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": tools.TOOLS})
    if method == "tools/call":
        name = params.get("name")
        try:
            text = tools.call_tool(index, name, params.get("arguments"))
            return _result(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
        except KeyError:
            return _error(msg_id, INVALID_PARAMS, f"没有这个工具：{name}")
        except (TypeError, ValueError) as e:
            return _result(msg_id, {"content": [{"type": "text", "text": f"参数有误：{e}"}], "isError": True})
        except Exception as e:  # 工具内部出错，告诉模型，不让服务挂掉
            log.exception("工具 %s 出错", name)
            return _result(msg_id, {"content": [{"type": "text", "text": f"工具出错：{e}"}], "isError": True})
    return _error(msg_id, METHOD_NOT_FOUND, f"不支持的方法：{method}")


def handle_payload(index: IndexStore, payload) -> list[dict] | dict | None:
    """单条或批量消息。"""
    if isinstance(payload, list):
        out = [r for r in (handle_message(index, m) for m in payload) if r is not None]
        return out or None
    return handle_message(index, payload)


# ---------------- 后台增量更新 ----------------

class Refresher(threading.Thread):
    def __init__(self, index: IndexStore, interval: float = 60.0) -> None:
        super().__init__(name="mergechat-refresher", daemon=True)
        self.index, self.interval = index, interval
        self.stop_event = threading.Event()

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                r = scan(self.index)
                if r.get("changed"):
                    log.info("索引更新：%s", r)
            except Exception:
                log.exception("增量更新失败")
            self.stop_event.wait(self.interval)


# ---------------- HTTP ----------------

def _local_origin(origin: str | None) -> bool:
    if not origin:
        return True   # 命令行客户端不带 Origin
    host = urlparse(origin).hostname or ""
    return host in ("127.0.0.1", "localhost", "::1")


def make_handler(index: IndexStore):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"{SERVER_NAME}/{SERVER_VERSION}"

        def log_message(self, fmt, *args):  # 访问日志走 logging，不往标准错误乱打
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, code: int, body: bytes = b"", ctype: str = "application/json", headers: dict | None = None):
            self.send_response(code)
            if body:
                self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self):
            if self.path.rstrip("/") == "/health":
                self._send(200, b'{"ok":true}')
            else:
                # 不提供服务端主动推送的 SSE 流
                self._send(405, headers={"Allow": "POST"})

        def do_DELETE(self):
            self._send(200 if self.path.startswith("/mcp") else 404)

        def do_POST(self):
            if not self.path.startswith("/mcp"):
                self._send(404)
                return
            if not _local_origin(self.headers.get("Origin")):
                self._send(403, json.dumps(_error(None, INVALID_REQUEST, "只接受本机请求")).encode())
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._send(400, json.dumps(_error(None, PARSE_ERROR, "请求体不是合法 JSON")).encode())
                return
            resp = handle_payload(index, payload)
            headers = {}
            first = payload[0] if isinstance(payload, list) and payload else payload
            if isinstance(first, dict) and first.get("method") == "initialize":
                headers["Mcp-Session-Id"] = uuid.uuid4().hex
            if resp is None:
                self._send(202, headers=headers)   # 只有通知，没有要返回的
            else:
                self._send(200, json.dumps(resp, ensure_ascii=False).encode("utf-8"), headers=headers)

    return Handler


def serve_http(index: IndexStore, host: str = "127.0.0.1", port: int = 47821, refresh: float = 60.0) -> None:
    refresher = Refresher(index, refresh)
    refresher.start()
    httpd = ThreadingHTTPServer((host, port), make_handler(index))
    httpd.daemon_threads = True
    log.info("MCP 服务已启动：http://%s:%d/mcp", host, port)
    try:
        httpd.serve_forever()
    finally:
        refresher.stop_event.set()
        httpd.server_close()


# ---------------- stdio ----------------

def serve_stdio(index: IndexStore, refresh: float = 60.0) -> None:
    Refresher(index, refresh).start()
    stdin = sys.stdin.buffer
    out = sys.stdout.buffer
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            resp = _error(None, PARSE_ERROR, "不是合法 JSON")
        else:
            resp = handle_payload(index, payload)
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False).encode("utf-8") + b"\n")
            out.flush()
