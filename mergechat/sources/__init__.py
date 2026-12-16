"""两边会话的统一入口。"""

from collections.abc import Iterator

from mergechat.model import Session
from mergechat.sources import claude, codex


def iter_claude() -> Iterator[Session]:
    for path, kind, parent, sid in claude.discover():
        yield claude.parse_file(path, kind=kind, parent_id=parent, session_id=sid)


def iter_codex() -> Iterator[Session]:
    yield from codex.iter_sessions()


def iter_all() -> Iterator[Session]:
    yield from iter_claude()
    yield from iter_codex()
