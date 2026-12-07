"""Exercise real credit update transaction against an isolated test database."""
import os
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(tmp) / "audit.db")
    os.environ["UPLOAD_DIR"] = str(Path(tmp) / "uploads")
    import main as core
    from fastapi import HTTPException
    from sqlalchemy import select

    with core.SessionLocal() as db:
        role = db.scalar(select(core.Role).where(core.Role.name == "Customer"))
        admin_role = db.scalar(select(core.Role).where(core.Role.name == "Administrator"))
        customer = core.User(email="customer@example.test", password_hash="unused", roles=[role])
        admin = core.User(email="staff@example.test", password_hash="unused", first_name="Staff", roles=[admin_role])
        db.add_all([customer, admin])
        db.commit()
        customer_id, admin_id = customer.id, admin.id

        def apply(**kwargs):
            return core.update_customer(customer_id, core.CustomerAdminUpdate(**kwargs), admin, db)

        def reject(status, **kwargs):
            try:
                apply(**kwargs)
            except HTTPException as error:
                assert error.status_code == status, error.detail
                db.rollback()
            else:
                raise AssertionError("Invalid adjustment accepted")

        reject(400, credits=10, expected_credits=0, reason=" ")
        reject(400, credits=10, reason="Missing previous balance")
        reject(400, credits=-1, expected_credits=0, reason="Invalid")
        apply(credits=10, expected_credits=0, reason="Manual allocation")
        reject(409, credits=12, expected_credits=0, reason="Stale request")
        apply(credits=7, expected_credits=10, reason="Correction")
        apply(credits=7, expected_credits=7, reason="No change")
        apply(is_active=False)
        db.expire_all()
        assert db.get(core.CustomerProfile, customer_id).credits == 7
        rows = db.scalars(select(core.CreditAdjustment).order_by(core.CreditAdjustment.id)).all()
        assert [(r.balance_before, r.delta, r.balance_after) for r in rows] == [(0, 10, 10), (10, -3, 7)]
        assert all(r.customer_id == customer_id and r.actor_id == admin_id and r.actor_email == "staff@example.test" and r.created_at for r in rows)
        assert [r.reason for r in rows] == ["Manual allocation", "Correction"]
        assert db.get(core.User, customer_id).is_active is False
    core.engine.dispose()
print("Manual credit audit: increase, decrease, actor, reason, stale, invalid, no-op and status-only checks passed.")
