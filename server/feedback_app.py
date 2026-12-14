import os
import re
import smtplib
import ssl
import json
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError
from urllib.request import Request as UrlRequest, urlopen
from datetime import date, datetime, timedelta, timezone
from dateutil.relativedelta import relativedelta
from email.message import EmailMessage
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

import main as core

app = core.app
BERLIN = ZoneInfo("Europe/Berlin")
BOOKING_HOLD_EXECUTOR = ThreadPoolExecutor(
    max_workers=max(1, int(os.getenv("MINDBODY_BOOKING_HOLD_WORKERS", "2"))),
    thread_name_prefix="mindbody-booking-hold",
)
ALLOWED_PACKS = {1, 5, 10, 20, 30, 50}
KNOWN_PACK_PRICES = {1: 2800, 5: 11900, 10: 21900, 20: 39900}
SHOP_PRODUCTS = {
    "single": {"name": "1 Class", "price": 2800, "credits": 1},
    "five": {"name": "5 Classes", "price": 11900, "credits": 5},
    "ten": {"name": "10 Classes", "price": 21900, "credits": 10},
    "special10": {"name": "10 Classes · Special Offer", "price": 17900, "credits": 10},
    "twenty": {"name": "20 Classes", "price": 39900, "credits": 20},
    "hour50": {"name": "50 Stunden · 12 Monate", "price": 69900, "credits": 0, "minutes": 3000},
    "class50": {"name": "50 Kurse · 12 Monate", "price": 69900, "credits": 0, "classes": 50},
}

FITNESS_PRODUCTS = {
    "fitness_single": {"name": "Fitness · 1 Kurs", "price": 2800, "classes": 1, "credits": 0},
    "fitness_five": {"name": "Fitness · 5 Kurse", "price": 11900, "classes": 5, "credits": 0},
    "fitness_ten": {"name": "Fitness · 10 Kurse", "price": 21900, "classes": 10, "credits": 0},
    "fitness_twenty": {"name": "Fitness · 20 Kurse · Black Week", "price": 29900, "classes": 20, "credits": 0},
}


class BookingPreference(core.Base):
    __tablename__ = "booking_preferences"
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), primary_key=True)
    language: Mapped[str] = mapped_column(String(8), default="en")
    sepa_account_holder: Mapped[str] = mapped_column(String(180), default="")
    sepa_iban_last4: Mapped[str] = mapped_column(String(4), default="")
    sepa_mandate_accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Membership(core.Base):
    __tablename__ = "memberships"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    credits_per_month: Mapped[int] = mapped_column(Integer)
    payment_method: Mapped[str] = mapped_column(String(30), default="sepa")
    status: Mapped[str] = mapped_column(String(30), default="active")
    provider_status: Mapped[str] = mapped_column(String(40), default="pending_provider")
    starts_on: Mapped[str] = mapped_column(String(20))
    next_charge_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class ClassNotification(core.Base):
    __tablename__ = "class_notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id", ondelete="CASCADE"), index=True)
    booking_id: Mapped[Optional[int]] = mapped_column(ForeignKey("bookings.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    recipient: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(40), default="queued")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ClassPack(core.Base):
    """Fifty course bookings, valid for 12 months after payment."""
    __tablename__ = "class_packs"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("payment_orders.id", ondelete="RESTRICT"), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    total_classes: Mapped[int] = mapped_column(Integer, default=50)
    used_classes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(25), default="pending")
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ClassPackUsage(core.Base):
    __tablename__ = "class_pack_usages"
    id: Mapped[int] = mapped_column(primary_key=True)
    pass_id: Mapped[int] = mapped_column(ForeignKey("class_packs.id", ondelete="RESTRICT"), index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), unique=True, index=True)
    refunded: Mapped[bool] = mapped_column(Boolean, default=False)


def active_class_pack_credits(email: str, db: Session) -> int:
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(ClassPack).where(
        ClassPack.email == str(email).strip().lower(),
        ClassPack.status == "active",
        ClassPack.expires_at > now,
    )).all()
    return sum(max(0, p.total_classes - p.used_classes) for p in rows)


def reserve_class_pack_credit(email: str, starts_at: datetime, db: Session) -> int:
    """Lock an unexpired pack and reserve one course atomically."""
    now = datetime.now(timezone.utc)
    class_start = core.as_utc(starts_at)
    rows = db.scalars(select(ClassPack).where(
        ClassPack.email == str(email).strip().lower(),
        ClassPack.status == "active",
        ClassPack.expires_at > now,
        ClassPack.expires_at > class_start,
    ).order_by(ClassPack.expires_at, ClassPack.id).with_for_update()).all()
    for row in rows:
        if row.used_classes < row.total_classes:
            row.used_classes += 1
            return row.id
    raise HTTPException(409, "class_pack_unavailable")


def refund_class_pack_credit(booking: core.Booking, db: Session) -> int:
    """Return one cancelled course once, never extending the expiration."""
    if booking.payment_method != "class_pack50":
        return 0
    usage = db.scalar(select(ClassPackUsage).where(
        ClassPackUsage.booking_id == booking.id,
        ClassPackUsage.refunded.is_(False),
    ).with_for_update())
    if not usage:
        return 0
    pack = db.scalar(select(ClassPack).where(ClassPack.id == usage.pass_id).with_for_update())
    if pack:
        pack.used_classes = max(0, pack.used_classes - 1)
    usage.refunded = True
    booking.payment_method = "class_pack50_refunded"
    return 1


class HourPass(core.Base):
    """Real time based credit: one purchase grants 3000 minutes for 12 calendar months."""
    __tablename__ = "hour_passes"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("payment_orders.id", ondelete="RESTRICT"), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    total_minutes: Mapped[int] = mapped_column(Integer, default=3000)
    used_minutes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(25), default="pending")
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class HourPassUsage(core.Base):
    __tablename__ = "hour_pass_usages"
    id: Mapped[int] = mapped_column(primary_key=True)
    pass_id: Mapped[int] = mapped_column(ForeignKey("hour_passes.id", ondelete="RESTRICT"), index=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), index=True)
    minutes: Mapped[int] = mapped_column(Integer)
    refunded: Mapped[bool] = mapped_column(Boolean, default=False)


def active_hour_minutes(email: str, db: Session) -> int:
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(HourPass).where(
        HourPass.email == str(email).strip().lower(),
        HourPass.status == "active",
        HourPass.expires_at > now,
    )).all()
    return sum(max(0, p.total_minutes - p.used_minutes) for p in rows)


def reserve_hour_minutes(email: str, duration: int, starts_at: datetime, db: Session) -> list[tuple[int, int]]:
    """Lock passes, then allocate exact class minutes, atomically with the booking."""
    if duration <= 0:
        raise HTTPException(400, "invalid_class_duration")
    now = datetime.now(timezone.utc)
    class_start = core.as_utc(starts_at)
    rows = db.scalars(select(HourPass).where(
        HourPass.email == email.strip().lower(),
        HourPass.status == "active",
        HourPass.expires_at > now,
        HourPass.expires_at > class_start,
    ).order_by(HourPass.expires_at, HourPass.id).with_for_update()).all()
    if sum(max(0, p.total_minutes - p.used_minutes) for p in rows) < duration:
        raise HTTPException(409, "hour_pass_unavailable")
    allocations = []
    remaining = duration
    for row in rows:
        qty = min(remaining, max(0, row.total_minutes - row.used_minutes))
        if qty:
            row.used_minutes += qty
            allocations.append((row.id, qty))
            remaining -= qty
        if remaining == 0:
            break
    return allocations


def refund_hour_minutes(booking: core.Booking, db: Session) -> int:
    """Restore exactly what this booking deducted, once, without renewing expiry."""
    if booking.payment_method != "hour_pass":
        return 0
    usages = db.scalars(select(HourPassUsage).where(
        HourPassUsage.booking_id == booking.id,
        HourPassUsage.refunded.is_(False),
    ).order_by(HourPassUsage.pass_id).with_for_update()).all()
    refunded = 0
    for usage in usages:
        p = db.scalar(select(HourPass).where(HourPass.id == usage.pass_id).with_for_update())
        if p:
            p.used_minutes = max(0, p.used_minutes - usage.minutes)
        usage.refunded = True
        refunded += usage.minutes
    booking.payment_method = "hour_pass_refunded"
    return refunded


