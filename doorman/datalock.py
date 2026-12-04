"""One lock per data directory, so two things never work on it at once.

`doorman-admin serve` holds it for as long as it runs, and a restore takes it while it replaces the
database. So a second server on the same directory stops before it touches anything (it would otherwise mark
the first one's sends as cut off), and a restore refuses while Doorman runs, `--force` or not (it would
rewrite the database under an open connection).

It is an flock on `doorman.lock` in the data directory: the kernel drops it when the process ends, however it
ends, so a crash leaves nothing to clean up. The file itself stays and holds the last holder's pid, for the
message."""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

NAME = "doorman.lock"


class InUse(Exception):
    """Another process holds the data directory."""

    def __init__(self, data_dir: Path, pid: str):
        self.data_dir, self.pid = data_dir, pid
        who = f" (pid {pid})" if pid else ""
        super().__init__(f"Doorman is already running on {data_dir}{who}")


def take(data_dir: Path):
    """The lock, held until the returned file is closed (or the process ends). Raises InUse."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    handle = open(data_dir / NAME, "a+")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.seek(0)
        pid = handle.read().strip()
        handle.close()
        raise InUse(data_dir, pid) from None
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


@contextmanager
def hold(data_dir: Path):
    handle = take(data_dir)
    try:
        yield handle
    finally:
        handle.close()
