"""POSIX process helpers shared by jobs and overlap --check."""

import os
import signal
import time
from pathlib import Path

from shuin.errors import LedgerError


def require_posix(command: str, code: str) -> None:
    if os.name == "nt" or not hasattr(os, "fork") or not hasattr(os, "setsid") or not hasattr(os, "killpg"):
        raise LedgerError(
            400,
            code,
            f"{command} needs a POSIX system. Windows is not supported.",
        )


def procfs() -> Path | None:
    path = Path("/proc")
    try:
        if path.is_dir():
            return path
    except OSError:
        return None
    return None


def group_alive(pgid: int) -> bool:
    if not isinstance(pgid, int) or pgid <= 1:
        return False
    proc = procfs()
    if proc is not None:
        return _group_alive_proc(proc, pgid)
    return _group_alive_signal(pgid)


def _group_alive_proc(proc: Path, pgid: int) -> bool:
    try:
        entries = list(proc.iterdir())
    except OSError:
        return _group_alive_signal(pgid)
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            text = (entry / "stat").read_text(encoding="utf-8")
        except OSError:
            continue
        rest = text[text.rfind(")") + 2 :].split()
        if len(rest) > 2 and int(rest[2]) == pgid and rest[0] != "Z":
            return True
    return False


def _group_alive_signal(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_group(pgid: int | None, grace: float, alive=group_alive) -> None:
    if not isinstance(pgid, int) or pgid <= 1:
        return
    try:
        if pgid == os.getpgrp():
            return
    except OSError:
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + max(0.0, grace)
    while time.monotonic() < deadline:
        if not alive(pgid):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return
