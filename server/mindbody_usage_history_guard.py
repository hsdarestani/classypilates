"""Offline regression: no provider credentials, network or production data."""
import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

with tempfile.TemporaryDirectory() as folder:
    os.environ["MINDBODY_USAGE_DB"] = str(Path(folder) / "usage.sqlite3")
    import mindbody_usage as usage

    with patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network")):
        usage.start_history()
        with usage.observe("GET", "class/classes"):
            pass
        try:
            with usage.observe("GET", "class/classvisits", retry=True):
                raise HTTPError("https://invalid.local", 401, "private", {}, None)
        except HTTPError as exc:
            assert exc.code == 401
        else:
            raise AssertionError("Original exception swallowed")
        with usage.observe("POST", "client/123?name=private"):
            pass
        # Simulated telemetry failure must not change the underlying operation.
        with patch.object(usage._QUEUE, "put_nowait", side_effect=RuntimeError("storage failure")):
            with usage.observe("GET", "class/classes"):
                result = "original result"
        assert result == "original result"
        assert usage.snapshot()["total"] == 4
        deadline = time.monotonic() + 8
        report = {}
        while time.monotonic() < deadline:
            report = usage.history(1)
            if report.get("total") == 3:
                break
            time.sleep(.05)
        usage.stop_history()
        assert report["available"] and report["total"] == 3, report
        assert report["failed"] == 1 and report["retries"] == 1
        assert report["partial_history"]
        assert report["dropped_this_process"] == 1
        assert "private" not in str(report) and "123?" not in str(report)
        assert usage.history(30)["total"] == 3
        assert usage.history(1)["total"] == 3
        assert usage.history(1)["estimated_usd"] == .006
        assert sum(row["calls"] for row in report["details"]) == 3
        assert sum(row["calls"] for row in report["by_day"]) == 3
        import sqlite3
        with sqlite3.connect(usage._DB) as db:
            assert db.execute("SELECT SUM(calls) FROM usage").fetchone()[0] == 3

root = Path(__file__).parent
for filename, expected in (("mindbody_api.py", 1), ("mindbody_sync.py", 4)):
    source = (root / filename).read_text()
    assert source.count("with observe(") == expected
    assert source.count("urllib.request.urlopen(") == expected
runtime = (root / "runtime_app.py").read_text()
assert 'user: core.User = Depends(core.require("finance.view"))):' in runtime
print("Mindbody local usage persistence and fail-open regression passed")
