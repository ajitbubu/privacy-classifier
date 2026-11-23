"""Run untrusted-file parsing in a child process with a time and memory limit
(ui eng D7). Shared by scanning (worker.py) and redaction (redaction_service.py).

The child receives a pipe and sends one final (status, payload) message. A
child that streams may first send ("batch", payload) messages: each is handed
to `on_message` and restarts the time limit, so the limit bounds the time
between pieces of progress, not the whole of a large file. The pipe blocks
the child while the parent works on a batch, so batches never pile up.
The parent polls, calls `on_tick` between polls (keep a claim fresh, watch a
pause/stop flag), and kills the child on every way out.
"""

import time
from collections.abc import Callable
from typing import Any


def set_memory_limit(memory_mb: int) -> None:
    """Called first in the child. Not enforceable on every platform (macOS
    ignores RLIMIT_AS); the time limit still applies there."""
    try:
        import resource

        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass


def run_isolated(context: Any, target: Callable[..., None], args: tuple[Any, ...],
                 timeout_s: float, poll_s: float,
                 on_tick: Callable[[], str | None] | None = None,
                 on_message: Callable[[Any], None] | None = None,
                 on_progress: Callable[[Any], None] | None = None) -> tuple[str, Any]:
    """Returns ("ok", payload), ("failed", code), ("failed", "crashed"),
    ("failed", "time_limit"), or ("interrupted", action) when on_tick returns one.
    web W16: a ("progress", payload) message (a stage or a page) goes to on_progress and the
    child goes on; it is ignored when no one listens."""
    parent, child = context.Pipe(duplex=False)
    process = context.Process(target=target, args=(child, *args), daemon=True)
    process.start()
    child.close()
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            if parent.poll(poll_s):
                try:
                    status, payload = parent.recv()
                except EOFError:
                    return "failed", "crashed"
                if status == "progress":
                    if on_progress is not None:
                        on_progress(payload)
                    if on_tick is not None and (action := on_tick()):
                        return "interrupted", action
                    continue
                if status != "batch":
                    return status, payload
                if on_message is None:
                    return "failed", "crashed"  # a streaming child the caller can't take
                on_message(payload)
                deadline = time.monotonic() + timeout_s
                if on_tick is not None and (action := on_tick()):
                    return "interrupted", action  # pause/stop between batches
                continue
            if not process.is_alive():
                return "failed", "crashed"  # killed by a limit or the OS before reporting
            if time.monotonic() > deadline:
                return "failed", "time_limit"
            if on_tick is not None and (action := on_tick()):
                return "interrupted", action
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=5)
        if process.is_alive():
            process.kill()
            process.join()
        parent.close()