core.Base.metadata.create_all(core.engine)


class ClassInV2(BaseModel):
    studio_id: str
    title: str
    description: str = ""
    class_type: str = "Reformer"
    mindbody_class_description_id: Optional[int] = None
    coach_id: Optional[int] = None
    starts_at: datetime
    duration: int = 50
    capacity: int = 10
    repeat_months: int = 1
    repeat_weeks: Optional[int] = None


class ClassPassSaleInV2(BaseModel):
    mode: str
    customer_id: Optional[int] = None
    payment_method: str = "cash"
    credits: int = 10
    amount_cents: Optional[int] = None


class PublicBookingInV2(BaseModel):
    classId: int | str
    email: EmailStr
    firstName: str = ""
    lastName: str = ""
    phone: str = ""
    spot: Optional[int] = None
    paymentMethod: str = ""
    studioId: str = ""
    title: str = ""
    classType: str = "Reformer"
    startsAt: datetime
    duration: int = 50
    capacity: int = 10
    coachName: str = ""
    language: str = "en"
    sepaAccountHolder: str = ""
    sepaIbanLast4: str = ""
    sepaMandateAccepted: bool = False
    useCredit: Optional[bool] = None


class MembershipIn(BaseModel):
    customer_id: int
    amount_cents: int
    credits_per_month: int
    starts_on: str
    payment_method: str = "sepa"


class CheckoutCustomer(BaseModel):
    email: EmailStr
    firstName: str = ""
    lastName: str = ""


class CheckoutItem(BaseModel):
    id: str
    quantity: int = 1


class CheckoutIn(BaseModel):
    reference: str
    customer: CheckoutCustomer
    items: list[CheckoutItem] = []
    bookingReference: Optional[str] = None
    fitnessPresaleConsent: bool = False
    fitnessTermsConsent: bool = False


def _sumup_request(path: str, *, method: str = "GET", payload: Optional[dict] = None) -> dict:
    api_key = os.getenv("SUMUPAPIKEY", "").strip()
    if not api_key:
        raise HTTPException(503, "sumup_not_configured")
    body = json.dumps(payload).encode() if payload is not None else None
    request = UrlRequest(
        f"https://api.sumup.com{path}",
        data=body,
        method=method,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=9) as response:
            return json.loads(response.read().decode())
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode()).get("message", "sumup_request_failed")
        except Exception:
            detail = "sumup_request_failed"
        raise HTTPException(502, detail)
    except Exception:
        raise HTTPException(502, "sumup_unavailable")


def _checkout_origin(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",", 1)[0].strip()
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc)).split(",", 1)[0].strip()
    hostname = host.split(":", 1)[0].lower()
    allowed_hosts = {"classy.smarbiz.sbs", "new.classypilates.de", "classypilates.de", "www.classypilates.de"}
    if hostname not in allowed_hosts:
        return os.getenv("PUBLIC_BASE_URL", "https://classy.smarbiz.sbs").strip().rstrip("/")
    return f"{proto}://{host}".rstrip("/")


def _sumup_amount_cents(checkout: dict) -> int:
    try:
        amount = Decimal(str(checkout.get("amount", ""))).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(409, "sumup_checkout_mismatch")
    return int(amount * 100)


def _shop_purchase_email_data(order: core.PaymentOrder, db: Session) -> tuple[str, str, str, list[str]]:
    fitness = db.get(core.FitnessPresale, order.id)
    if fitness:
        amount = f"{int(order.amount_cents or 0) / 100:.2f}".replace(".", ",") + " €"
        return (order.email, "Kaufbestätigung · Classy Fitness Vorverkauf", "Dein Fitness Kurspaket ist gesichert", [
            f"Hallo {order.first_name or ''},",
            f"Deine Zahlung über {amount} für {fitness.total_classes} Fitness Kurse wurde bestätigt.",
            "Dein Fitness Guthaben ist separat hinterlegt und kann erst nach der Studioeröffnung genutzt werden. Es ist kein Pilates Guthaben.",
            f"Bestellnummer: {order.reference}",
            "Die Informationen zum Eröffnungstermin und zur Nutzung folgen.",
        ])
    credits = max(0, int(order.credits or 0))
    class_purchase = db.scalar(select(ClassPack.id).where(ClassPack.order_id == order.id)) is not None
    hour_purchase = order.amount_cents == 69900 and credits == 0 and not class_purchase
    credit_label = "50 Kurse" if class_purchase else ("50 Stunden Trainingsguthaben" if hour_purchase else ("1 Class Credit" if credits == 1 else f"{credits} Class Credits"))
    amount = f"{int(order.amount_cents or 0) / 100:.2f}".replace(".", ",") + " €"
    first_name = str(order.first_name or "").strip()
    greeting = f"Hallo {first_name}," if first_name else "Hallo,"
    availability = (
        (f"{credit_label} wurden für 12 Monate ab Zahlung aktiviert." if hour_purchase or class_purchase else f"{credit_label} wurde deinem Kundenkonto gutgeschrieben.")
        if order.credited
        else (f"{credit_label} wurden bezahlt und können nach Anmeldung mit dieser E Mail Adresse verwendet werden." if hour_purchase or class_purchase else f"{credit_label} ist bezahlt und wird deinem Kundenkonto gutgeschrieben, sobald du dich mit dieser E Mail Adresse registrierst.")
    )
    return (
        order.email,
        f"Kaufbestätigung · {credit_label}",
        "Dein Class Pack ist bereit",
        [
            greeting,
            f"deine Zahlung über {amount} wurde erfolgreich bestätigt.",
            availability,
            f"Bestellnummer: {order.reference}",
            ("Jede Kursbuchung verbraucht eine der 50 Einheiten, unabhängig von der Kursdauer." if class_purchase else ("Für Buchungen werden die tatsächlichen Kursminuten von deinem Stundenpaket abgezogen." if hour_purchase else "Du kannst deinen Class Credit jetzt für deine nächste Buchung verwenden.")),
        ],
    )


