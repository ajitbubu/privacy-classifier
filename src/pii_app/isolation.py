"""Run untrusted-file parsing in a child process with a time and memory limit
(eng D7). Shared by scanning (worker.py) and redaction (redaction_service.py).

The child receives a pipe and sends exactly one (status, payload) message.
The parent polls, calls `on_tick` between polls (keep a claim fresh, watch a
pause/stop flag), and kills the child on every way out.
"""

import time
from collections.abc import Callable


def set_memory_limit(memory_mb: int) -> None:
    """Called first in the child. Not enforceable on every platform (macOS
    ignores RLIMIT_AS); the time limit still applies there."""
    try:
        import resource

        limit = memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ImportError, ValueError, OSError):
        pass


def run_isolated(context, target: Callable, args: tuple, timeout_s: float, poll_s: float,
                 on_tick: Callable[[], str | None] | None = None) -> tuple[str, object]:
    """Returns ("ok", payload), ("failed", code), ("failed", "crashed"),
    ("failed", "time_limit"), or ("interrupted", action) when on_tick returns one."""
    parent, child = context.Pipe(duplex=False)
    process = context.Process(target=target, args=(child, *args), daemon=True)
    process.start()
    child.close()
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            if parent.poll(poll_s):
                try:
                    return parent.recv()
                except EOFError:
                    return "failed", "crashed"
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
