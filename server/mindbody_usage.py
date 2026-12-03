"""Local, privacy-preserving Mindbody transport telemetry; no provider I/O."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from queue import Queue, Empty, Full
from threading import Lock, Thread, Event, current_thread
from time import time
from zoneinfo import ZoneInfo
import os
import re
import sqlite3
import sys

_LOCK = Lock()
_BUCKETS: dict[int, Counter[tuple[str, str]]] = {}
_HOURS = 24
_DB = os.getenv("MINDBODY_USAGE_DB", "")
_QUEUE = Queue(maxsize=20000)
_STOP = Event()
_WORKER = None
_DROPPED = 0
_LAST_FLUSH = None
_STORAGE_ERROR = False
_BERLIN = ZoneInfo("Europe/Berlin")


def _endpoint(method, endpoint):
    method = str(method).upper()
    path = str(endpoint).strip("/").lower()
    # Do not store URLs, parameters, identifiers, or arbitrary text.
    if not re.fullmatch(r"[a-z]+(?:/[a-z]+){1,3}", path):
        path = "other/unknown"
    return method if method in {"GET", "POST", "PUT", "DELETE", "PATCH"} else "OTHER", path


def record_call(method: str, endpoint: str) -> None:
    hour = int(time() // 3600)
    key = _endpoint(method, endpoint)
    with _LOCK:
        _BUCKETS.setdefault(hour, Counter())[key] += 1
        for old in list(_BUCKETS):
            if old <= hour - _HOURS:
                del _BUCKETS[old]


def snapshot() -> dict:
    hour = int(time() // 3600)
    counts = Counter()
    with _LOCK:
        for bucket_hour, values in _BUCKETS.items():
            if hour - _HOURS < bucket_hour <= hour:
                counts.update(values)
    return {
        "scope": "this_server_process_only",
        "window": "rolling_24_hour_buckets",
        "warning": "Not a Mindbody billing total; excludes other processes, credentials and servers.",
        "total": sum(counts.values()),
        "by_endpoint": [
            {"method": method, "endpoint": path, "calls": count}
            for (method, path), count in counts.most_common()
        ],
    }


def _source():
    # Static code labels only. Never read frame locals, URL, payload or customer IDs.
    names = {
        "refresh_class_availability_strict": "booking_availability",
        "_sync_or_hold_local_booking": "booking",
        "reconcile_paid_booking_sale": "payment",
        "_cleanup_stale_booking_holds": "unpaid_cleanup",
        "_cancel_local_booking_hardened": "cancellation",
        "cancel_local_booking": "cancellation",
        "reconcile_remote_class": "webhook",
        "sync_recent_completed_rosters": "roster_sweep",
        "sync_rosters_window": "roster_sweep",
        "sync_schedule_availability_fast": "schedule_sync",
        "sync_staff_and_assignments": "schedule_sync",
        "_reconcile_remote_website_cancellations": "cancellation_sweep",
        "verify_classy_prepaid_visit": "staff_audit",
        "settle_prepaid_visit": "payment",
    }
    found = "other"
    frame = sys._getframe(1)
    for _ in range(32):
        if frame is None:
            break
        name = frame.f_code.co_name
        if name in names:
            found = names[name]
        frame = frame.f_back
    if found != "other":
        return found
    thread = current_thread().name
    return {"mindbody-mirror": "schedule_sync", "mindbody-roster": "roster_sweep",
            "daily-unpaid-booking-cleanup": "unpaid_cleanup"}.get(thread, "other")


@contextmanager
def observe(method, endpoint, retry=False):
    """Wrap precisely one existing transport attempt; propagate original result/error."""
    global _DROPPED
    minute = int(time() // 60)
    method, endpoint = _endpoint(method, endpoint)
    source = "other"
    try:
        record_call(method, endpoint)
        if _DB:
            source = _source()
    except Exception:
        pass
    outcome = "ok"
    try:
        yield
    except BaseException as exc:
        code = getattr(exc, "code", None)
        outcome = "http_" + str(code) if isinstance(code, int) and 100 <= code <= 599 else "error"
        raise
    finally:
        if _DB:
            try:
                _QUEUE.put_nowait((minute, method, endpoint, source, outcome, int(bool(retry))))
            except Exception:
                with _LOCK:
                    _DROPPED += 1


def _connect():
    db = sqlite3.connect(_DB, timeout=2)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS usage (
            minute INTEGER NOT NULL, method TEXT NOT NULL, endpoint TEXT NOT NULL,
            source TEXT NOT NULL, outcome TEXT NOT NULL, retry INTEGER NOT NULL,
            calls INTEGER NOT NULL,
            PRIMARY KEY(minute,method,endpoint,source,outcome,retry))""")
        db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO metadata VALUES ('started_at', ?)", (str(int(time())),))
        db.commit()
        return db
    except Exception:
        db.close()
        raise