def _sync_sumup_order(checkout: dict, db: Session, background_tasks: Optional[BackgroundTasks] = None) -> Optional[core.PaymentOrder]:
    checkout_id = str(checkout.get("id", "")).strip()
    if not checkout_id:
        raise HTTPException(409, "sumup_checkout_mismatch")
    order = db.scalar(select(core.PaymentOrder).where(core.PaymentOrder.provider_payment_id == checkout_id).with_for_update())
    if not order:
        return None
    merchant = os.getenv("SUMUPMERCHANT", "").strip()
    if not merchant:
        raise HTTPException(503, "sumup_not_configured")
    trusted = (
        str(checkout.get("merchant_code", "")).strip() == merchant
        and str(checkout.get("currency", "")).upper() == "EUR"
        and _sumup_amount_cents(checkout) == order.amount_cents
    )
    if not trusted:
        raise HTTPException(409, "sumup_checkout_mismatch")

    status = str(checkout.get("status", "")).upper()
    email_job = None
    booking_id_to_sync = None
    order_id_to_reconcile = None
    first_order_paid_transition = order.status != "paid"
    if status == "PAID":
        order.status = "paid"
        if order.booking_reference:
            booking = db.scalar(select(core.Booking).where(core.Booking.reference == order.booking_reference).with_for_update())
            if not booking:
                raise HTTPException(409, "booking_not_found")
            if booking.email.lower() != order.email.lower() or booking.amount_cents != order.amount_cents:
                raise HTTPException(409, "booking_payment_mismatch")

            # A late SumUp payment must never resurrect a reservation that was
            # already cancelled locally or in Mindbody. Preserve the cancellation
            # and surface the payment as a refund-required exception.
            booking_cancelled = (
                booking.status != "reserved"
                or booking.mindbody_sync_status in {"cancelled", "cancelled_remote", "cancel_failed"}
            )
            if booking_cancelled and (booking.studio_cancelled_at or booking.payment_method == "sumup_credit_refunded"):
                # A verified late/repeated payment must neither reactivate a cancelled
                # class nor erase an already issued credit. Guests can claim on signup.
                booking.status = "cancelled"
                booking.payment_status = "paid"
                if booking.payment_method != "sumup_credit_refunded":
                    booking.payment_method = "sumup"
                    core.credit_refund_for_cancelled_booking(booking, db)
                order.status = "paid"
                order.credited = True  # Never treat this booking order as a shop pack.
                if order.mindbody_sale_status not in {"synced", "manual_review"}:
                    order.mindbody_sale_status = "skipped_cancelled"
                    order.mindbody_sale_error = "booking_not_reserved"
                db.commit()
                return order
            if booking_cancelled:
                order.status = "paid_cancelled"
                booking.payment_status = "paid_cancelled"
                booking.payment_method = "sumup_refund_required"
                order.credited = False
                if order.mindbody_sale_status not in {"synced", "manual_review"}:
                    order.mindbody_sale_status = "skipped_cancelled"
                    order.mindbody_sale_error = "booking_not_reserved"
                db.commit()
                return order

            first_paid_transition = booking.payment_status != "paid"
            booking.payment_status = "paid"
            booking.payment_method = "sumup"
            order.credited = True

            # Keep the pre-payment Mindbody seat hold, but only convert its
            # "Unpaid" visit into a paid 1 Class service after SumUp has
            # independently confirmed PAID. Repeated callbacks stay idempotent.
            if (
                booking.klass.mindbody_class_id
                and int(order.amount_cents or 0) > 0
                and order.mindbody_sale_status in {"", "pending", "failed"}
            ):
                order.mindbody_sale_status = "pending"
                order.mindbody_sale_error = ""
                order_id_to_reconcile = order.id

            if first_paid_transition:
                email_job = core.booking_email_data(booking)
                booking_id_to_sync = booking.id
        elif not order.credited and db.get(core.FitnessPresale, order.id) is not None:
            fitness = db.get(core.FitnessPresale, order.id)
            fitness.paid_at = fitness.paid_at or datetime.now(timezone.utc)
            order.credited = True
        elif not order.credited:
            class_pack = db.scalar(select(ClassPack).where(ClassPack.order_id == order.id).with_for_update())
            if class_pack:
                if class_pack.status != "active":
                    activated = datetime.now(timezone.utc)
                    class_pack.status = "active"
                    class_pack.activated_at = activated
                    class_pack.expires_at = activated + relativedelta(months=12)
                order.credited = True
            hour_pass = db.scalar(select(HourPass).where(HourPass.order_id == order.id).with_for_update())
            if not class_pack and hour_pass:
                if hour_pass.status != "active":
                    activated = datetime.now(timezone.utc)
                    hour_pass.status = "active"
                    hour_pass.activated_at = activated
                    hour_pass.expires_at = activated + relativedelta(months=12)
                order.credited = True
            elif not class_pack:
                user = db.scalar(select(core.User).where(func.lower(core.User.email) == order.email.lower()))
                if user:
                    profile = db.scalar(select(core.CustomerProfile).where(core.CustomerProfile.user_id == user.id).with_for_update())
                    if not profile:
                        profile = core.CustomerProfile(user_id=user.id)
                        db.add(profile)
                        db.flush()
                    profile.credits += order.credits
                    order.credited = True
        if not order.booking_reference and first_order_paid_transition:
            email_job = _shop_purchase_email_data(order, db)
    elif status in {"FAILED", "EXPIRED", "CANCELLED", "CANCELED"} and order.status != "paid":
        order.status = "failed" if status == "FAILED" else "cancelled"
        if order.booking_reference:
            booking = db.scalar(select(core.Booking).where(core.Booking.reference == order.booking_reference).with_for_update())
            if booking and booking.payment_status not in {"paid", "paid_cancelled"} and not booking.payment_method.endswith("_refunded"):
                booking.payment_status = "failed" if status == "FAILED" else "cancelled"
                booking.payment_method = "sumup"
                booking.status = "cancelled"
    db.commit()
    if status in {"FAILED", "EXPIRED", "CANCELLED", "CANCELED"} and order.booking_reference:
        booking = db.scalar(select(core.Booking).where(core.Booking.reference == order.booking_reference))
        if booking and booking.mindbody_sync_status in {"synced", "cancel_failed"}:
            from mindbody_sync import cancel_local_booking
            if background_tasks is not None:
                background_tasks.add_task(cancel_local_booking, booking.id)
            else:
                cancel_local_booking(booking.id)
    if email_job:
        if background_tasks is not None:
            background_tasks.add_task(core.send_transactional_email, *email_job)
            if booking_id_to_sync is not None:
                from mindbody_sync import sync_local_booking
                background_tasks.add_task(sync_local_booking, booking_id_to_sync)
        else:
            core.send_transactional_email(*email_job)
            if booking_id_to_sync is not None:
                from mindbody_sync import sync_local_booking
                sync_local_booking(booking_id_to_sync)

    if order_id_to_reconcile is not None:
        from mindbody_sync import reconcile_paid_booking_sale
        if background_tasks is not None:
            background_tasks.add_task(reconcile_paid_booking_sale, order_id_to_reconcile)
        else:
            reconcile_paid_booking_sale(order_id_to_reconcile)
    return order


@app.get("/api/checkout/create")
def checkout_capability():
    return {"ok": True, "provider": "sumup", "flow": "hosted_checkout", "fitness_presale": bool(os.getenv("SUMUPAPIKEY", "").strip() and os.getenv("SUMUPMERCHANT", "").strip())}


