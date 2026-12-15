"""Small local, privacy-safe performance log for the OCR server."""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import threading
import time
from datetime import datetime, timezone

try:
    import psutil
except ImportError:
    psutil = None

_logger = logging.getLogger("hotkaz_ocr_diagnostics")
_stop = threading.Event()
_process = None


def record(event: str, **numbers: int | float | bool) -> None:
    """Only call with fixed event names and numeric values; never pass OCR data."""
    if not _logger.handlers:
        return
    try:
        item = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event}
        item.update(numbers)
        _logger.info(json.dumps(item, separators=(",", ":"), ensure_ascii=True))
    except Exception:
        pass  # Diagnostics must never interrupt recognition.


def _sample() -> None:
    previous_disk = None
    previous_time = time.monotonic()
    previous_child_cpu = {}
    while not _stop.wait(15):
        if psutil is None or _process is None:
            record("sample_unavailable")
            continue
        try:
            now = time.monotonic()
            memory = psutil.virtual_memory()
            disk = psutil.disk_io_counters()
            children = _process.children(recursive=True)
            child_rss = 0
            child_cpu_seconds = 0.0
            current_child_cpu = {}
            for child in children:
                try:
                    child_rss += child.memory_info().rss
                    times = child.cpu_times()
                    used = times.user + times.system
                    child_cpu_seconds += max(0.0, used - previous_child_cpu.get(child.pid, 0.0))
                    current_child_cpu[child.pid] = used
                except psutil.Error:
                    continue
            sample = {
                "interval_ms": round((now - previous_time) * 1000),
                "system_cpu_pct": round(psutil.cpu_percent(interval=None), 1),
                "system_memory_pct": round(memory.percent, 1),
                "system_memory_available_mb": round(memory.available / 1048576),
                "server_cpu_pct": round(_process.cpu_percent(interval=None), 1),
                "server_rss_mb": round(_process.memory_info().rss / 1048576),
                "server_threads": _process.num_threads(),
                "server_children": len(children),
                "children_rss_mb": round(child_rss / 1048576),
                "children_cpu_pct": round(100 * child_cpu_seconds / (now - previous_time), 1),
            }
            if hasattr(_process, "num_handles"):
                sample["server_handles"] = _process.num_handles()
            if disk is not None and previous_disk is not None:
                sample["disk_reads"] = max(0, disk.read_count - previous_disk.read_count)
                sample["disk_writes"] = max(0, disk.write_count - previous_disk.write_count)
                sample["disk_read_ms"] = max(0, disk.read_time - previous_disk.read_time)
                sample["disk_write_ms"] = max(0, disk.write_time - previous_disk.write_time)
            previous_disk, previous_time, previous_child_cpu = disk, now, current_child_cpu
            record("sample", **sample)
        except Exception:
            record("sample_unavailable")


def start() -> None:
    global _process
    try:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "HotkazOCR" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(base / "ocr-diagnostics.log", maxBytes=5_000_000,
                                      backupCount=1, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        _logger.addHandler(handler)
        _logger.setLevel(logging.INFO)
        _logger.propagate = False
        if psutil is not None:
            _process = psutil.Process()
            _process.cpu_percent(interval=None)
            psutil.cpu_percent(interval=None)
        record("server_start", metrics_available=psutil is not None)
        threading.Thread(target=_sample, name="ocr-diagnostics", daemon=True).start()
    except Exception:
        pass


def stop() -> None:
    _stop.set()
    record("server_stop")
    for handler in _logger.handlers[:]:
        _logger.removeHandler(handler)
        handler.close()