def _flush(db, batch):
    with db:
        db.executemany("""INSERT INTO usage VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(minute,method,endpoint,source,outcome,retry)
            DO UPDATE SET calls=calls+excluded.calls""",
            [(*key, count) for key, count in batch.items()])
        db.execute("DELETE FROM usage WHERE minute < ?", (int(time()//60)-100*1440,))


def _writer():
    global _LAST_FLUSH, _STORAGE_ERROR, _DROPPED
    pending = Counter()
    db = None
    while not _STOP.is_set() or not _QUEUE.empty() or pending:
        try:
            if db is None:
                db = _connect()
            if not pending:
                try:
                    pending[_QUEUE.get(timeout=2)] += 1
                    # Coalesce bursts off the request path; shutdown wakes the delay.
                    _STOP.wait(0.5)
                except Empty:
                    pass
                for _ in range(999):
                    try:
                        pending[_QUEUE.get_nowait()] += 1
                    except Empty:
                        break
            if pending:
                _flush(db, pending)
                pending.clear()
            _LAST_FLUSH = int(time())
            _STORAGE_ERROR = False
        except Exception:
            _STORAGE_ERROR = True
            if db:
                db.close()
                db = None
            if _STOP.wait(2):
                with _LOCK:
                    _DROPPED += sum(pending.values()) + _QUEUE.qsize()
                break
    if db:
        db.close()


def start_history():
    global _WORKER
    if _DB and _WORKER is None:
        _WORKER = Thread(target=_writer, name="mindbody-usage-storage", daemon=True)
        _WORKER.start()


def stop_history():
    _STOP.set()
    if _WORKER:
        _WORKER.join(timeout=3)


def history(days=7, start=None, end=None):
    """Read persisted minute buckets only; no provider calls, no app DB writes."""
    now = datetime.now(timezone.utc)
    if start or end:
        if not (start and end):
            raise ValueError("Both dates required")
        first = datetime.fromisoformat(start).date()
        last = datetime.fromisoformat(end).date()
        if not 0 <= (last-first).days < 90:
            raise ValueError("Choose up to 90 days")
        lo = int(datetime.combine(first, datetime.min.time(), _BERLIN).timestamp()//60)
        hi = min(int(datetime.combine(last+timedelta(days=1), datetime.min.time(), _BERLIN).timestamp()//60), int(now.timestamp()//60)+1)
    else:
        if days not in (1, 7, 30, 90):
            raise ValueError("Invalid period")
        hi = int(now.timestamp()//60)+1
        lo = hi-days*1440
    base = {"scope": "local_instrumented_transport_only", "from_utc": datetime.fromtimestamp(lo*60, timezone.utc).isoformat(),
            "to_utc": datetime.fromtimestamp(hi*60, timezone.utc).isoformat(),
            "rate_usd": 0.002, "pending": _QUEUE.qsize(), "dropped_this_process": _DROPPED,
            "storage_error": _STORAGE_ERROR, "last_flush_epoch": _LAST_FLUSH,
            "retention_days": 100}
    if not _DB or not Path(_DB).is_file():
        return {**base, "available": False, "reason": "history_not_initialized"}
    try:
        db = sqlite3.connect("file:"+_DB+"?mode=ro", uri=True, timeout=2)
        try:
            started = int(db.execute("SELECT value FROM metadata WHERE key='started_at'").fetchone()[0])
            rows = db.execute("""SELECT method,endpoint,source,outcome,retry,SUM(calls)
                FROM usage WHERE minute>=? AND minute<? GROUP BY 1,2,3,4,5 ORDER BY 6 DESC""", (lo,hi)).fetchall()
            by_day = Counter()
            # Berlin dates, including DST. SQL aggregation stays bounded to retained data.
            for minute,count in db.execute("SELECT minute,SUM(calls) FROM usage WHERE minute>=? AND minute<? GROUP BY minute", (lo,hi)):
                by_day[datetime.fromtimestamp(minute*60,_BERLIN).date().isoformat()] += count
        finally:
            db.close()
    except (sqlite3.Error, TypeError, ValueError):
        return {**base, "available": False, "reason": "history_storage_unavailable"}
    details = [dict(method=m,endpoint=e,source=s,outcome=o,retry=bool(r),calls=c) for m,e,s,o,r,c in rows]
    total = sum(row["calls"] for row in details)
    return {**base, "available": True, "started_at": datetime.fromtimestamp(started,timezone.utc).isoformat(),
            "partial_history": lo*60 < started or lo >= hi or lo < int(now.timestamp()//60)-100*1440,
            "total": total, "estimated_usd": round(total*0.002,3),
            "failed": sum(row["calls"] for row in details if row["outcome"] != "ok"),
            "retries": sum(row["calls"] for row in details if row["retry"]),
            "by_day": [{"date": d, "calls": c} for d,c in sorted(by_day.items())], "details": details}