@app.post("/api/checkout/create")
def create_sumup_checkout(data: CheckoutIn, request: Request, db: Session = Depends(core.db_session), customer: Optional[core.User] = Depends(core.optional_user)):
    merchant = os.getenv("SUMUPMERCHANT", "").strip()
    if not os.getenv("SUMUPAPIKEY", "").strip() or not merchant:
        raise HTTPException(503, "sumup_not_configured")
    reference = data.reference.strip()[:80]
    if not reference:
        raise HTTPException(400, "invalid_checkout")

    email = str(data.customer.email).strip().lower()
    # A logged-in buyer must never accidentally fund an unrelated email address.
    # Guest purchases remain possible; they are claimable only by that exact email.
    if customer is not None and core.portal_for(customer) == "/account":
        if email != customer.email.strip().lower():
            raise HTTPException(409, "checkout_email_must_match_account")
    booking = None
    booking_reference = (data.bookingReference or "").strip()[:40] or None
    total = 0
    credits = 0
    names = []
    fitness_product = None
    has_fitness = any(item.id in FITNESS_PRODUCTS for item in data.items)
    if has_fitness:
        if booking_reference or len(data.items) != 1 or data.items[0].quantity != 1:
            raise HTTPException(400, "fitness_presale_one_per_order")
        if not data.fitnessPresaleConsent or not data.fitnessTermsConsent:
            raise HTTPException(400, "fitness_presale_consent_required")
        if not data.customer.firstName.strip() or not data.customer.lastName.strip():
            raise HTTPException(400, "name_required")
        if not re.fullmatch(r"CF-[0-9a-fA-F-]{36}", reference):
            raise HTTPException(400, "invalid_fitness_reference")
        fitness_product = FITNESS_PRODUCTS[data.items[0].id]

    if booking_reference:
        booking = db.scalar(select(core.Booking).where(core.Booking.reference == booking_reference).with_for_update())
        if not booking or booking.status != "reserved" or booking.payment_status != "pending":
            raise HTTPException(409, "booking_not_payable")
        if booking.email.lower() != email:
            raise HTTPException(409, "booking_customer_mismatch")
        if booking.amount_cents <= 0:
            raise HTTPException(409, "booking_amount_invalid")
        total = booking.amount_cents
        names = [f"Class booking {booking.reference}"]
    else:
        if not data.items:
            raise HTTPException(400, "invalid_checkout")
        if any(item.id in {"hour50", "class50"} for item in data.items) and (
            len(data.items) != 1 or data.items[0].quantity != 1
        ):
            raise HTTPException(400, "hour_pass_one_per_order")
        for item in data.items:
            product = FITNESS_PRODUCTS.get(item.id) or SHOP_PRODUCTS.get(item.id)
            quantity = min(10, max(1, item.quantity))
            if not product:
                raise HTTPException(400, "unknown_product")
            total += product["price"] * quantity
            credits += product["credits"] * quantity
            names.append(f"{quantity}× {product['name']}")

    existing = db.scalar(select(core.PaymentOrder).where(core.PaymentOrder.reference == reference))
    if existing:
        if existing.email != email or existing.amount_cents != total or existing.booking_reference != booking_reference:
            raise HTTPException(409, "reference_conflict")
        raise HTTPException(409, "checkout_already_created")

    if booking_reference:
        active_order = db.scalar(
            select(core.PaymentOrder)
            .where(
                core.PaymentOrder.booking_reference == booking_reference,
                core.PaymentOrder.status.in_(["pending", "paid"]),
            )
            .order_by(core.PaymentOrder.created_at.desc())
            .limit(1)
        )
        if active_order:
            if active_order.status == "paid":
                raise HTTPException(409, "booking_already_paid")
            if active_order.provider_payment_id:
                try:
                    checkout = _sumup_request(f"/v0.1/checkouts/{active_order.provider_payment_id}")
                    status = str(checkout.get("status", "")).upper()
                    hosted_url = str(checkout.get("hosted_checkout_url") or "")
                    if status == "PENDING" and hosted_url:
                        return {
                            "ok": True,
                            "provider": "sumup",
                            "hosted_checkout_url": hosted_url,
                            "url": hosted_url,
                            "checkoutId": active_order.provider_payment_id,
                            "reference": active_order.reference,
                            "bookingReference": booking_reference,
                            "reused": True,
                        }
                    if status == "PAID":
                        _sync_sumup_order(checkout, db, None)
                        raise HTTPException(409, "booking_already_paid")
                    if status in {"FAILED", "EXPIRED", "CANCELLED", "CANCELED"}:
                        active_order.status = "failed" if status == "FAILED" else "cancelled"
                        db.commit()
                    else:
                        raise HTTPException(409, "booking_checkout_already_active")
                except HTTPException as exc:
                    # Only provider-state failures that explicitly closed the previous
                    # checkout allow a new attempt. Otherwise fail closed.
                    if exc.status_code == 409:
                        raise
                    raise HTTPException(503, "sumup_checkout_state_unavailable") from exc
            else:
                # Another request may be creating the provider checkout right now.
                raise HTTPException(409, "booking_checkout_already_active")

    order = core.PaymentOrder(
        reference=reference,
        email=email,
        first_name=data.customer.firstName.strip(),
        last_name=data.customer.lastName.strip(),
        amount_cents=total,
        credits=credits,
        booking_reference=booking_reference,
    )
    db.add(order)
    try:
        db.flush()
        if fitness_product:
            db.add(core.FitnessPresale(order_id=order.id, product_id=data.items[0].id, total_classes=fitness_product["classes"]))
        if not booking_reference and data.items and data.items[0].id == "hour50":
            db.add(HourPass(order_id=order.id, email=email, total_minutes=3000, used_minutes=0))
        if not booking_reference and data.items and data.items[0].id == "class50":
            db.add(ClassPack(order_id=order.id, email=email, total_classes=50, used_classes=0))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # The database uniqueness constraint serializes two checkout requests that
        # raced after the pre-check. Return/reuse the already-created provider
        # checkout instead of leaking a 500 or creating a second payment attempt.
        if booking_reference:
            active_order = db.scalar(
                select(core.PaymentOrder)
                .where(
                    core.PaymentOrder.booking_reference == booking_reference,
                    core.PaymentOrder.status.in_(["pending", "paid"]),
                )
                .order_by(core.PaymentOrder.created_at.desc())
                .limit(1)
            )
            if active_order:
                if active_order.status == "paid":
                    raise HTTPException(409, "booking_already_paid") from exc
                if active_order.provider_payment_id:
                    checkout = _sumup_request(f"/v0.1/checkouts/{active_order.provider_payment_id}")
                    if str(checkout.get("status", "")).upper() == "PENDING" and checkout.get("hosted_checkout_url"):
                        return {
                            "ok": True,
                            "provider": "sumup",
                            "hosted_checkout_url": checkout["hosted_checkout_url"],
                            "url": checkout["hosted_checkout_url"],
                            "checkoutId": active_order.provider_payment_id,
                            "reference": active_order.reference,
                            "bookingReference": booking_reference,
                            "reused": True,
                        }
                raise HTTPException(409, "booking_checkout_already_active") from exc
        raise HTTPException(409, "checkout_already_created") from exc

    origin = _checkout_origin(request)
    try:
        checkout = _sumup_request("/v0.1/checkouts", method="POST", payload={
            "checkout_reference": reference,
            "amount": float(Decimal(total) / Decimal(100)),
            "currency": "EUR",
            "merchant_code": merchant,
            "description": (("Classy Fitness Vorverkauf · " if fitness_product else "Classy Pilates · ") + ", ".join(names))[:255],
            "return_url": f"{origin}/api/checkout/sumup-return",
            "redirect_url": f"{origin}/api/checkout/sumup-return?reference={reference}",
            "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(),
            "hosted_checkout": {"enabled": True},
        })
        if not checkout.get("id") or not checkout.get("hosted_checkout_url"):
            raise HTTPException(502, "sumup_checkout_incomplete")
        order.provider_payment_id = str(checkout["id"])
        db.commit()
        return {
            "ok": True,
            "provider": "sumup",
            "hosted_checkout_url": checkout["hosted_checkout_url"],
            "url": checkout["hosted_checkout_url"],
            "checkoutId": checkout["id"],
            "reference": reference,
            "bookingReference": booking_reference,
        }
    except HTTPException:
        order.status = "failed"
        booking_id = None
        if booking_reference:
            booking = db.scalar(select(core.Booking).where(core.Booking.reference == booking_reference))
            if booking and booking.payment_status == "pending":
                booking_id = booking.id
        db.commit()

        release_error = None
        if booking_id is not None:
            from mindbody_sync import cancel_local_booking_strict
            try:
                cancel_local_booking_strict(booking_id)
            except Exception as exc:
                release_error = str(exc)[:1500]

            booking = db.scalar(
                select(core.Booking).where(core.Booking.id == booking_id).with_for_update()
            )
            if booking and booking.payment_status == "pending":
                booking.payment_status = "failed"
                booking.payment_method = "sumup"
                booking.status = "cancelled"
                if release_error:
                    booking.mindbody_sync_status = "cancel_failed"
                    booking.mindbody_sync_error = release_error
                db.commit()
        raise


@app.post("/api/checkout/sumup-return", status_code=204)
def sumup_webhook(event: dict, background_tasks: BackgroundTasks, db: Session = Depends(core.db_session)):
    checkout_id = str(event.get("id") or event.get("checkout_id") or "").strip()
    if not checkout_id:
        reference = str(event.get("checkout_reference") or "").strip()[:80]
        if reference:
            order = db.scalar(select(core.PaymentOrder).where(core.PaymentOrder.reference == reference))
            checkout_id = order.provider_payment_id if order and order.provider_payment_id else ""
    if not checkout_id:
        return Response(status_code=204)
    checkout = _sumup_request(f"/v0.1/checkouts/{checkout_id}")
    _sync_sumup_order(checkout, db, background_tasks)
    return Response(status_code=204)


@app.get("/api/checkout/sumup-return")
def sumup_return(reference: str, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(core.db_session)):
    origin = _checkout_origin(request)
    order = db.scalar(select(core.PaymentOrder).where(core.PaymentOrder.reference == reference[:80]))
    if not order or not order.provider_payment_id:
        return RedirectResponse(f"{origin}/shop?payment=failed&provider=sumup")
    try:
        checkout = _sumup_request(f"/v0.1/checkouts/{order.provider_payment_id}")
        synced = _sync_sumup_order(checkout, db, background_tasks)
        state = synced.status if synced else "failed"
        payment = "success" if state == "paid" else ("failed" if state in {"failed", "cancelled", "paid_cancelled"} else "pending")
    except HTTPException as exc:
        payment = "pending" if exc.status_code in {502, 503} else "failed"

    if order.booking_reference:
        return RedirectResponse(
            f"{origin}/?payment={payment}&provider=sumup&flow=booking&bookingReference={order.booking_reference}&reference={order.reference}#schedule"
        )
    if db.get(core.FitnessPresale, order.id) is not None:
        return RedirectResponse(f"{origin}/classfit?payment={payment}&provider=sumup&reference={order.reference}")
    return RedirectResponse(f"{origin}/shop?payment={payment}&provider=sumup&reference={order.reference}")


