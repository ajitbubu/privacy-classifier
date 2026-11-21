"""Change watch for a folder source (gap C2): which files changed since the
last look, from the operating system's file events.

    events (created, modified, moved to) --> pending paths, each with the time
                                             of its latest event
    take(): paths with no event for QUIET_SECONDS --> handed to a changes run
            (a file still being written keeps getting events and waits)

This only says where to look sooner. It is never the only way a change is
found: events can be lost (a full queue, a restart), and network shares
(SMB, NFS) often deliver none, so the job's full run every interval_minutes
stays. A deleted file needs nothing here: the next full run sees it is gone.

Paths are held in memory only and never logged.
"""

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .jobs import JobConfigError

QUIET_SECONDS = 2.0


class ChangeWatcher:
    def __init__(self, root: str, quiet_seconds: float = QUIET_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        try:
            from watchdog.events import FileSystemEventHandler
            from watchdog.observers import Observer
        except ImportError:  # the "watch" extra is not installed
            raise JobConfigError("watch_needs_the_watch_extra") from None

        self.root = Path(root).resolve()
        self.quiet_seconds, self.clock = quiet_seconds, clock
        self._pending: dict[str, float] = {}
        self._lock = threading.Lock()
        watcher = self

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event: Any) -> None:
                if event.is_directory or event.event_type not in ("created", "modified", "moved"):
                    return
                # A move puts a file at its destination; the source is a deletion.
                watcher.note(event.dest_path if event.event_type == "moved" else event.src_path)

        self._observer = Observer()
        self._observer.schedule(Handler(), str(self.root), recursive=True)
        self._started = False

    def start(self) -> None:
        self._observer.start()
        self._started = True

    def stop(self) -> None:
        if self._started:  # an observer that never started cannot be joined
            self._observer.stop()
            self._observer.join(timeout=5)
            self._started = False

    def note(self, path: str | bytes) -> None:
        """Record a changed file. Paths outside the root are ignored."""
        if isinstance(path, bytes):
            path = path.decode("utf-8", "surrogateescape")
        try:
            relative = Path(path).resolve().relative_to(self.root).as_posix()
        except (ValueError, OSError):
            return
        with self._lock:
            self._pending[relative] = self.clock()

    def take(self) -> set[str]:
        """Paths that have been quiet long enough; they are forgotten here."""
        now = self.clock()
        with self._lock:
            ready = {path for path, seen in self._pending.items()
                     if now - seen >= self.quiet_seconds}
            for path in ready:
                del self._pending[path]
        return ready

    def discard(self) -> None:
        """Forget everything pending: a full run is about to read every file."""
        with self._lock:
            self._pending.clear()
