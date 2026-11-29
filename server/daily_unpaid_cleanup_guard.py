"""Offline regression checks for the daily, fail-closed unpaid booking sweep."""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock, patch

source = Path(__file__).with_name("runtime_app.py").read_text()
tree = ast.parse(source)
names = {"_verified_terminal_unpaid", "_claim_daily_hold_sweep"}
selected = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
assert len(selected) == len(names)

class LocalDB:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
    def begin(self):
        return self
    def __enter__(self):
        return self
    def __exit__(self, exc_type, *_):
        if exc_type:
            self.db.rollback()
        else:
            self.db.commit()
    def execute(self, statement, params=None):
        args = {k: v.isoformat() if isinstance(v, datetime) else v
                for k, v in (params or {}).items()}
        cursor = self.db.execute(statement, args)
        return SimpleNamespace(scalar=lambda: (cursor.fetchone() or (None,))[0])

db = LocalDB()
env = dict(os=os, datetime=datetime, timezone=timezone, timedelta=timedelta,
           text=lambda s: s, core=SimpleNamespace(engine=db),
           _TERMINAL_UNPAID={"FAILED", "EXPIRED", "CANCELLED", "CANCELED"},
           feedback=SimpleNamespace(_sumup_amount_cents=lambda c: int(c["amount"] * 100)))
exec(compile(ast.Module(body=selected, type_ignores=[]), "<cleanup>", "exec"), env)
verify = env["_verified_terminal_unpaid"]
o = SimpleNamespace(provider_payment_id="test-id", amount_cents=2800)
b = SimpleNamespace(amount_cents=2800)
valid = {"id": "test-id", "merchant_code": "test-merchant",
         "currency": "EUR", "amount": 28, "status": "EXPIRED", "transactions": []}
with patch.dict(os.environ, {"SUMUPMERCHANT": "test-merchant"}):
    for status in ("FAILED", "EXPIRED", "CANCELLED", "CANCELED"):
        assert verify(dict(valid, status=status), o, b)
    for status in ("PENDING", "PAID", "UNKNOWN", ""):
        assert not verify(dict(valid, status=status), o, b)
    for mismatch in ({"id":"other"}, {"merchant_code":"other"}, {"currency":"USD"},
                     {"amount": 27}, {"transactions":[{"status":"SUCCESSFUL"}]},
                     {"transactions":[{"status":"PENDING"}]},
                     {"transactions":[{}]}):
        assert not verify(dict(valid, **mismatch), o, b)
    assert verify(dict(valid, transactions=[{"status":"FAILED"}]), o, b)

claim = env["_claim_daily_hold_sweep"]
assert claim()
assert not claim()
db.db.execute("UPDATE classy_daily_jobs SET last_started_at=?", (
    (datetime.now(timezone.utc)-timedelta(hours=23)).isoformat(),))
db.db.commit()
assert not claim()
db.db.execute("UPDATE classy_daily_jobs SET last_started_at=?", (
    (datetime.now(timezone.utc)-timedelta(hours=25)).isoformat(),))
db.db.commit()
assert claim()
assert not claim()

functions = {n.name: ast.unparse(n) for n in tree.body if isinstance(n, ast.FunctionDef)}
assert "BACKGROUND_SYNC_ENABLED" not in functions["_cleanup_abandoned_booking_holds_on_startup"]
assert "_daily_hold_cleanup_loop" in functions["_cleanup_abandoned_booking_holds_on_startup"]
assert "_cleanup_stale_booking_holds()" not in functions["_retry_pending_with_hold_cleanup"]
assert "_cleanup_stale_booking_holds()" not in functions["_sync_from_mindbody_hardened"]
assert "if not _claim_daily_hold_sweep()" in functions["_cleanup_stale_booking_holds"]
assert "method='DELETE'" not in functions["_cancel_verified_unpaid_booking"]
assert "_verified_terminal_unpaid" in functions["_cancel_verified_unpaid_booking"]
assert "cancellation_unconfirmed" in functions["_cancel_verified_unpaid_booking"]
print("Daily unpaid cleanup guard OK")