@app.get("/api/checkout/status")
def checkout_status(reference: str, background_tasks: BackgroundTasks, db: Session = Depends(core.db_session)):
    normalized = reference.strip()[:80]
    if not normalized:
        raise HTTPException(400, "invalid_reference")
    order = db.scalar(select(core.PaymentOrder).where(core.PaymentOrder.reference == normalized))
    if not order:
        raise HTTPException(404, "payment_order_not_found")
    if order.provider_payment_id:
        checkout = _sumup_request(f"/v0.1/checkouts/{order.provider_payment_id}")
        synced = _sync_sumup_order(checkout, db, background_tasks)
        if synced:
            order = synced
    fitness = db.get(core.FitnessPresale, order.id)
    return {
        "ok": True,
        "provider": "sumup",
        "reference": order.reference,
        "bookingReference": order.booking_reference,
        "fitness_presale": bool(fitness),
        "fitness_courses": fitness.total_classes if fitness and order.status == "paid" and fitness.paid_at else 0,
        "status": order.status,
        "paid": order.status == "paid",
        "credited": bool(order.credited),
        "credits": int(order.credits or 0),
    }


def _drop_route(path: str, method: str):
    method = method.upper()
    app.router.routes[:] = [
        route for route in app.router.routes
        if not (getattr(route, "path", None) == path and method in (getattr(route, "methods", set()) or set()))
    ]


for _path, _method in [
    ("/api/staff/classes", "POST"),
    ("/api/staff/classes/{class_id}", "PATCH"),
    ("/api/staff/classes/{class_id}", "DELETE"),
    ("/api/staff/class-passes/sell", "POST"),
    ("/api/bookings", "POST"),
]:
    _drop_route(_path, _method)


