import os
import time
from contextlib import contextmanager, nullcontext
from typing import Dict, Optional


class PerfTracker:
    """
    Petit collecteur de métriques pour tracer les sections critiques
    sans dépendance externe. Utilisé par le worker pour mesurer
    durées, fichiers écrits et volumes.
    """

    def __init__(self, name: str, extra: Optional[Dict] = None):
        self.name = name
        self.extra = extra or {}
        self.timings: Dict[str, float] = {}
        self.files_written = 0
        self.bytes_written = 0
        self.events: Dict[str, int] = {}

    @contextmanager
    def section(self, label: str):
        start = time.perf_counter()
        try:
            yield
        finally:
            elapsed = time.perf_counter() - start
            self.timings[label] = self.timings.get(label, 0.0) + elapsed

    def add_file(self, path: str):
        self.files_written += 1
        try:
            self.bytes_written += os.path.getsize(path)
        except OSError:
            pass

    def add_event(self, label: str, delta: int = 1):
        self.events[label] = self.events.get(label, 0) + delta

    def summary(self) -> Dict:
        return {
            "name": self.name,
            "timings": self.timings,
            "files_written": self.files_written,
            "bytes_written": self.bytes_written,
            "events": self.events,
            "extra": self.extra,
        }

    def log(self, prefix: str = "[PERF]"):
        total = sum(self.timings.values())
        readable_bytes = self._human_bytes(self.bytes_written)
        print(
            f"{prefix} {self.name} "
            f"total={total:.3f}s "
            f"files={self.files_written} "
            f"bytes={readable_bytes} "
            f"timings={self.timings} "
            f"events={self.events} "
            f"extra={self.extra}"
        )

    def ctx(self, label: str):
        return self.section(label) if label else nullcontext()

    @staticmethod
    def _human_bytes(value: int) -> str:
        suffixes = ["B", "KB", "MB", "GB", "TB"]
        size = float(value)
        for suffix in suffixes:
            if size < 1024.0:
                return f"{size:.1f}{suffix}"
            size /= 1024.0
        return f"{size:.1f}PB"