def _plus_months(value: datetime, months: int) -> datetime:
    year = value.year + (value.month - 1 + months) // 12
    month = (value.month - 1 + months) % 12 + 1
    month_lengths = [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    day = min(value.day, month_lengths[month - 1])
    return value.replace(year=year, month=month, day=day)


def _local_time(value: datetime) -> str:
    try:
        return core.as_utc(value).astimezone(BERLIN).strftime("%d.%m.%Y · %H:%M")
    except Exception:
        return str(value)


def _session_snapshot(c: core.ClassSession):
    return {
        "title": c.title,
        "type": c.class_type,
        "starts_at": c.starts_at,
        "studio": c.studio.name if c.studio else c.studio_id,
        "coach": c.coach.display_name if c.coach else "—",
        "duration": c.duration,
        "capacity": c.capacity,
    }


def _smtp_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _send_notification(notification_id: int, recipient: str, subject: str, body: str):
    host = os.getenv("SMTP_HOST", "").strip()
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASS", "")
    sender = os.getenv("SMTP_FROM", user or "info@classypilates.de").strip()
    port = int(os.getenv("SMTP_PORT", "587"))
    use_ssl = _smtp_bool("SMTP_SSL", False)
    use_starttls = _smtp_bool("SMTP_STARTTLS", not use_ssl)
    status, error = "sent", ""
    try:
        if not host:
            raise RuntimeError("SMTP_HOST is not configured")
        paragraphs = [part.strip() for part in body.split("\n\n") if part.strip()]
        heading = paragraphs.pop(0) if paragraphs else subject
        core.send_transactional_email(recipient, subject, heading, paragraphs)
    except Exception as exc:
        status, error = "failed", str(exc)[:1500]
    with core.SessionLocal() as db:
        row = db.get(ClassNotification, notification_id)
        if row:
            row.status = status
            row.error = error
            row.sent_at = datetime.now(timezone.utc) if status == "sent" else None
            db.commit()


def _notification_copy(language: str, event_type: str, booking: core.Booking, before: dict, after: dict, changed: list[str], credit_returned: bool = False):
    de = language == "de"
    name = (booking.customer_name or "").strip()
    hello = f"Hallo {name}," if name and de else (f"Hi {name}," if name else ("Hallo," if de else "Hi,"))
    if event_type == "cancelled":
        subject = "Dein Classy Pilates Kurs wurde abgesagt" if de else "Your Classy Pilates class was cancelled"
        credit_line = (
            "Dein verwendeter Class Credit wurde deinem Konto sofort wieder gutgeschrieben."
            if credit_returned and de else
            "Your used Class Credit was returned to your account immediately."
            if credit_returned else
            "Falls eine Rückerstattung nötig ist, wird sie entsprechend der gewählten Zahlungsart bearbeitet."
            if de else
            "If a refund is needed, it will be handled according to your payment method."
        )
        body = (
            f"{hello}\n\n"
            + ("leider wurde dein gebuchter Kurs abgesagt.\n\n" if de else "Unfortunately, your booked class has been cancelled.\n\n")
            + f"{after['title']} · {after['type']}\n{_local_time(after['starts_at'])}\n{after['studio']}\n"
            + (("Trainer: " if de else "Coach: ") + after['coach'] + "\n\n")
            + credit_line
            + ("\n\nDein Classy Pilates Team" if de else "\n\nYour Classy Pilates team")
        )
        return subject, body
    trainer_only = changed and set(changed) == {"coach"}
    subject = (
        "Trainerwechsel bei deinem Classy Pilates Kurs" if trainer_only and de else
        "Coach change for your Classy Pilates class" if trainer_only else
        "Änderung zu deinem Classy Pilates Kurs" if de else
        "Update to your Classy Pilates class"
    )
    labels = {
        "title": ("Kurs", "Class"), "type": ("Typ", "Type"), "starts_at": ("Termin", "Time"),
        "studio": ("Studio", "Studio"), "coach": ("Trainer", "Coach"), "duration": ("Dauer", "Duration"),
        "capacity": ("Kapazität", "Capacity"),
    }
    change_lines = []
    for key in changed:
        old = _local_time(before[key]) if key == "starts_at" else before[key]
        new = _local_time(after[key]) if key == "starts_at" else after[key]
        label = labels.get(key, (key, key))[0 if de else 1]
        suffix = " Min." if key == "duration" else ""
        change_lines.append(f"{label}: {old}{suffix} → {new}{suffix}")
    body = (
        f"{hello}\n\n"
        + ("bei deinem gebuchten Kurs hat sich etwas geändert. Hier sind die Änderungen:\n\n" if de else "Something changed in your booked class. Here are the updates:\n\n")
        + "\n".join(change_lines)
        + "\n\n"
        + f"{after['title']} · {after['type']}\n{_local_time(after['starts_at'])}\n{after['studio']}\n"
        + (("Trainer: " if de else "Coach: ") + after['coach'])
        + ("\n\nDeine Buchung bleibt bestehen.\n\nDein Classy Pilates Team" if de else "\n\nYour booking remains active.\n\nYour Classy Pilates team")
    )
    return subject, body


def _queue_class_notifications(db: Session, c: core.ClassSession, event_type: str, before: dict, after: dict, changed: list[str], background: BackgroundTasks, refunded_booking_ids: set[int] | None = None):
    bookings = db.scalars(select(core.Booking).where(core.Booking.class_id == c.id, core.Booking.status.in_(["reserved", "cancelled"]))).all()
    queued = 0
    seen = set()
    for booking in bookings:
        email = (booking.email or "").strip().lower()
        if not email or email in seen:
            continue
        seen.add(email)
        pref = db.get(BookingPreference, booking.id)
        language = (pref.language if pref else "en").lower()
        subject, body = _notification_copy(language, event_type, booking, before, after, changed, booking.id in (refunded_booking_ids or set()))
        row = ClassNotification(class_id=c.id, booking_id=booking.id, event_type=event_type, recipient=email, subject=subject)
        db.add(row)
        db.flush()
        background.add_task(_send_notification, row.id, email, subject, body)
        queued += 1
    return queued


@app.post("/api/staff/classes")
def create_class_v2(data: ClassInV2, user: core.User = Depends(core.require("classes.create")), db: Session = Depends(core.db_session)):
    from mindbody_sync import MindbodyError, capability_status, create_remote_class_series
    coach_id = data.coach_id
    if user.coach and not core.can(user, "classes.edit"):
        coach_id = user.coach.id
    studio = db.get(core.Studio, data.studio_id)
    if not studio:
        raise HTTPException(400, "invalid_studio")
    title = data.title.strip()
    if not 2 <= len(title) <= 180:
        raise HTTPException(400, "invalid_class_title")
    repeat_months = min(36, max(1, int(data.repeat_months or 1)))

    if capability_status()["configured"]:
        try:
            result = create_remote_class_series(
                studio_id=data.studio_id,
                title=title,
                class_description_id=data.mindbody_class_description_id,
                coach_id=coach_id,
                starts_at=data.starts_at,
                duration=data.duration,
                capacity=data.capacity,
                repeat_months=repeat_months,
            )
        except MindbodyError as exc:
            code = str(exc)
            status = 409 if code.startswith("mindbody_") else 503
            raise HTTPException(status, code) from exc
        classes = result.get("classes") or []
        return {
            "class": classes[0] if classes else None,
            "created_count": int(result.get("created_count", 0)),
            "requested_count": repeat_months,
            "recurrence": "monthly",
            "mindbody": True,
            "remote_schedule_ids": result.get("remote_schedule_ids", []),
            "remote_instance_ids": result.get("remote_instance_ids", []),
        }

    description = data.description.strip()[:2000]
    created = []
    for month in range(repeat_months):
        starts_at = _plus_months(data.starts_at, month)
        duplicate = db.scalar(select(core.ClassSession.id).where(
            core.ClassSession.studio_id == data.studio_id,
            core.ClassSession.title == title,
            core.ClassSession.starts_at == starts_at,
            core.ClassSession.status == "active",
        ))
        if duplicate:
            continue
        row = core.ClassSession(
            studio_id=data.studio_id, title=title, description=description, class_type=data.class_type,
            coach_id=coach_id, starts_at=starts_at, duration=min(180, max(15, data.duration)),
            capacity=min(100, max(1, data.capacity)), created_by=user.id,
        )
        db.add(row); db.flush(); created.append(row)
    if not created:
        raise HTTPException(409, "all_recurring_classes_exist")
    db.commit()
    return {"class": core.class_dict(created[0], db), "created_count": len(created), "requested_count": repeat_months, "recurrence": "monthly"}


@app.patch("/api/staff/classes/{class_id}")
def edit_class_v2(class_id: int, data: ClassInV2, background_tasks: BackgroundTasks, user: core.User = Depends(core.current_user), db: Session = Depends(core.db_session)):
    c = db.get(core.ClassSession, class_id)
    if not c:
        raise HTTPException(404, "not_found")
    if not core.can(user, "classes.edit"):
        if not (core.can(user, "classes.edit_own") and user.coach and c.coach_id == user.coach.id):
            raise HTTPException(403, "permission_denied")
    before = _session_snapshot(c)

    if c.mindbody_class_id:
        # Mindbody Public API can update a class schedule, but it does not expose a
        # write endpoint for arbitrary Class Description name/body edits. Keep those
        # fields provider-owned while allowing schedule/location/capacity/coach edits.
        unsupported = []
        if data.title.strip() != c.title:
            unsupported.append("title")
        if data.description.strip()[:2000] != (c.description or ""):
            unsupported.append("description")
        if data.class_type != c.class_type:
            unsupported.append("type")
        if unsupported:
            raise HTTPException(409, detail={
                "error": "mindbody_class_description_managed",
                "fields": unsupported,
            })

        coach_id = data.coach_id if core.can(user, "classes.edit") else (user.coach.id if user.coach else c.coach_id)
        from mindbody_sync import MindbodyError, update_remote_class_schedule
        try:
            provider = update_remote_class_schedule(
                c.id,
                studio_id=data.studio_id,
                coach_id=coach_id,
                starts_at=data.starts_at,
                duration=data.duration,
                capacity=data.capacity,
            )
        except MindbodyError as exc:
            raise HTTPException(503, str(exc)) from exc

        db.expire_all()
        refreshed = db.get(core.ClassSession, class_id)
        if not refreshed:
            raise HTTPException(404, "not_found_after_mindbody_update")
        after = _session_snapshot(refreshed)
        changed = [k for k in ("title", "type", "starts_at", "studio", "coach", "duration", "capacity") if before[k] != after[k]]
        queued = _queue_class_notifications(db, refreshed, "updated", before, after, changed, background_tasks) if changed else 0
        db.commit()
        return {
            "class": core.class_dict(refreshed, db),
            "notifications_queued": queued,
            "changed": changed,
            "mindbody": True,
            "mindbody_scope": provider.get("scope"),
        }

    studio = db.get(core.Studio, data.studio_id)
    if not studio:
        raise HTTPException(400, "invalid_studio")
    title = data.title.strip()
    if not 2 <= len(title) <= 180:
        raise HTTPException(400, "invalid_class_title")
    c.studio_id = data.studio_id
    c.title = title
    c.description = data.description.strip()[:2000]
    c.class_type = data.class_type
    c.starts_at = data.starts_at
    c.duration = min(180, max(15, data.duration))
    c.capacity = min(100, max(1, data.capacity))
    c.studio = studio
    if core.can(user, "classes.edit"):
        c.coach_id = data.coach_id
        c.coach = db.get(core.Coach, data.coach_id) if data.coach_id else None
    db.flush()
    after = _session_snapshot(c)
    changed = [k for k in ("title", "type", "starts_at", "studio", "coach", "duration", "capacity") if before[k] != after[k]]
    queued = _queue_class_notifications(db, c, "updated", before, after, changed, background_tasks) if changed else 0
    db.commit()
    return {"class": core.class_dict(c, db), "notifications_queued": queued, "changed": changed}


@app.delete("/api/staff/classes/{class_id}")
def delete_class_v2(class_id: int, background_tasks: BackgroundTasks, user: core.User = Depends(core.require("classes.delete")), db: Session = Depends(core.db_session)):
    c = db.get(core.ClassSession, class_id)
    if not c:
        raise HTTPException(404, "not_found")
    before = _session_snapshot(c)
    if c.mindbody_class_id:
        from mindbody_sync import WriteClient
        try:
            WriteClient.from_env().cancel_single_class(str(c.mindbody_class_id))
        except Exception as exc:
            raise HTTPException(503, "mindbody_class_cancellation_unavailable") from exc
    c.status = "cancelled"
    refunded = set()
    bookings = db.scalars(select(core.Booking).where(core.Booking.class_id == c.id, core.Booking.status == "reserved").order_by(core.Booking.id).with_for_update()).all()
    for booking in bookings:
        if core.cancel_booking_for_studio(booking, db):
            refunded.add(booking.id)
        if c.mindbody_class_id:
            booking.mindbody_sync_status = "cancelled"
            booking.mindbody_sync_error = ""
            booking.mindbody_synced_at = datetime.now(timezone.utc)
    db.flush()
    after = _session_snapshot(c)
    queued = _queue_class_notifications(db, c, "cancelled", before, after, [], background_tasks, refunded)
    db.commit()
    return {"ok": True, "notifications_queued": queued, "credits_returned": len(refunded)}


@app.post("/api/staff/class-passes/sell")
def sell_class_pass_v2(data: ClassPassSaleInV2, user: core.User = Depends(core.require("customers.manage")), db: Session = Depends(core.db_session)):
    mode = data.mode.strip().lower()
    if mode not in {"account", "gift"}:
        raise HTTPException(400, "invalid_mode")
    credits = int(data.credits)
    if credits not in ALLOWED_PACKS:
        raise HTTPException(400, "invalid_pack_size")
    payment_method = data.payment_method.strip().lower() or "cash"
    amount_cents = int(data.amount_cents) if data.amount_cents is not None else KNOWN_PACK_PRICES.get(credits)
    if amount_cents is None or amount_cents < 0:
        raise HTTPException(400, "price_required_for_pack")
    now = datetime.now(timezone.utc)
    if mode == "account":
        if not data.customer_id:
            raise HTTPException(400, "customer_required")
        customer = db.get(core.User, data.customer_id)
        if not customer or core.portal_for(customer) != "/account":
            raise HTTPException(404, "customer_not_found")
        profile = db.scalar(select(core.CustomerProfile).where(core.CustomerProfile.user_id == customer.id).with_for_update())
        if not profile:
            profile = core.CustomerProfile(user_id=customer.id)
            db.add(profile)
            db.flush()
        profile.credits += credits
        sale = core.ClassPassSale(
            mode="account", credits=credits, amount_cents=amount_cents, payment_method=payment_method,
            customer_user_id=customer.id, redeemed_by_user_id=customer.id, created_by=user.id,
            status="assigned", redeemed_at=now,
        )
        db.add(sale)
        db.commit()
        db.refresh(sale)
        return {"sale": {"id": sale.id, "mode": sale.mode, "credits": credits, "amount_cents": amount_cents, "customer_id": customer.id, "balance": profile.credits, "status": sale.status}}
    code = "CLASSY-" + os.urandom(3).hex().upper() + "-" + os.urandom(3).hex().upper()
    while db.scalar(select(core.ClassPassSale.id).where(core.ClassPassSale.code == code)):
        code = "CLASSY-" + os.urandom(3).hex().upper() + "-" + os.urandom(3).hex().upper()
    sale = core.ClassPassSale(mode="gift", credits=credits, amount_cents=amount_cents, payment_method=payment_method, code=code, created_by=user.id, status="active")
    db.add(sale)
    db.commit()
    db.refresh(sale)
    return {"sale": {"id": sale.id, "mode": sale.mode, "credits": credits, "amount_cents": amount_cents, "code": code, "status": sale.status}}


def _mindbody_booking_error_code(raw: str) -> str:
    provider_error = (raw or "").casefold()
    if "invalid user token" in provider_error or "deniedaccess" in provider_error:
        return "mindbody_auth_failed"
    if "required" in provider_error and ("firstname" in provider_error or "lastname" in provider_error or "mobile" in provider_error):
        return "mindbody_profile_incomplete"
    if "permission" in provider_error:
        return "mindbody_permission_denied"
    if "full" in provider_error:
        return "class_full"
    if "timed out" in provider_error or "timeout" in provider_error:
        return "mindbody_timeout"
    if "cancelled" in provider_error or "not available" in provider_error:
        return "class_unavailable"
    return "mindbody_booking_failed"


def _hold_booking_background(booking_id: int) -> None:
    from mindbody_sync import hold_local_booking

    started = time.monotonic()
    hold_local_booking(booking_id)
    email_job = None
    with core.SessionLocal() as db:
        booking = db.scalar(
            select(core.Booking)
            .where(core.Booking.id == booking_id)
            .with_for_update()
        )
        if not booking:
            return
        if booking.mindbody_sync_status == "synced":
            if booking.payment_status == "paid" and booking.payment_method in {"class_credit", "hour_pass", "class_pack50"}:
                email_job = core.booking_email_data(booking)
            db.commit()
        else:
            booking.status = "cancelled"
            if booking.payment_method == "hour_pass":
                refund_hour_minutes(booking, db)
            if booking.payment_method == "class_pack50":
                refund_class_pack_credit(booking, db)
            if booking.payment_method == "class_credit":
                link = db.scalar(
                    select(core.CustomerBookingLink)
                    .where(core.CustomerBookingLink.booking_id == booking.id)
                )
                if link:
                    profile = db.scalar(
                        select(core.CustomerProfile)
                        .where(core.CustomerProfile.user_id == link.user_id)
                        .with_for_update()
                    )
                    if profile:
                        profile.credits += 1
                booking.payment_method = "class_credit_refunded"
            if booking.payment_status != "paid" or booking.payment_method in {"class_credit_refunded", "hour_pass_refunded", "class_pack50_refunded"}:
                booking.payment_status = "failed"
            db.commit()
    elapsed = time.monotonic() - started
    try:
        with core.SessionLocal() as db:
            status_row = db.get(core.Booking, booking_id)
            if status_row:
                print(
                    f"Mindbody checkout hold: ref={status_row.reference} "
                    f"status={status_row.mindbody_sync_status} elapsed={elapsed:.2f}s "
                    f"error={_mindbody_booking_error_code(status_row.mindbody_sync_error) if status_row.mindbody_sync_error else 'none'}",
                    flush=True,
                )
    except Exception as exc:
        print(f"Mindbody checkout hold logging failed: {type(exc).__name__}", flush=True)
    if email_job:
        core.send_transactional_email(*email_job)
        # The seat has been held and the Classy entitlement was already debited.
        # Only the explicitly configured zero-EUR private provider option may
        # settle this exact Mindbody VisitId. Never delay the HTTP booking call.
        try:
            from mindbody_prepaid_settlement import enabled, settle_prepaid_visit
            if enabled():
                outcome = settle_prepaid_visit(booking_id)
                print(
                    "Prepaid Mindbody visit settlement:",
                    outcome.get("status", "unknown"),
                    flush=True,
                )
        except Exception as exc:
            # A provider rejection must not consume another Classy credit or
            # cancel a genuine paid local booking. It stays flagged for review.
            print(
                "Prepaid Mindbody visit settlement background error:",
                type(exc).__name__, flush=True,
            )


@app.get("/api/bookings/sync-status")
def public_booking_sync_status(
    reference: str,
    user: Optional[core.User] = Depends(core.optional_user),
    db: Session = Depends(core.db_session),
):
    if not user or core.portal_for(user) != "/account":
        raise HTTPException(401, "authentication_required")
    booking = db.scalar(
        select(core.Booking)
        .where(
            core.Booking.reference == reference.strip().upper(),
            func.lower(core.Booking.email) == user.email.lower(),
            core.Booking.source == "website",
        )
        .limit(1)
    )
    if not booking:
        raise HTTPException(404, "booking_not_found")
    ready = booking.mindbody_sync_status in {"synced", "local"}
    failed = booking.mindbody_sync_status == "failed" or booking.status == "cancelled"
    return {
        "reference": booking.reference,
        "sync_status": booking.mindbody_sync_status,
        "booking_status": booking.status,
        "payment_status": booking.payment_status,
        "credit_used": booking.payment_method in {"class_credit", "hour_pass", "class_pack50"},
        "ready": ready,
        "failed": failed,
        "error": _mindbody_booking_error_code(booking.mindbody_sync_error) if failed else "",
    }


@app.post("/api/bookings")
def public_booking_v2(data: PublicBookingInV2, background_tasks: BackgroundTasks, user: Optional[core.User] = Depends(core.optional_user), db: Session = Depends(core.db_session)):
    base = core.PublicBookingIn(
        classId=data.classId, email=data.email, firstName=data.firstName, lastName=data.lastName, phone=data.phone,
        spot=data.spot, paymentMethod=data.paymentMethod, studioId=data.studioId, title=data.title, classType=data.classType,
        startsAt=data.startsAt, duration=data.duration, capacity=data.capacity, coachName=data.coachName,
    )
    c = core.resolve_public_class(base, user, db)
    if not c or c.status != "active":
        raise HTTPException(409, "class_unavailable")
    if core.as_utc(c.starts_at) <= datetime.now(timezone.utc):
        raise HTTPException(409, "class_started")

    duplicate = db.scalar(
        select(core.Booking)
        .where(
            core.Booking.class_id == c.id,
            core.Booking.email == data.email.lower(),
            core.Booking.status == "reserved",
        )
        .order_by(core.Booking.created_at.desc())
        .limit(1)
    )
    if duplicate:
        same_customer = bool(
            user
            and core.portal_for(user) == "/account"
            and user.email.lower() == data.email.lower()
            and duplicate.source == "website"
        )
        if (
            same_customer
            and duplicate.payment_status in {"paid", "pending"}
            and duplicate.mindbody_sync_status in {"pending", "syncing", "synced", "local"}
        ):
            return {
                "booking": {"reference": duplicate.reference},
                "payment_status": duplicate.payment_status,
                "credit_used": duplicate.payment_method in {"class_credit", "hour_pass"},
                "credits_remaining": None,
                "sync_status": duplicate.mindbody_sync_status,
                "resumed": True,
            }
        raise HTTPException(409, "duplicate_booking")

    # Serialize Classy booking attempts without taking a row lock that can be
    # blocked by the Mindbody mirror while it refreshes class metadata.
    if core.engine.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 810000000 + int(c.id)})
        c = db.get(core.ClassSession, c.id, populate_existing=True)
    else:
        c = db.scalar(
            select(core.ClassSession)
            .where(core.ClassSession.id == c.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    if not c or c.status != "active":
        raise HTTPException(409, "class_unavailable")
    live_reserved = db.scalar(
        select(func.count(core.Booking.id)).where(
            core.Booking.class_id == c.id,
            core.Booking.status == "reserved",
        )
    ) or 0
    reserved = int(c.imported_bookings or 0) + int(live_reserved)
    if reserved >= c.capacity:
        raise HTTPException(409, "class_full")
    if data.spot:
        if data.spot <= int(c.imported_bookings or 0):
            raise HTTPException(409, "spot_taken")
        spot_taken = db.scalar(
            select(core.Booking).where(
                core.Booking.class_id == c.id,
                core.Booking.spot_number == data.spot,
                core.Booking.status == "reserved",
            )
        )
        if spot_taken:
            raise HTTPException(409, "spot_taken")

    ref = "CP-" + os.urandom(4).hex().upper()
    use_credit = False
    use_hour_pass = False
    use_class_pack = False
    class_pack_id = None
    hour_allocations = []
    profile = None
    first_name = data.firstName.strip()
    last_name = data.lastName.strip()
    booking_phone = data.phone.strip()
    if user and core.portal_for(user) == "/account" and user.email.lower() == data.email.lower():
        profile = db.scalar(
            select(core.CustomerProfile)
            .where(core.CustomerProfile.user_id == user.id)
            .with_for_update()
        )
        first_name = first_name or (user.first_name or "").strip()
        last_name = last_name or (user.last_name or "").strip()
        if not booking_phone and profile:
            booking_phone = (profile.phone or "").strip()
        credit_allowed = data.useCredit is not False
        if data.paymentMethod == "hour_pass" and credit_allowed:
            hour_allocations = reserve_hour_minutes(user.email, int(c.duration), c.starts_at, db)
            use_hour_pass = True
        elif data.paymentMethod == "class_pack50" and credit_allowed:
            class_pack_id = reserve_class_pack_credit(user.email, c.starts_at, db)
            use_class_pack = True
        elif data.paymentMethod == "class_credit" and profile and profile.credits > 0 and credit_allowed:
            profile.credits -= 1
            use_credit = True
        elif data.useCredit is True:
            raise HTTPException(409, "class_credit_unavailable")

    booking = core.Booking(
        reference=ref,
        class_id=c.id,
        customer_name=(first_name + " " + last_name).strip(),
        email=data.email.lower(),
        phone=booking_phone,
        spot_number=data.spot,
        payment_method="class_pack50" if use_class_pack else ("hour_pass" if use_hour_pass else ("class_credit" if use_credit else "sumup")),
        payment_status="paid" if (use_credit or use_hour_pass or use_class_pack) else "pending",
        amount_cents=0 if (use_credit or use_hour_pass or use_class_pack) else 2800,
        mindbody_sync_status="pending" if c.mindbody_class_id else "local",
    )
    db.add(booking)
    db.flush()
    for pass_id, minutes in hour_allocations:
        db.add(HourPassUsage(pass_id=pass_id, booking_id=booking.id, minutes=minutes))
    if class_pack_id is not None:
        db.add(ClassPackUsage(pass_id=class_pack_id, booking_id=booking.id))
    if user and core.portal_for(user) == "/account" and user.email.lower() == data.email.lower():
        db.add(core.CustomerBookingLink(booking_id=booking.id, user_id=user.id))

    language = data.language.strip().lower()
    if language not in {"de", "en"}:
        language = "en"
    db.add(BookingPreference(
        booking_id=booking.id,
        language=language,
        sepa_account_holder=data.sepaAccountHolder.strip()[:180] if data.sepaMandateAccepted else "",
        sepa_iban_last4=data.sepaIbanLast4.strip()[-4:] if data.sepaMandateAccepted else "",
        sepa_mandate_accepted_at=datetime.now(timezone.utc) if data.sepaMandateAccepted else None,
    ))
    db.commit()

    if c.mindbody_class_id:
        # Do not use FastAPI BackgroundTasks here. Starlette waits for those tasks
        # before the ASGI request fully completes, and nginx can buffer that response,
        # which made the browser hit its checkout timeout while Mindbody was still
        # working. Submit to a dedicated executor so /api/bookings returns immediately.
        BOOKING_HOLD_EXECUTOR.submit(_hold_booking_background, booking.id)
    elif use_credit or use_hour_pass or use_class_pack:
        background_tasks.add_task(core.send_transactional_email, *core.booking_email_data(booking))

    return {
        "booking": {"reference": ref},
        "payment_status": booking.payment_status,
        "credit_used": use_credit or use_hour_pass or use_class_pack,
        "credits_remaining": profile.credits if profile else None,
        "hour_minutes_remaining": active_hour_minutes(user.email, db) if user else 0,
        "class_pack_credits_remaining": active_class_pack_credits(user.email, db) if user else 0,
        "language": language,
        "sync_status": booking.mindbody_sync_status,
    }


@app.get("/api/staff/booking-preferences")
def staff_booking_preferences(user: core.User = Depends(core.require("bookings.view")), db: Session = Depends(core.db_session)):
    rows = db.execute(
        select(core.Booking.reference, BookingPreference.language, BookingPreference.sepa_iban_last4, BookingPreference.sepa_mandate_accepted_at)
        .join(BookingPreference, BookingPreference.booking_id == core.Booking.id)
        .order_by(core.Booking.created_at.desc())
        .limit(500)
    ).all()
    return {"preferences": [
        {"reference": ref, "language": language, "sepa": bool(last4), "iban_last4": last4 or "", "mandate_at": mandate.isoformat() if mandate else None}
        for ref, language, last4, mandate in rows
    ]}


@app.get("/api/staff/class-notifications")
def staff_class_notifications(user: core.User = Depends(core.require("classes.view")), db: Session = Depends(core.db_session)):
    rows = db.scalars(select(ClassNotification).order_by(ClassNotification.created_at.desc()).limit(100)).all()
    return {"notifications": [
        {"id": x.id, "class_id": x.class_id, "event_type": x.event_type, "recipient": x.recipient, "subject": x.subject, "status": x.status, "error": x.error, "created_at": x.created_at.isoformat(), "sent_at": x.sent_at.isoformat() if x.sent_at else None}
        for x in rows
    ]}


@app.get("/api/staff/memberships")
def staff_memberships(user: core.User = Depends(core.require("customers.view")), db: Session = Depends(core.db_session)):
    rows = db.scalars(select(Membership).order_by(Membership.created_at.desc()).limit(200)).all()
    result = []
    for row in rows:
        customer = db.get(core.User, row.customer_user_id)
        result.append({
            "id": row.id, "customer_id": row.customer_user_id,
            "customer": ((customer.first_name + " " + customer.last_name).strip() or customer.email) if customer else str(row.customer_user_id),
            "email": customer.email if customer else "", "amount_cents": row.amount_cents,
            "credits_per_month": row.credits_per_month, "payment_method": row.payment_method,
            "status": row.status, "provider_status": row.provider_status, "starts_on": row.starts_on,
            "next_charge_at": row.next_charge_at.isoformat() if row.next_charge_at else None,
        })
    return {"memberships": result, "automatic_debit_ready": bool(os.getenv("SEPA_PROVIDER_KEY"))}


@app.post("/api/staff/memberships")
def create_membership(data: MembershipIn, user: core.User = Depends(core.require("customers.manage")), db: Session = Depends(core.db_session)):
    customer = db.get(core.User, data.customer_id)
    if not customer or core.portal_for(customer) != "/account":
        raise HTTPException(404, "customer_not_found")
    if data.amount_cents <= 0 or data.credits_per_month <= 0:
        raise HTTPException(400, "invalid_membership")
    try:
        start = date.fromisoformat(data.starts_on)
    except Exception:
        raise HTTPException(400, "invalid_start_date")
    next_charge = datetime.combine(start, datetime.min.time(), tzinfo=BERLIN).astimezone(timezone.utc)
    provider_ready = bool(os.getenv("SEPA_PROVIDER_KEY"))
    membership = Membership(
        customer_user_id=customer.id, amount_cents=data.amount_cents, credits_per_month=data.credits_per_month,
        payment_method=data.payment_method, status="active", provider_status="ready" if provider_ready else "pending_provider",
        starts_on=data.starts_on, next_charge_at=next_charge, created_by=user.id,
    )
    db.add(membership)
    db.commit()
    db.refresh(membership)
    return {"membership": {"id": membership.id, "status": membership.status, "provider_status": membership.provider_status}}
