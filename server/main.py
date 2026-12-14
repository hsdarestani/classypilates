import csv
import io
import json
import os
import re
import secrets
import smtplib
import ssl
import html
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

import jwt
from dateutil import parser as date_parser
from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from openpyxl import load_workbook
from passlib.context import CryptContext
from pydantic import BaseModel, EmailStr
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, create_engine, func, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, joinedload, mapped_column, relationship, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:////data/classy.db")
JWT_SECRET = os.getenv("JWT_SECRET", secrets.token_hex(32))
JWT_TTL_HOURS = int(os.getenv("JWT_TTL_HOURS", "24"))
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "/data/uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
COACH_PHOTO_DIR = UPLOAD_DIR / "coach-photos"
COACH_PHOTO_DIR.mkdir(parents=True, exist_ok=True)
MAX_COACH_PHOTO_BYTES = 5 * 1024 * 1024

SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_FROM = os.getenv("SMTP_FROM", SMTP_USER).strip()
SMTP_SSL = os.getenv("SMTP_SSL", "true").lower() in {"1", "true", "yes", "on"}
SMTP_STARTTLS = os.getenv("SMTP_STARTTLS", "false").lower() in {"1", "true", "yes", "on"}
CREDIT_VALUE_BY_PRICE = {2800: 1, 11900: 5, 21900: 10, 39900: 20}


def send_transactional_email(
    to_email: str,
    subject: str,
    heading: str,
    paragraphs: list[str],
    cta: Optional[tuple[str, str]] = None,
) -> None:
    """Send one transactional email. Delivery failures never roll back business state."""
    if not all((SMTP_HOST, SMTP_USER, SMTP_PASS, SMTP_FROM, to_email)):
        return
    msg = EmailMessage()
    msg["From"] = SMTP_FROM
    msg["To"] = to_email
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False, usegmt=True)
    msg["Message-ID"] = make_msgid(domain="classypilates.de")
    if SMTP_USER:
        msg["Reply-To"] = SMTP_USER
    text = heading + "\n\n" + "\n\n".join(paragraphs)
    if cta:
        text += f"\n\n{cta[0]}: {cta[1]}"
    text += "\n\nClassy Pilates Frankfurt"
    msg.set_content(text)
    safe_heading = html.escape(heading)
    body = "".join(
        f'<p style="margin:0 0 14px;line-height:1.65;overflow-wrap:anywhere;word-break:break-word">{html.escape(str(p))}</p>'
        for p in paragraphs
    )
    cta_html = ""
    if cta:
        cta_label, cta_url = cta
        cta_html = (
            '<table role="presentation" cellspacing="0" cellpadding="0" style="margin:24px 0 28px">'
            '<tr><td style="border-radius:999px;background:#171715">'
            f'<a href="{html.escape(str(cta_url), quote=True)}" '
            'style="display:inline-block;padding:14px 22px;color:#ffffff;text-decoration:none;'
            'font-weight:700;font-size:15px;line-height:1.2">'
            f'{html.escape(str(cta_label))}</a></td></tr></table>'
        )
    msg.add_alternative(
        f"""<!doctype html><html><head><meta name="viewport" content="width=device-width"></head>
        <body style="margin:0;background:#eee9e1;font-family:Arial,Helvetica,sans-serif;color:#1c1b19">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="width:100%;background:#eee9e1;table-layout:fixed"><tr><td style="padding:28px 12px">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="width:100%;max-width:620px;margin:auto;background:#fff;border-radius:24px;overflow:hidden;table-layout:fixed">
        <tr><td style="background:#171715;color:#fff;padding:24px 32px;font-size:18px;letter-spacing:2px;font-weight:700">CLASSY PILATES <span style="color:#cabda9">FRANKFURT</span></td></tr>
        <tr><td style="padding:38px 32px"><div style="width:44px;height:4px;background:#b9a88f;margin-bottom:24px"></div>
        <h1 style="font-family:Georgia,serif;font-size:30px;line-height:1.15;margin:0 0 24px;font-weight:500;overflow-wrap:anywhere">{safe_heading}</h1>{body}{cta_html}
        <div style="margin-top:28px;padding-top:22px;border-top:1px solid #e8e2d9;font-size:13px;color:#706b64;line-height:1.6;overflow-wrap:anywhere">Classy Pilates Frankfurt<br><a href="https://classypilates.de" style="color:#706b64">classypilates.de</a></div>
        </td></tr></table><div style="max-width:620px;margin:14px auto 0;text-align:center;color:#89837a;font-size:11px">This is an automatic service email.</div>
        </td></tr></table></body></html>""",
        subtype="html",
    )
    try:
        if SMTP_SSL:
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=15, context=ssl.create_default_context()) as client:
                client.login(SMTP_USER, SMTP_PASS)
                client.send_message(msg)
        else:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as client:
                if SMTP_STARTTLS:
                    client.starttls(context=ssl.create_default_context())
                client.login(SMTP_USER, SMTP_PASS)
                client.send_message(msg)
    except Exception as exc:
        print(f"Transactional email delivery failed: {type(exc).__name__}", flush=True)


def booking_email_data(booking: "Booking") -> tuple[str, str, str, list[str]]:
    starts = as_utc(booking.klass.starts_at).astimezone(ZoneInfo("Europe/Berlin"))
    studio = booking.klass.studio.name
    subject = f"Buchungsbestätigung · {booking.klass.title}"
    heading = "Deine Buchung ist bestätigt"
    paragraphs = [
        f"Hallo {booking.customer_name or 'Classy Client'},",
        f"{booking.klass.title} · {starts.strftime('%d.%m.%Y um %H:%M Uhr')} · {studio}",
        f"Buchungsnummer: {booking.reference}",
        (f"Reformer/Platz: {booking.spot_number}" if booking.spot_number else "Dein Platz ist reserviert."),
        "Du kannst deine Buchung bis 12 Stunden vor Kursbeginn in deinem Kundenkonto stornieren.",
    ]
    return booking.email, subject, heading, paragraphs


def cancellation_email_data(booking: "Booking") -> tuple[str, str, str, list[str]]:
    starts = as_utc(booking.klass.starts_at).astimezone(ZoneInfo("Europe/Berlin"))
    if booking.payment_method == "sumup_credit_refunded":
        credits = 1 if booking.studio_cancelled_at else CREDIT_VALUE_BY_PRICE.get(int(booking.amount_cents or 0), 1)
        credit_text = (
            f"Für deine bestätigte SumUp Zahlung wurden deinem Classy Konto {credits} Class Credits gutgeschrieben."
            if credits != 1
            else "Für deine bestätigte SumUp Zahlung wurde deinem Classy Konto 1 Class Credit gutgeschrieben."
        )
    elif booking.payment_method == "class_credit_refunded":
        credit_text = "Der für diese Buchung verwendete Class Credit wurde deinem Classy Konto wieder gutgeschrieben."
    elif booking.payment_method == "hour_pass_refunded":
        credit_text = "Die verwendeten Kursminuten wurden deinem Stundenpaket gutgeschrieben. Das ursprüngliche Ablaufdatum bleibt bestehen."
    elif booking.payment_method == "class_pack50_refunded":
        credit_text = "Ein Kurs wurde deinem 50 Kurse Paket gutgeschrieben. Das ursprüngliche Ablaufdatum bleibt bestehen."
    elif booking.studio_cancelled_at and booking.payment_method == "sumup" and booking.payment_status == "paid":
        credit_text = "Dein Class Credit wird deinem Kundenkonto gutgeschrieben. Falls du noch kein Konto hast, registriere dich mit der E-Mail-Adresse deiner Buchung."
    else:
        credit_text = "Die Stornierung wurde erfolgreich bestätigt."
    return (
        booking.email,
        f"Stornierungsbestätigung · {booking.klass.title}",
        "Deine Buchung wurde storniert",
        [
            f"Hallo {booking.customer_name or 'Classy Client'},",
            f"{booking.klass.title} · {starts.strftime('%d.%m.%Y um %H:%M Uhr')} · {booking.klass.studio.name}",
            f"Buchungsnummer: {booking.reference}",
            credit_text,
        ],
    )

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

class UserRole(Base):
    __tablename__ = "user_roles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)

class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(String(255), default="")
    permissions_json: Mapped[str] = mapped_column(Text, default="[]")
    system: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def permissions(self):
        try:
            return json.loads(self.permissions_json or "[]")
        except Exception:
            return []

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    first_name: Mapped[str] = mapped_column(String(120), default="")
    last_name: Mapped[str] = mapped_column(String(120), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    roles: Mapped[list[Role]] = relationship(secondary="user_roles", lazy="selectin")
    coach: Mapped[Optional["Coach"]] = relationship(back_populates="user", uselist=False)
    customer_profile: Mapped[Optional["CustomerProfile"]] = relationship(back_populates="user", uselist=False)

class CustomerProfile(Base):
    __tablename__ = "customer_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    phone: Mapped[str] = mapped_column(String(80), default="")
    birth_date: Mapped[str] = mapped_column(String(20), default="")
    emergency_contact: Mapped[str] = mapped_column(String(120), default="")
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    credits: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    user: Mapped[User] = relationship(back_populates="customer_profile")

class CreditAdjustment(Base):
    """Append-only audit records for manual staff credit changes."""
    __tablename__ = "credit_adjustments"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(Integer, index=True)
    actor_id: Mapped[int] = mapped_column(Integer)
    actor_email: Mapped[str] = mapped_column(String(255))
    actor_name: Mapped[str] = mapped_column(String(255))
    balance_before: Mapped[int] = mapped_column(Integer)
    balance_after: Mapped[int] = mapped_column(Integer)
    delta: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class Studio(Base):
    __tablename__ = "studios"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    address: Mapped[str] = mapped_column(String(255), default="")
    capacity: Mapped[int] = mapped_column(Integer, default=10)

class Coach(Base):
    __tablename__ = "coaches"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), unique=True, nullable=True)
    display_name: Mapped[str] = mapped_column(String(160))
    photo_url: Mapped[str] = mapped_column(String(500), default="")
    bio: Mapped[str] = mapped_column(Text, default="")
    languages: Mapped[str] = mapped_column(String(40), default="de")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    user: Mapped[Optional[User]] = relationship(back_populates="coach")

class ClassSession(Base):
    __tablename__ = "classes"
    id: Mapped[int] = mapped_column(primary_key=True)
    studio_id: Mapped[str] = mapped_column(ForeignKey("studios.id"), index=True)
    title: Mapped[str] = mapped_column(String(180))
    description: Mapped[str] = mapped_column(Text, default="")
    class_type: Mapped[str] = mapped_column(String(80), default="Reformer")
    coach_id: Mapped[Optional[int]] = mapped_column(ForeignKey("coaches.id", ondelete="SET NULL"), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    duration: Mapped[int] = mapped_column(Integer, default=50)
    capacity: Mapped[int] = mapped_column(Integer, default=10)
    imported_bookings: Mapped[int] = mapped_column(Integer, default=0)
    source_bookings_total: Mapped[int] = mapped_column(Integer, default=0)
    mindbody_class_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True, unique=True, index=True)
    mindbody_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="active")
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    coach: Mapped[Optional[Coach]] = relationship()
    studio: Mapped[Studio] = relationship()

class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"), index=True)
    customer_name: Mapped[str] = mapped_column(String(180), default="")
    email: Mapped[str] = mapped_column(String(255), index=True)
    phone: Mapped[str] = mapped_column(String(80), default="")
    spot_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="reserved")
    payment_status: Mapped[str] = mapped_column(String(30), default="pending")
    payment_method: Mapped[str] = mapped_column(String(60), default="")
    amount_cents: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(30), default="website", index=True)
    mindbody_visit_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, unique=True, index=True)
    mindbody_client_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    mindbody_sync_status: Mapped[str] = mapped_column(String(30), default="pending", index=True)
    mindbody_sync_error: Mapped[str] = mapped_column(Text, default="")
    mindbody_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    studio_cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    klass: Mapped[ClassSession] = relationship()

class CustomerBookingLink(Base):
    __tablename__ = "customer_booking_links"
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class PublicClassMap(Base):
    __tablename__ = "public_class_map"
    external_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id", ondelete="CASCADE"), unique=True)

class Waitlist(Base):
    __tablename__ = "waitlist"
    id: Mapped[int] = mapped_column(primary_key=True)
    class_id: Mapped[int] = mapped_column(ForeignKey("classes.id"), index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    first_name: Mapped[str] = mapped_column(String(120), default="")
    last_name: Mapped[str] = mapped_column(String(120), default="")
    reference: Mapped[Optional[str]] = mapped_column(String(50), unique=True, index=True, nullable=True)
    mindbody_client_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    mindbody_waitlist_entry_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    mindbody_sync_status: Mapped[str] = mapped_column(String(30), default="local")
    mindbody_sync_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    klass: Mapped[ClassSession] = relationship()

class CustomerWaitlistLink(Base):
    __tablename__ = "customer_waitlist_links"
    waitlist_id: Mapped[int] = mapped_column(ForeignKey("waitlist.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class ScheduleUpload(Base):
    __tablename__ = "schedule_uploads"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    saved_path: Mapped[str] = mapped_column(String(500))
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(60), default="received")
    imported_rows: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class ClassPassSale(Base):
    __tablename__ = "class_pass_sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    mode: Mapped[str] = mapped_column(String(20))
    credits: Mapped[int] = mapped_column(Integer, default=10)
    amount_cents: Mapped[int] = mapped_column(Integer, default=21900)
    payment_method: Mapped[str] = mapped_column(String(30), default="cash")
    code: Mapped[Optional[str]] = mapped_column(String(40), unique=True, index=True, nullable=True)
    customer_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    redeemed_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    redeemed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

class PaymentOrder(Base):
    __tablename__ = "payment_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(String(90), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    first_name: Mapped[str] = mapped_column(String(120), default="")
    last_name: Mapped[str] = mapped_column(String(120), default="")
    amount_cents: Mapped[int] = mapped_column(Integer)
    credits: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(30), default="sumup")
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(120), unique=True, nullable=True, index=True)
    booking_reference: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    credited: Mapped[bool] = mapped_column(Boolean, default=False)
    # External SumUp bookings are mirrored into Mindbody as an "Other" payment
    # only after SumUp confirms PAID. These fields keep that reconciliation
    # idempotent without changing the booking/payment semantics used elsewhere.
    mindbody_sale_status: Mapped[str] = mapped_column(String(30), default="", index=True)
    mindbody_sale_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    mindbody_service_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    mindbody_sale_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))


class FitnessPresale(Base):
    """Paid Fitness entitlement, never spendable as Pilates credit."""
    __tablename__ = "fitness_presales"
    order_id: Mapped[int] = mapped_column(ForeignKey("payment_orders.id", ondelete="RESTRICT"), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(40), nullable=False)
    total_classes: Mapped[int] = mapped_column(Integer, nullable=False)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

# Serialize PostgreSQL metadata creation across the API and deploy-time helper processes.
# Transaction-scoped lock is released automatically on commit or rollback.
with engine.begin() as schema_connection:
    if engine.dialect.name == "postgresql":
        schema_connection.execute(text("SELECT pg_advisory_xact_lock(1948706312)"))
    Base.metadata.create_all(schema_connection)


def migrate_schema():
    """Keep the lightweight deployment schema compatible without a migration service."""
    columns = {column["name"] for column in inspect(engine).get_columns("classes")}
    if "imported_bookings" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE classes ADD COLUMN imported_bookings INTEGER NOT NULL DEFAULT 0"))
    if "source_bookings_total" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE classes ADD COLUMN source_bookings_total INTEGER NOT NULL DEFAULT 0"))
    if "description" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE classes ADD COLUMN description TEXT NOT NULL DEFAULT ''"))
    timestamp_type = "DATETIME" if engine.dialect.name == "sqlite" else "TIMESTAMP WITH TIME ZONE"
    class_additions = {
        "mindbody_class_id": "VARCHAR(80)",
        "mindbody_synced_at": timestamp_type,
    }
    with engine.begin() as connection:
        for name, sql_type in class_additions.items():
            if name not in columns:
                connection.execute(text(f"ALTER TABLE classes ADD COLUMN {name} {sql_type}"))

    inspector = inspect(engine)
    if inspector.has_table("coaches"):
        coach_columns = {column["name"] for column in inspector.get_columns("coaches")}
        if "languages" not in coach_columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE coaches ADD COLUMN languages VARCHAR(40) NOT NULL DEFAULT 'de'"))

    booking_columns = {column["name"] for column in inspect(engine).get_columns("bookings")}
    booking_additions = {
        "source": "VARCHAR(30) NOT NULL DEFAULT 'website'",
        "mindbody_visit_id": "VARCHAR(100)",
        "mindbody_client_id": "VARCHAR(100)",
        "mindbody_sync_status": "VARCHAR(30) NOT NULL DEFAULT 'pending'",
        "mindbody_sync_error": "TEXT NOT NULL DEFAULT ''",
        "mindbody_synced_at": timestamp_type,
        "studio_cancelled_at": timestamp_type,
    }
    with engine.begin() as connection:
        for name, sql_type in booking_additions.items():
            if name not in booking_columns:
                connection.execute(text(f"ALTER TABLE bookings ADD COLUMN {name} {sql_type}"))

        # Enforce booking identity at the database layer, but only after confirming
        # existing production data is clean. If old drift exists, keep production
        # online and let the integrity audit identify it for provider-safe cleanup.
        duplicate_active_booking = connection.execute(text("""
            SELECT 1
            FROM bookings
            WHERE source='website' AND status='reserved'
            GROUP BY class_id, lower(email)
            HAVING count(*) > 1
            LIMIT 1
        """)).first()
        if not duplicate_active_booking:
            connection.execute(text("""
                CREATE UNIQUE INDEX IF NOT EXISTS ux_bookings_active_website_class_email
                ON bookings (class_id, lower(email))
                WHERE source='website' AND status='reserved'
            """))

        duplicate_active_spot = connection.execute(text("""
            SELECT 1
            FROM bookings
            WHERE status='reserved' AND spot_number IS NOT NULL
            GROUP BY class_id, spot_number
            HAVING count(*) > 1
            LIMIT 1
        """)).first()
        if not duplicate_active_spot:
            connection.execute(text("""
                CREATE UNIQUE INDEX IF NOT EXISTS ux_bookings_active_class_spot
                ON bookings (class_id, spot_number)
                WHERE status='reserved' AND spot_number IS NOT NULL
            """))

        duplicate_visit = connection.execute(text("""
            SELECT 1
            FROM bookings
            WHERE mindbody_visit_id IS NOT NULL AND mindbody_visit_id <> ''
            GROUP BY mindbody_visit_id
            HAVING count(*) > 1
            LIMIT 1
        """)).first()
        if not duplicate_visit:
            connection.execute(text("""
                CREATE UNIQUE INDEX IF NOT EXISTS ux_bookings_mindbody_visit_id
                ON bookings (mindbody_visit_id)
                WHERE mindbody_visit_id IS NOT NULL
            """))

    inspector = inspect(engine)
    if inspector.has_table("waitlist"):
        waitlist_columns = {column["name"] for column in inspector.get_columns("waitlist")}
        waitlist_additions = {
            "first_name": "VARCHAR(120) NOT NULL DEFAULT ''",
            "last_name": "VARCHAR(120) NOT NULL DEFAULT ''",
            "reference": "VARCHAR(50)",
            "mindbody_client_id": "VARCHAR(100)",
            "mindbody_waitlist_entry_id": "VARCHAR(100)",
            "mindbody_sync_status": "VARCHAR(30) NOT NULL DEFAULT 'local'",
            "mindbody_sync_error": "TEXT NOT NULL DEFAULT ''",
        }
        with engine.begin() as connection:
            for name, sql_type in waitlist_additions.items():
                if name not in waitlist_columns:
                    connection.execute(text(f"ALTER TABLE waitlist ADD COLUMN {name} {sql_type}"))
            connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_waitlist_reference ON waitlist (reference) WHERE reference IS NOT NULL"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_waitlist_mindbody_entry ON waitlist (mindbody_waitlist_entry_id)"))

            duplicate_waitlist = connection.execute(text("""
                SELECT 1
                FROM waitlist
                GROUP BY class_id, lower(email)
                HAVING count(*) > 1
                LIMIT 1
            """)).first()
            if not duplicate_waitlist:
                connection.execute(text("""
                    CREATE UNIQUE INDEX IF NOT EXISTS ux_waitlist_class_email
                    ON waitlist (class_id, lower(email))
                """))

            duplicate_waitlist_remote = connection.execute(text("""
                SELECT 1
                FROM waitlist
                WHERE mindbody_waitlist_entry_id IS NOT NULL AND mindbody_waitlist_entry_id <> ''
                GROUP BY mindbody_waitlist_entry_id
                HAVING count(*) > 1
                LIMIT 1
            """)).first()
            if not duplicate_waitlist_remote:
                connection.execute(text("""
                    CREATE UNIQUE INDEX IF NOT EXISTS ux_waitlist_mindbody_entry
                    ON waitlist (mindbody_waitlist_entry_id)
                    WHERE mindbody_waitlist_entry_id IS NOT NULL
                """))

    inspector = inspect(engine)
    if inspector.has_table("payment_orders"):
        payment_columns = {column["name"] for column in inspector.get_columns("payment_orders")}
        payment_additions = {
            "booking_reference": "VARCHAR(40)",
            "mindbody_sale_status": "VARCHAR(30) NOT NULL DEFAULT ''",
            "mindbody_sale_id": "VARCHAR(100)",
            "mindbody_service_id": "VARCHAR(100)",
            "mindbody_sale_error": "TEXT NOT NULL DEFAULT ''",
        }
        with engine.begin() as connection:
            for name, sql_type in payment_additions.items():
                if name not in payment_columns:
                    connection.execute(text(f"ALTER TABLE payment_orders ADD COLUMN {name} {sql_type}"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_payment_orders_booking_reference ON payment_orders (booking_reference)"))
            connection.execute(text("CREATE INDEX IF NOT EXISTS ix_payment_orders_mindbody_sale_status ON payment_orders (mindbody_sale_status)"))
        with engine.begin() as connection:
            duplicate_active_order = connection.execute(text("""
                SELECT 1
                FROM payment_orders
                WHERE booking_reference IS NOT NULL AND status IN ('pending','paid')
                GROUP BY booking_reference
                HAVING count(*) > 1
                LIMIT 1
            """)).first()
            if not duplicate_active_order:
                connection.execute(text("""
                    CREATE UNIQUE INDEX IF NOT EXISTS ux_payment_orders_active_booking
                    ON payment_orders (booking_reference)
                    WHERE booking_reference IS NOT NULL AND status IN ('pending','paid')
                """))


migrate_schema()

pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer(auto_error=False)

ALL_PERMISSIONS = [
    "dashboard.view", "finance.view", "bookings.view", "bookings.manage",
    "classes.view", "classes.create", "classes.edit", "classes.delete", "classes.edit_own",
    "coaches.view", "coaches.manage", "roles.manage", "users.manage", "schedules.upload",
    "marketing.view", "customers.view", "customers.manage", "pro.view"
]
DEFAULT_COACH_PERMS = ["dashboard.view", "bookings.view", "classes.view", "classes.create", "classes.edit_own", "schedules.upload"]

STUDIOS = [
    ("bhf1", "Bahnhofsviertel · 1st Floor", "Kaiserstraße 61 · 60329 Frankfurt", 8),
    ("ladies", "Bahnhofsviertel · Ladies · 2nd Floor", "Kaiserstraße 61 · 60329 Frankfurt", 10),
    ("sachsen", "Sachsenhausen", "Zum Gipfelhof 5 · 60594 Frankfurt", 12),
    ("bornheim", "Bornheim", "Wiesenstraße 33 · 60385 Frankfurt", 8),
    ("mid", "Mid", "Große Eschenheimer Straße 45 · 60313 Frankfurt", 10),
    ("oval", "Oval", "Baseler Straße 10 · 60329 Frankfurt", 10),
]

def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def seed():
    with SessionLocal() as db:
        system_roles = (
            ("Administrator", "Full access", ["*"]),
            ("Coach", "Standard access for coaches", DEFAULT_COACH_PERMS),
            ("Customer", "Customer account for bookings and Class Credits", []),
        )
        for name, description, permissions in system_roles:
            role = db.scalar(select(Role).where(Role.name == name))
            if role:
                role.description = description
            else:
                db.add(Role(name=name, description=description, permissions_json=json.dumps(permissions), system=True))
        for sid, name, address, cap in STUDIOS:
            studio = db.get(Studio, sid)
            if studio:
                studio.name = name
                studio.address = address
            else:
                db.add(Studio(id=sid, name=name, address=address, capacity=cap))
        db.commit()
seed()

def user_permissions(user: User):
    perms = set()
    for role in user.roles:
        perms.update(role.permissions)
    return perms

def can(user: User, permission: str):
    perms = user_permissions(user)
    return "*" in perms or permission in perms

def portal_for(user: User):
    perms = user_permissions(user)
    if "*" in perms or any(p in perms for p in ALL_PERMISSIONS):
        if user.coach and "*" not in perms and "roles.manage" not in perms and "users.manage" not in perms:
            return "/coach"
        return "/admin"
    return "/account"

def make_token(user: User):
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": str(user.id), "iat": int(now.timestamp()), "exp": int((now + timedelta(hours=JWT_TTL_HOURS)).timestamp())}, JWT_SECRET, algorithm="HS256")

def current_user(credentials: HTTPAuthorizationCredentials = Depends(security), cp_session: Optional[str] = Cookie(default=None), db: Session = Depends(db_session)):
    token = credentials.credentials if credentials else cp_session
    if not token:
        raise HTTPException(401, "login_required")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        user = db.get(User, int(payload["sub"]))
    except Exception:
        raise HTTPException(401, "invalid_token")
    if not user or not user.is_active:
        raise HTTPException(401, "inactive_user")
    return user

def optional_user(credentials: HTTPAuthorizationCredentials = Depends(security), cp_session: Optional[str] = Cookie(default=None), db: Session = Depends(db_session)):
    token = credentials.credentials if credentials else cp_session
    if not token:
        return None
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        user = db.get(User, int(payload["sub"]))
    except Exception:
        return None
    return user if user and user.is_active else None

def require(permission: str):
    def dep(user: User = Depends(current_user)):
        if not can(user, permission):
            raise HTTPException(403, "permission_denied")
        return user
    return dep

COACH_LANGUAGE_CODES = ("de", "en")

def normalize_coach_languages(values) -> list[str]:
    if values is None:
        values = []
    if isinstance(values, str):
        values = values.split(",")
    normalized = []
    for value in values:
        code = str(value or "").strip().lower()
        if code in COACH_LANGUAGE_CODES and code not in normalized:
            normalized.append(code)
    return normalized or ["de"]

def coach_languages(coach: Coach) -> list[str]:
    return normalize_coach_languages(coach.languages)

def user_dict(user: User):
    return {
        "id": user.id, "email": user.email, "first_name": user.first_name, "last_name": user.last_name,
        "is_active": user.is_active,
        "roles": [{"id": r.id, "name": r.name, "permissions": r.permissions} for r in user.roles],
        "permissions": sorted(user_permissions(user)),
        "coach": None if not user.coach else {
            "id": user.coach.id,
            "display_name": user.coach.display_name,
            "photo_url": user.coach.photo_url,
            "languages": coach_languages(user.coach),
        },
        "portal": portal_for(user)
    }

def coach_dict(coach: Coach):
    return {
        "id": coach.id,
        "display_name": coach.display_name,
        "photo_url": coach.photo_url,
        "bio": coach.bio,
        "languages": coach_languages(coach),
        "active": coach.active,
        "email": coach.user.email if coach.user else "",
    }

def coach_photo_format(content: bytes):
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp", "image/webp"
    raise HTTPException(400, "unsupported_image")

def managed_coach_photo_path(photo_url: str):
    prefix = "/api/media/coach-photos/"
    if not photo_url.startswith(prefix):
        return None
    filename = photo_url.removeprefix(prefix)
    if not re.fullmatch(r"coach-\d+-[a-f0-9]{24}\.(?:jpg|png|webp)", filename):
        return None
    path = (COACH_PHOTO_DIR / filename).resolve()
    return path if path.parent == COACH_PHOTO_DIR.resolve() else None

def remove_managed_coach_photo(photo_url: str):
    path = managed_coach_photo_path(photo_url or "")
    if path:
        path.unlink(missing_ok=True)

async def store_coach_photo(file: UploadFile, coach: Coach, db: Session):
    content = await file.read(MAX_COACH_PHOTO_BYTES + 1)
    if not content:
        raise HTTPException(400, "empty_image")
    if len(content) > MAX_COACH_PHOTO_BYTES:
        raise HTTPException(413, "image_too_large")
    extension, _ = coach_photo_format(content)
    filename = f"coach-{coach.id}-{secrets.token_hex(12)}{extension}"
    path = COACH_PHOTO_DIR / filename
    path.write_bytes(content)
    old_photo = coach.photo_url
    coach.photo_url = f"/api/media/coach-photos/{filename}"
    try:
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        db.rollback()
        raise
    from mindbody_sync import mark_local_change
    mark_local_change("coach", coach.id)
    remove_managed_coach_photo(old_photo)
    return coach_dict(coach)

def class_dict(c: ClassSession, db: Session):
    live_reserved = getattr(c, "_live_reserved", None)
    if live_reserved is None:
        live_reserved = db.scalar(select(func.count(Booking.id)).where(Booking.class_id == c.id, Booking.status == "reserved")) or 0
    imported_reserved = max(0, int(c.imported_bookings or 0))
    provider_reserved_floor = max(0, int(c.source_bookings_total or 0))
    reserved = min(
        c.capacity,
        max(imported_reserved + live_reserved, provider_reserved_floor, live_reserved),
    )
    starts_at = c.starts_at
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=ZoneInfo("Europe/Berlin"))
    return {
        "id": c.id, "studio": c.studio_id, "studio_name": c.studio.name if c.studio else c.studio_id,
        "name": c.title, "description": c.description or "", "type": c.class_type, "coach": c.coach.display_name if c.coach else "Classy Coach",
        "coach_id": c.coach_id, "coach_languages": coach_languages(c.coach) if c.coach else ["de"], "starts_at": starts_at.isoformat(), "duration": c.duration,
        "capacity": c.capacity, "reserved": reserved, "imported_reserved": imported_reserved,
        "source_bookings_total": int(c.source_bookings_total or 0),
        "mindbody_managed": bool(c.mindbody_class_id), "mindbody_class_id": c.mindbody_class_id,
        "live_reserved": live_reserved, "spots": max(0, c.capacity - reserved), "status": c.status
    }

app = FastAPI(title="Classy Pilates Production API", version="1.2")
app.add_middleware(CORSMiddleware, allow_origins=["https://classy.smarbiz.sbs", "http://localhost", "http://127.0.0.1"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/api/media/coach-photos/{filename}")
def coach_photo_media(filename: str):
    if not re.fullmatch(r"coach-\d+-[a-f0-9]{24}\.(?:jpg|png|webp)", filename):
        raise HTTPException(404, "image_not_found")
    path = (COACH_PHOTO_DIR / filename).resolve()
    if path.parent != COACH_PHOTO_DIR.resolve() or not path.is_file():
        raise HTTPException(404, "image_not_found")
    media_type = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}[path.suffix]
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "public, max-age=31536000, immutable"})

class LoginIn(BaseModel):
    email: EmailStr
    password: str

class RegisterIn(BaseModel):
    email: EmailStr
    password: str
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    birth_date: str = ""
    emergency_contact: str = ""
    marketing_opt_in: bool = False

class BootstrapIn(BaseModel):
    email: EmailStr
    password: str
    first_name: str = "Admin"
    last_name: str = ""

class RoleIn(BaseModel):
    name: str
    description: str = ""
    permissions: list[str] = []

class StaffIn(BaseModel):
    email: EmailStr
    password: str
    first_name: str = ""
    last_name: str = ""
    role_ids: list[int] = []
    coach_name: str = ""
    coach_photo: str = ""
    coach_languages: list[str] = ["de"]

class StaffUpdate(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    is_active: Optional[bool] = None
    role_ids: Optional[list[int]] = None

class CoachProfileIn(BaseModel):
    display_name: str
    bio: str = ""
    languages: Optional[list[str]] = None
    active: Optional[bool] = None

class CustomerProfileIn(BaseModel):
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    birth_date: str = ""
    emergency_contact: str = ""
    marketing_opt_in: bool = False

class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str

class CoachAccountIn(BaseModel):
    email: EmailStr
    password: str
    first_name: str = ""
    last_name: str = ""

class PasswordResetIn(BaseModel):
    new_password: str

class CustomerAdminUpdate(BaseModel):
    credits: Optional[int] = None
    expected_credits: Optional[int] = None
    reason: Optional[str] = None
    is_active: Optional[bool] = None

class ClassIn(BaseModel):
    studio_id: str
    title: str
    description: str = ""
    class_type: str = "Reformer"
    coach_id: Optional[int] = None
    starts_at: datetime
    duration: int = 50
    capacity: int = 10
    repeat_weeks: int = 1

class ClassPassSaleIn(BaseModel):
    mode: str
    customer_id: Optional[int] = None
    payment_method: str = "cash"

class VoucherRedeemIn(BaseModel):
    code: str

class BookingUpdate(BaseModel):
    status: Optional[str] = None
    payment_status: Optional[str] = None
    amount_cents: Optional[int] = None

class PublicBookingIn(BaseModel):
    classId: int | str
    email: EmailStr
    firstName: str = ""
    lastName: str = ""
    phone: str = ""
    spot: Optional[int] = None
    paymentMethod: str = ""
    studioId: str = ""
    title: str = ""
    classType: str = ""
    startsAt: Optional[datetime] = None
    duration: int = 50
    capacity: int = 10
    coachName: str = ""

class WaitlistIn(BaseModel):
    classId: int
    email: EmailStr
    firstName: str = ""
    lastName: str = ""
    phone: str = ""

class WaitlistCancelIn(BaseModel):
    reference: str
    email: EmailStr

class BookingClaimIn(BaseModel):
    reference: str

@app.get("/api/health")
def health():
    return {"ok": True, "service": "classy-production"}

@app.get("/api/auth/status")
def auth_status(db: Session = Depends(db_session)):
    return {"configured": (db.scalar(select(func.count(User.id))) or 0) > 0}

@app.post("/api/auth/bootstrap")
def bootstrap(data: BootstrapIn, response: Response, db: Session = Depends(db_session)):
    if (db.scalar(select(func.count(User.id))) or 0) > 0:
        raise HTTPException(409, "already_configured")
    if len(data.password) < 10:
        raise HTTPException(400, "password_too_short")
    role = db.scalar(select(Role).where(Role.name == "Administrator"))
    user = User(email=data.email.lower(), password_hash=pwd.hash(data.password), first_name=data.first_name, last_name=data.last_name, roles=[role])
    db.add(user); db.commit(); db.refresh(user)
    token = make_token(user)
    response.set_cookie("cp_session", token, max_age=JWT_TTL_HOURS * 3600, httponly=True, secure=True, samesite="lax", path="/")
    return {"token": token, "user": user_dict(user)}

@app.post("/api/auth/login")
def login(data: LoginIn, response: Response, db: Session = Depends(db_session)):
    email = data.email.strip().lower()
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    if not user or not pwd.verify(data.password, user.password_hash):
        raise HTTPException(401, "invalid_credentials")
    if not user.is_active:
        raise HTTPException(403, "inactive_user")
    token = make_token(user)
    response.set_cookie("cp_session", token, max_age=JWT_TTL_HOURS * 3600, httponly=True, secure=True, samesite="lax", path="/")
    return {"token": token, "user": user_dict(user)}

@app.post("/api/auth/register")
def register(data: RegisterIn, response: Response, background_tasks: BackgroundTasks, db: Session = Depends(db_session)):
    email = data.email.strip().lower()
    if len(data.password) < 8:
        raise HTTPException(400, "password_too_short")
    if len(data.first_name.strip()) < 2 or len(data.last_name.strip()) < 2:
        raise HTTPException(400, "name_required")
    if db.scalar(select(User).where(func.lower(User.email) == email)):
        raise HTTPException(409, "email_exists")
    role = db.scalar(select(Role).where(Role.name == "Customer"))
    if not role:
        raise HTTPException(503, "customer_role_missing")
    user = User(
        email=email,
        password_hash=pwd.hash(data.password),
        first_name=data.first_name.strip(),
        last_name=data.last_name.strip(),
        roles=[role],
    )
    db.add(user)
    try:
        db.flush()
    except Exception:
        db.rollback()
        raise HTTPException(409, "email_exists")
    profile = CustomerProfile(
        user_id=user.id,
        phone=data.phone.strip(),
        birth_date=data.birth_date.strip(),
        emergency_contact=data.emergency_contact.strip(),
        marketing_opt_in=data.marketing_opt_in,
    )
    db.add(profile)
    paid_orders = db.scalars(select(PaymentOrder).where(
        func.lower(PaymentOrder.email) == email,
        PaymentOrder.status == "paid",
        PaymentOrder.credited.is_(False),
        ~select(FitnessPresale.order_id).where(FitnessPresale.order_id == PaymentOrder.id).exists(),
    ).with_for_update()).all()
    if paid_orders:
        profile.credits += sum(order.credits for order in paid_orders)
        for order in paid_orders:
            order.credited = True
    db.flush()
    # Paid guest bookings cancelled by the studio remain claimable on registration.
    pending_studio_refunds = db.scalars(select(Booking).where(
        func.lower(Booking.email) == email,
        Booking.status == "cancelled",
        Booking.studio_cancelled_at.is_not(None),
        Booking.payment_method == "sumup",
        Booking.payment_status == "paid",
    ).order_by(Booking.id).with_for_update()).all()
    for booking in pending_studio_refunds:
        credit_refund_for_cancelled_booking(booking, db, user.id)
    db.commit(); db.refresh(user)
    token = make_token(user)
    response.set_cookie("cp_session", token, max_age=JWT_TTL_HOURS * 3600, httponly=True, secure=True, samesite="lax", path="/")
    background_tasks.add_task(
        send_transactional_email,
        user.email,
        "Willkommen bei Classy Pilates",
        "Willkommen bei Classy Pilates",
        [f"Hallo {user.first_name},", "dein Kundenkonto wurde erfolgreich erstellt.", "Du kannst jetzt Class Credits kaufen und deine Kurse buchen."],
    )
    return {"token": token, "user": user_dict(user)}

@app.post("/api/auth/logout")
def auth_logout(response: Response):
    response.delete_cookie("cp_session", path="/")
    return {"ok": True}

@app.get("/api/auth/me")
def me(user: User = Depends(current_user)):
    return user_dict(user)

def customer_only(user: User = Depends(current_user)):
    if portal_for(user) != "/account":
        raise HTTPException(403, "customer_access_required")
    return user

def get_customer_profile(user: User, db: Session):
    profile = db.get(CustomerProfile, user.id)
    if not profile:
        profile = CustomerProfile(user_id=user.id)
        db.add(profile); db.commit(); db.refresh(profile)
    return profile

def as_utc(value: datetime):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)

def customer_booking_dict(booking: Booking):
    starts_at = as_utc(booking.klass.starts_at)
    cancellation_deadline = starts_at - timedelta(hours=12)
    return {
        "reference": booking.reference,
        "name": booking.klass.title,
        "type": booking.klass.class_type,
        "studio": booking.klass.studio.name,
        "studio_address": booking.klass.studio.address,
        "coach": booking.klass.coach.display_name if booking.klass.coach else "Classy Coach",
        "starts_at": starts_at.isoformat(),
        "duration": booking.klass.duration,
        "spot_number": booking.spot_number,
        "status": booking.status,
        "payment_status": booking.payment_status,
        "payment_method": booking.payment_method,
        "amount_cents": booking.amount_cents,
        "cancellation_deadline": cancellation_deadline.isoformat(),
        "can_cancel": booking.status == "reserved" and datetime.now(timezone.utc) < cancellation_deadline,
    }

@app.get("/api/customer/dashboard")
def customer_dashboard(user: User = Depends(customer_only), db: Session = Depends(db_session)):
    profile = get_customer_profile(user, db)
    rows = db.scalars(
        select(Booking)
        .join(CustomerBookingLink, CustomerBookingLink.booking_id == Booking.id)
        .join(Booking.klass)
        .where(CustomerBookingLink.user_id == user.id)
        .order_by(ClassSession.starts_at.desc())
    ).all()
    now = datetime.now(timezone.utc)
    booking_rows = [customer_booking_dict(b) for b in rows]
    upcoming = [b for b in booking_rows if as_utc(date_parser.parse(b["starts_at"])) >= now and b["status"] == "reserved"]
    waitlist_count = db.scalar(select(func.count(CustomerWaitlistLink.waitlist_id)).where(CustomerWaitlistLink.user_id == user.id)) or 0
    from feedback_app import active_hour_minutes, active_class_pack_credits
    fitness_courses = db.scalar(select(func.coalesce(func.sum(FitnessPresale.total_classes), 0)).join(PaymentOrder, PaymentOrder.id == FitnessPresale.order_id).where(func.lower(PaymentOrder.email) == user.email.lower(), PaymentOrder.status == "paid", FitnessPresale.paid_at.is_not(None))) or 0
    return {
        "profile": {"first_name": user.first_name, "last_name": user.last_name, "email": user.email},
        "credits": profile.credits,
        "hour_pass_minutes": active_hour_minutes(user.email, db),
        "class_pack_credits": active_class_pack_credits(user.email, db),
        "fitness_presale_courses": int(fitness_courses),
        "upcoming_count": len(upcoming),
        "total_bookings": len(booking_rows),
        "waitlist_count": waitlist_count,
        "next_booking": upcoming[-1] if upcoming else None,
        "recent_bookings": booking_rows[:5],
    }

@app.get("/api/customer/bookings")
def customer_bookings(user: User = Depends(customer_only), db: Session = Depends(db_session)):
    rows = db.scalars(
        select(Booking)
        .join(CustomerBookingLink, CustomerBookingLink.booking_id == Booking.id)
        .where(CustomerBookingLink.user_id == user.id)
        .order_by(Booking.created_at.desc())
    ).all()
    return {"bookings": [customer_booking_dict(b) for b in rows]}

@app.post("/api/customer/bookings/claim")
def customer_claim_booking(data: BookingClaimIn, user: User = Depends(customer_only), db: Session = Depends(db_session)):
    reference = data.reference.strip().upper()
    booking = db.scalar(select(Booking).where(Booking.reference == reference, func.lower(Booking.email) == user.email.lower()))
    if not booking:
        raise HTTPException(404, "booking_not_found")
    link = db.get(CustomerBookingLink, booking.id)
    if link and link.user_id != user.id:
        raise HTTPException(409, "booking_already_linked")
    if not link:
        db.add(CustomerBookingLink(booking_id=booking.id, user_id=user.id)); db.commit()
    return {"ok": True}

def credit_refund_for_cancelled_booking(booking: "Booking", db: Session, user_id: Optional[int] = None) -> int:
    """Convert an eligible cancelled booking payment back into Classy credits once."""
    method = str(booking.payment_method or "").strip().lower()
    if method.endswith("_refunded"):
        return 0
    if method == "hour_pass":
        from feedback_app import refund_hour_minutes
        refund_hour_minutes(booking, db)
        return 0
    if method == "class_pack50":
        from feedback_app import refund_class_pack_credit
        refund_class_pack_credit(booking, db)
        return 1

    credits = 0
    refunded_method = method
    if method == "class_credit":
        credits = 1
        refunded_method = "class_credit_refunded"
    elif method == "sumup" and booking.payment_status == "paid":
        credits = (1 if int(booking.amount_cents or 0) > 0 else 0) if booking.studio_cancelled_at else int(CREDIT_VALUE_BY_PRICE.get(int(booking.amount_cents or 0), 0))
        if credits:
            refunded_method = "sumup_credit_refunded"

    if credits <= 0:
        return 0

    target_user_id = user_id
    if not target_user_id:
        link = db.get(CustomerBookingLink, booking.id)
        if link:
            target_user_id = link.user_id
    if not target_user_id:
        customer = db.scalar(
            select(User)
            .where(func.lower(User.email) == str(booking.email or "").strip().lower())
            .limit(1)
        )
        if customer and portal_for(customer) == "/account":
            target_user_id = customer.id
    if not target_user_id:
        return 0

    profile = db.scalar(
        select(CustomerProfile)
        .where(CustomerProfile.user_id == target_user_id)
        .with_for_update()
    )
    if not profile:
        profile = CustomerProfile(user_id=target_user_id)
        db.add(profile)
        db.flush()
    profile.credits += credits
    booking.payment_method = refunded_method
    return credits


def cancel_booking_for_studio(booking: "Booking", db: Session, now: Optional[datetime] = None) -> bool:
    """Cancel an active reservation and restore its entitlement, without the customer cutoff.

    Callers must lock the booking row. The persisted marker distinguishes a studio
    cancellation from a customer cancellation and allows delayed paid guest claims.
    Mindbody-only entitlements remain owned by Mindbody; never mint local credits for them.
    """
    if booking.status != "reserved":
        return False
    booking.status = "cancelled"
    booking.studio_cancelled_at = now or datetime.now(timezone.utc)
    before = booking.payment_method
    credit_refund_for_cancelled_booking(booking, db)
    return booking.payment_method != before and booking.payment_method.endswith("_refunded")


@app.delete("/api/customer/bookings/{reference}")
def customer_cancel_booking(reference: str, background_tasks: BackgroundTasks, user: User = Depends(customer_only), db: Session = Depends(db_session)):
    booking = db.scalar(
        select(Booking)
        .join(CustomerBookingLink, CustomerBookingLink.booking_id == Booking.id)
        .where(Booking.reference == reference.strip().upper(), CustomerBookingLink.user_id == user.id)
    )
    if not booking:
        raise HTTPException(404, "booking_not_found")
    if booking.status != "reserved":
        raise HTTPException(409, "booking_not_active")
    if datetime.now(timezone.utc) >= as_utc(booking.klass.starts_at) - timedelta(hours=12):
        raise HTTPException(409, "cancellation_window_closed")
    from mindbody_sync import cancel_local_booking_strict
    try:
        cancel_local_booking_strict(booking.id)
    except Exception as exc:
        raise HTTPException(503, "mindbody_cancellation_unavailable") from exc
    booking.status = "cancelled"
    refunded_credits = credit_refund_for_cancelled_booking(booking, db, user.id)
    db.commit()
    background_tasks.add_task(send_transactional_email, *cancellation_email_data(booking))
    return {"ok": True, "credits_refunded": refunded_credits}

@app.get("/api/customer/waitlist")
def customer_waitlist(user: User = Depends(customer_only), db: Session = Depends(db_session)):
    rows = db.scalars(
        select(Waitlist)
        .join(CustomerWaitlistLink, CustomerWaitlistLink.waitlist_id == Waitlist.id)
        .where(CustomerWaitlistLink.user_id == user.id)
        .order_by(Waitlist.created_at.desc())
    ).all()
    return {"waitlist": [{
        "id": row.id,
        "name": row.klass.title,
        "studio": row.klass.studio.name,
        "starts_at": as_utc(row.klass.starts_at).isoformat(),
        "coach": row.klass.coach.display_name if row.klass.coach else "Classy Coach",
        "created_at": row.created_at.isoformat(),
    } for row in rows]}

@app.delete("/api/customer/waitlist/{waitlist_id}")
def customer_leave_waitlist(waitlist_id: int, user: User = Depends(customer_only), db: Session = Depends(db_session)):
    row = db.scalar(
        select(Waitlist)
        .join(CustomerWaitlistLink, CustomerWaitlistLink.waitlist_id == Waitlist.id)
        .where(Waitlist.id == waitlist_id, CustomerWaitlistLink.user_id == user.id)
    )
    if not row:
        raise HTTPException(404, "waitlist_not_found")
    if row.mindbody_waitlist_entry_id:
        from mindbody_sync import remove_remote_waitlist
        try:
            remove_remote_waitlist(row.mindbody_waitlist_entry_id)
        except Exception as exc:
            row.mindbody_sync_status = "remove_failed"
            row.mindbody_sync_error = str(exc)[:1500]
            db.commit()
            raise HTTPException(503, "mindbody_waitlist_unavailable") from exc
    db.delete(row)
    db.commit()
    return {"ok": True}

@app.get("/api/customer/profile")
def customer_profile(user: User = Depends(customer_only), db: Session = Depends(db_session)):
    profile = get_customer_profile(user, db)
    from feedback_app import active_hour_minutes, active_class_pack_credits
    fitness_courses = db.scalar(select(func.coalesce(func.sum(FitnessPresale.total_classes), 0)).join(PaymentOrder, PaymentOrder.id == FitnessPresale.order_id).where(func.lower(PaymentOrder.email) == user.email.lower(), PaymentOrder.status == "paid", FitnessPresale.paid_at.is_not(None))) or 0
    return {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "hour_pass_minutes": active_hour_minutes(user.email, db),
        "class_pack_credits": active_class_pack_credits(user.email, db),
        "fitness_presale_courses": int(fitness_courses),
        "phone": profile.phone,
        "birth_date": profile.birth_date,
        "emergency_contact": profile.emergency_contact,
        "marketing_opt_in": profile.marketing_opt_in,
        "credits": profile.credits,
    }

@app.patch("/api/customer/profile")
def customer_profile_update(data: CustomerProfileIn, user: User = Depends(customer_only), db: Session = Depends(db_session)):
    if len(data.first_name.strip()) < 2 or len(data.last_name.strip()) < 2:
        raise HTTPException(400, "name_required")
    profile = get_customer_profile(user, db)
    user.first_name = data.first_name.strip(); user.last_name = data.last_name.strip()
    profile.phone = data.phone.strip(); profile.birth_date = data.birth_date.strip()
    profile.emergency_contact = data.emergency_contact.strip(); profile.marketing_opt_in = data.marketing_opt_in
    db.commit()
    return {"ok": True}

@app.post("/api/customer/change-password")
def customer_change_password(data: PasswordChangeIn, user: User = Depends(customer_only), db: Session = Depends(db_session)):
    if not pwd.verify(data.current_password, user.password_hash):
        raise HTTPException(400, "current_password_invalid")
    if len(data.new_password) < 8:
        raise HTTPException(400, "password_too_short")
    user.password_hash = pwd.hash(data.new_password); db.commit()
    return {"ok": True}

@app.post("/api/customer/vouchers/redeem")
def redeem_class_pass(data: VoucherRedeemIn, user: User = Depends(customer_only), db: Session = Depends(db_session)):
    code = data.code.strip().upper().replace(" ", "")
    sale = db.scalar(select(ClassPassSale).where(ClassPassSale.code == code).with_for_update())
    if not sale:
        raise HTTPException(404, "voucher_not_found")
    if sale.status != "active" or sale.redeemed_by_user_id:
        raise HTTPException(409, "voucher_already_redeemed")
    profile = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == user.id).with_for_update())
    if not profile:
        profile = CustomerProfile(user_id=user.id)
        db.add(profile); db.flush()
    profile.credits += sale.credits
    sale.status = "redeemed"
    sale.redeemed_by_user_id = user.id
    sale.redeemed_at = datetime.now(timezone.utc)
    db.commit()
    return {"ok": True, "credits_added": sale.credits, "credits": profile.credits}

@app.get("/api/staff/dashboard")
def dashboard(user: User = Depends(require("dashboard.view")), db: Session = Depends(db_session)):
    now = datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    coach_scope = bool(user.coach and not can(user, "bookings.manage") and not can(user, "classes.edit"))

    class_filters = [ClassSession.starts_at >= now, ClassSession.status == "active"]
    booking_filters = [Booking.status == "reserved"]
    today_filters = [Booking.created_at >= day_start]
    if coach_scope:
        class_filters.append(ClassSession.coach_id == user.coach.id)
        booking_filters.append(Booking.class_id.in_(select(ClassSession.id).where(ClassSession.coach_id == user.coach.id)))
        today_filters.append(Booking.class_id.in_(select(ClassSession.id).where(ClassSession.coach_id == user.coach.id)))

    class_count = db.scalar(select(func.count(ClassSession.id)).where(*class_filters)) or 0
    live_booking_count = db.scalar(select(func.count(Booking.id)).where(*booking_filters)) or 0

    imported_filters = [ClassSession.starts_at >= now, ClassSession.status == "active"]
    if coach_scope:
        imported_filters.append(ClassSession.coach_id == user.coach.id)
    imported_booking_count = db.scalar(
        select(func.coalesce(func.sum(ClassSession.imported_bookings), 0)).where(*imported_filters)
    ) or 0

    booking_count = int(live_booking_count) + int(imported_booking_count)
    coach_count = 1 if coach_scope else (db.scalar(select(func.count(Coach.id)).where(Coach.active == True)) or 0)
    paid_cents = 0 if coach_scope else (db.scalar(select(func.coalesce(func.sum(Booking.amount_cents), 0)).where(Booking.payment_status == "paid")) or 0)
    pass_cents = 0 if coach_scope else (db.scalar(select(func.coalesce(func.sum(ClassPassSale.amount_cents), 0))) or 0)
    today_bookings = db.scalar(select(func.count(Booking.id)).where(*today_filters)) or 0
    # Expose only confirmed paid SumUp reservations that Mindbody has not yet
    # reconciled, and only to authorized finance staff. Never mark them paid
    # on the provider by changing a local flag.
    mindbody_payment_attention = []
    if not coach_scope and can(user, "finance.view"):
        unresolved = db.execute(
            select(PaymentOrder, Booking, ClassSession)
            .join(Booking, Booking.reference == PaymentOrder.booking_reference)
            .join(ClassSession, ClassSession.id == Booking.class_id)
            .where(
                PaymentOrder.status == "paid",
                PaymentOrder.provider == "sumup",
                PaymentOrder.provider_payment_id.is_not(None),
                PaymentOrder.mindbody_sale_status.in_(
                    ["failed", "pending", "syncing", "manual_review"]
                ),
                Booking.payment_status == "paid",
                Booking.payment_method == "sumup",
                Booking.status == "reserved",
            )
            # Financial exceptions must remain visible after the class date.
            .order_by(PaymentOrder.id.desc())
            .limit(40)
        ).all()
        for order, booking, klass in unresolved:
            error = str(order.mindbody_sale_error or "")
            needs_pricing = (
                "mindbody_single_class_service_ambiguous:0" in error
                or "pricing_option_not_enabled_for_class" in error
                or "No provided services can pay for the given visits" in error
            )
            mindbody_payment_attention.append({
                "order_id": order.id,
                "customer_name": booking.customer_name,
                "starts_at": klass.starts_at.isoformat(),
                "status": "pricing_setup" if needs_pricing else "reconciliation_pending",
                "sumup_paid": True,
            })
    return {
        "mindbody_payment_attention": mindbody_payment_attention,
        "upcoming_classes": class_count, "active_bookings": booking_count,
        "imported_bookings": int(imported_booking_count), "live_bookings": int(live_booking_count),
        "coaches": int(coach_count), "revenue_cents": int(paid_cents) + int(pass_cents), "today_bookings": today_bookings,
        "scope": "coach" if coach_scope else "admin",
    }

@app.get("/api/staff/mindbody/prepaid-audit")
def prepaid_booking_audit(
    limit: int = Query(30, ge=1, le=50),
    user: User = Depends(require("finance.view")),
    db: Session = Depends(db_session),
):
    """Local-only financial exposure for website bookings settled with Classy credits.

    A locally 'synced' visit means the seat exists in Mindbody; it does not
    confirm that Mindbody has charged a client service. This endpoint makes
    that distinction explicit and deliberately does not call the provider.
    """
    methods = ("class_credit", "hour_pass", "class_pack50")
    base = (
        Booking.source == "website",
        Booking.payment_status == "paid",
        Booking.payment_method.in_(methods),
        Booking.status == "reserved",
    )
    totals = dict(db.execute(
        select(Booking.payment_method, func.count(Booking.id))
        .where(*base)
        .group_by(Booking.payment_method)
    ).all())
    unlinked = int(db.scalar(
        select(func.count(Booking.id))
        .join(ClassSession, ClassSession.id == Booking.class_id)
        .where(*base,
               ((Booking.mindbody_visit_id.is_(None)) |
                (Booking.mindbody_client_id.is_(None)) |
                (ClassSession.mindbody_class_id.is_(None))))
    ) or 0)
    candidates = db.execute(
        select(Booking, ClassSession)
        .join(ClassSession, ClassSession.id == Booking.class_id)
        .where(*base, ClassSession.mindbody_class_id.is_not(None))
        .order_by(ClassSession.starts_at.desc(), Booking.id.desc())
        .limit(limit)
    ).all()
    return {
        "provider_payment_verified": False,
        "explanation": "local_paid_is_not_mindbody_service_settled",
        "total": sum(int(v) for v in totals.values()),
        "counts": {method: int(totals.get(method, 0)) for method in methods},
        "missing_provider_link": unlinked,
        "rows": [
            {
                "booking_id": b.id,
                "customer_name": b.customer_name,
                "class_name": c.title,
                "starts_at": c.starts_at.isoformat(),
                "payment_method": b.payment_method,
                "local_payment_status": b.payment_status,
                "seat_sync_status": b.mindbody_sync_status,
                "provider_payment_status": "not_verified",
                "can_verify_provider": bool(
                    b.mindbody_client_id and b.mindbody_visit_id and c.mindbody_class_id
                ),
            }
            for b, c in candidates
        ],
    }


@app.get("/api/staff/finance")
def finance(user: User = Depends(require("finance.view")), db: Session = Depends(db_session)):
    booking_total = int(db.scalar(select(func.coalesce(func.sum(Booking.amount_cents), 0)).where(Booking.payment_status == "paid")) or 0)
    pass_total = int(db.scalar(select(func.coalesce(func.sum(ClassPassSale.amount_cents), 0))) or 0)
    total = booking_total + pass_total
    pending = int(db.scalar(select(func.coalesce(func.sum(Booking.amount_cents), 0)).where(Booking.payment_status == "pending")) or 0)
    paid_bookings = db.scalar(select(func.count(Booking.id)).where(Booking.payment_status == "paid")) or 0
    paid_passes = db.scalar(select(func.count(ClassPassSale.id))) or 0
    recent_bookings = db.scalars(select(Booking).order_by(Booking.created_at.desc()).limit(30)).all()
    recent_passes = db.scalars(select(ClassPassSale).order_by(ClassPassSale.created_at.desc()).limit(30)).all()
    rows = [{"reference": b.reference, "email": b.email, "amount_cents": b.amount_cents, "payment_status": b.payment_status, "payment_method": b.payment_method, "created_at": b.created_at.isoformat()} for b in recent_bookings]
    for sale in recent_passes:
        customer = db.get(User, sale.customer_user_id) if sale.customer_user_id else None
        rows.append({"reference": sale.code or f"PASS-{sale.id:06d}", "email": customer.email if customer else "Gift sale", "amount_cents": sale.amount_cents, "payment_status": "paid", "payment_method": f"on-site {sale.payment_method}", "created_at": sale.created_at.isoformat()})
    rows.sort(key=lambda row: row["created_at"], reverse=True)
    return {"revenue_cents": total, "pending_cents": pending, "paid_bookings": int(paid_bookings) + int(paid_passes), "rows": rows[:30]}


def _staff_shop_orders(db: Session, q: str = "", email: str = "",
                       status: str = "", limit: int = 50, offset: int = 0):
    """Read-only view of online shop purchases; exclude direct booking payments."""
    from feedback_app import ClassPack, HourPass

    account_exists = select(User.id).where(
        func.lower(User.email) == func.lower(PaymentOrder.email)
    ).correlate(PaymentOrder).exists()
    base = [PaymentOrder.booking_reference.is_(None)]
    if email:
        base.append(func.lower(PaymentOrder.email) == email.strip().lower())
    if q.strip():
        # Escape SQL wildcards: search for literal customer text.
        pattern = "%" + q.strip().lower().replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        full_name = PaymentOrder.first_name + " " + PaymentOrder.last_name
        base.append(func.lower(full_name).like(pattern, escape="!") |
                    func.lower(PaymentOrder.email).like(pattern, escape="!") |
                    func.lower(PaymentOrder.reference).like(pattern, escape="!"))
    paid = PaymentOrder.status == "paid"
    uncredited = PaymentOrder.credited.is_(False)
    missing = paid & uncredited & account_exists
    awaiting = paid & uncredited & ~account_exists
    def count(*extra):
        return int(db.scalar(select(func.count(PaymentOrder.id)).where(*base, *extra)) or 0)
    summary = {
        "total": count(),
        "paid": count(paid),
        "paid_uncredited": count(paid, uncredited),
        "missing_credit": count(missing),
        "awaiting_account": count(awaiting),
    }
    filters = list(base)
    if status == "missing_credit":
        filters.append(missing)
    elif status == "awaiting_account":
        filters.append(awaiting)
    elif status == "paid_uncredited":
        filters.extend([paid, uncredited])
    elif status:
        if status not in {"paid", "pending", "failed", "cancelled", "paid_cancelled"}:
            raise HTTPException(400, "invalid_order_status")
        filters.append(PaymentOrder.status == status)
    total = int(db.scalar(select(func.count(PaymentOrder.id)).where(*filters)) or 0)
    records = db.execute(
        select(PaymentOrder, account_exists.label("has_account"), ClassPack, HourPass, FitnessPresale)
        .outerjoin(ClassPack, ClassPack.order_id == PaymentOrder.id)
        .outerjoin(HourPass, HourPass.order_id == PaymentOrder.id)
        .outerjoin(FitnessPresale, FitnessPresale.order_id == PaymentOrder.id)
        .where(*filters)
        .order_by(PaymentOrder.created_at.desc(), PaymentOrder.id.desc())
        .offset(offset).limit(limit)
    ).all()
    rows = []
    for order, has_account, pack, hours, fitness in records:
        quantity, unit = (fitness.total_classes, "Fitness courses") if fitness else ((pack.total_classes, "classes") if pack else (
            (hours.total_minutes, "minutes") if hours else (order.credits, "credits")))
        allocation = (
            ("fitness_reserved" if fitness else "credited") if order.credited else
            "not_paid" if order.status != "paid" else
            "missing_credit" if has_account else "awaiting_account"
        )
        rows.append({
            "reference": order.reference,
            "customer_name": " ".join(filter(None, [order.first_name, order.last_name])),
            "email": order.email,
            "amount_cents": order.amount_cents,
            "quantity": int(quantity or 0),
            "unit": unit,
            "product": fitness.product_id if fitness else None,
            "provider": order.provider,
            "status": order.status,
            "credited": bool(order.credited),
            "allocation": allocation,
            "has_account": bool(has_account),
            "created_at": order.created_at.isoformat(),
            "updated_at": order.updated_at.isoformat(),
        })
    return {"orders": rows, "total": total, "summary": summary, "limit": limit, "offset": offset}


@app.get("/api/staff/shop-orders")
def staff_shop_orders(
    q: str = Query("", max_length=255),
    email: str = Query("", max_length=255),
    status: str = Query("", max_length=32),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: User = Depends(require("finance.view")),
    db: Session = Depends(db_session),
):
    return _staff_shop_orders(db, q=q, email=email, status=status, limit=limit, offset=offset)


@app.get("/api/staff/roles")
def list_roles(user: User = Depends(current_user), db: Session = Depends(db_session)):
    if not (can(user, "roles.manage") or can(user, "users.manage")):
        raise HTTPException(403, "permission_denied")
    roles = db.scalars(select(Role).order_by(Role.name)).all()
    return {"permissions": ALL_PERMISSIONS, "roles": [{"id": r.id, "name": r.name, "description": r.description, "permissions": r.permissions, "system": r.system} for r in roles]}

@app.post("/api/staff/roles")
def create_role(data: RoleIn, user: User = Depends(require("roles.manage")), db: Session = Depends(db_session)):
    perms = [p for p in data.permissions if p in ALL_PERMISSIONS]
    role = Role(name=data.name.strip(), description=data.description, permissions_json=json.dumps(perms), system=False)
    db.add(role)
    try: db.commit()
    except Exception: db.rollback(); raise HTTPException(409, "role_exists")
    db.refresh(role)
    return {"id": role.id}

@app.patch("/api/staff/roles/{role_id}")
def update_role(role_id: int, data: RoleIn, user: User = Depends(require("roles.manage")), db: Session = Depends(db_session)):
    role = db.get(Role, role_id)
    if not role: raise HTTPException(404, "not_found")
    requested_name = data.name.strip()
    if role.system and requested_name != role.name:
        raise HTTPException(400, "system_role_name_locked")
    role.name = requested_name; role.description = data.description
    if not role.system or role.name == "Coach":
        role.permissions_json = json.dumps([p for p in data.permissions if p in ALL_PERMISSIONS])
    elif role.name == "Administrator":
        role.permissions_json = json.dumps(["*"])
    elif role.name == "Customer":
        role.permissions_json = "[]"
    db.commit(); return {"ok": True}

@app.delete("/api/staff/roles/{role_id}")
def delete_role(role_id: int, user: User = Depends(require("roles.manage")), db: Session = Depends(db_session)):
    role = db.get(Role, role_id)
    if not role: raise HTTPException(404, "not_found")
    if role.system: raise HTTPException(400, "system_role")
    db.delete(role); db.commit(); return {"ok": True}

@app.get("/api/staff/users")
def list_users(user: User = Depends(require("users.manage")), db: Session = Depends(db_session)):
    users = db.scalars(select(User).order_by(User.created_at.desc())).all()
    return {"users": [user_dict(u) for u in users if not any(role.name == "Customer" for role in u.roles)]}


def _staff_remote_customer_row(remote: dict[str, Any]) -> dict[str, Any]:
    remote_id = str(remote.get("remote_id") or "")
    return {
        "id": f"mb:{remote_id}",
        "local_id": None,
        "mindbody_client_id": remote_id,
        "first_name": str(remote.get("first_name") or ""),
        "last_name": str(remote.get("last_name") or ""),
        "email": str(remote.get("email") or "").strip().lower(),
        "phone": str(remote.get("phone") or ""),
        "birth_date": str(remote.get("birth_date") or ""),
        "gender": str(remote.get("gender") or ""),
        "client_type": str(remote.get("client_type") or ""),
        "home_location": str(remote.get("home_location") or ""),
        "account_balance": str(remote.get("account_balance") or ""),
        "photo_url": str(remote.get("photo_url") or ""),
        "credits": 0,
        "booking_count": 0,
        "active_bookings": 0,
        "is_active": bool(remote.get("active", True)),
        "provider_active": bool(remote.get("active", True)),
        "provider_status": str(remote.get("status") or ""),
        "source": "Mindbody",
        "created_at": str(remote.get("synced_at") or ""),
        "synced_at": str(remote.get("synced_at") or ""),
        "has_login": False,
    }


def _staff_local_customer_row(
    customer: User,
    profile: Optional[CustomerProfile],
    remote: Optional[dict[str, Any]],
) -> dict[str, Any]:
    remote = remote or {}
    remote_id = str(remote.get("remote_id") or "")
    return {
        "id": customer.id,
        "local_id": customer.id,
        "mindbody_client_id": remote_id,
        "first_name": customer.first_name or str(remote.get("first_name") or ""),
        "last_name": customer.last_name or str(remote.get("last_name") or ""),
        "email": customer.email,
        "phone": (profile.phone if profile else "") or str(remote.get("phone") or ""),
        "birth_date": (profile.birth_date if profile else "") or str(remote.get("birth_date") or ""),
        "gender": str(remote.get("gender") or ""),
        "client_type": str(remote.get("client_type") or ""),
        "home_location": str(remote.get("home_location") or ""),
        "account_balance": str(remote.get("account_balance") or ""),
        "photo_url": str(remote.get("photo_url") or ""),
        "credits": int(profile.credits if profile else 0),
        "booking_count": 0,
        "active_bookings": 0,
        "is_active": bool(customer.is_active),
        "provider_active": bool(remote.get("active", customer.is_active)),
        "provider_status": str(remote.get("status") or ""),
        "source": "Classy + Mindbody" if remote_id else "Classy",
        "created_at": customer.created_at.isoformat(),
        "synced_at": str(remote.get("synced_at") or ""),
        "has_login": True,
    }


def _staff_customer_matches(row: dict[str, Any], q: str, status: str, source: str = "") -> bool:
    if source and row.get("source") != source:
        return False
    if status:
        active = bool(row.get("provider_active")) if row.get("source") == "Mindbody" else bool(row.get("is_active"))
        if (status == "active") != active:
            return False
    if not q:
        return True
    haystack = " ".join(str(row.get(key) or "") for key in (
        "first_name", "last_name", "email", "phone", "mindbody_client_id", "client_type", "home_location",
    )).casefold()
    return q in haystack


def _staff_attach_booking_counts(rows: list[dict[str, Any]], db: Session) -> None:
    if not rows:
        return
    emails = sorted({str(row.get("email") or "").strip().casefold() for row in rows if str(row.get("email") or "").strip()})
    remote_ids = sorted({str(row.get("mindbody_client_id") or "").strip() for row in rows if str(row.get("mindbody_client_id") or "").strip()})
    condition = None
    if emails:
        condition = func.lower(Booking.email).in_(emails)
    if remote_ids:
        remote_condition = Booking.mindbody_client_id.in_(remote_ids)
        condition = remote_condition if condition is None else (condition | remote_condition)
    if condition is None:
        return
    booking_rows = db.execute(select(Booking.email, Booking.mindbody_client_id, Booking.status).where(condition)).all()
    by_email: dict[str, dict[str, int]] = {}
    by_remote: dict[str, dict[str, int]] = {}
    for email, remote_id, booking_status in booking_rows:
        email_key = str(email or "").strip().casefold()
        if email_key:
            counter = by_email.setdefault(email_key, {"total": 0, "active": 0})
            counter["total"] += 1
            counter["active"] += int(booking_status == "reserved")
        remote_key = str(remote_id or "").strip()
        if remote_key:
            counter = by_remote.setdefault(remote_key, {"total": 0, "active": 0})
            counter["total"] += 1
            counter["active"] += int(booking_status == "reserved")
    for row in rows:
        email_key = str(row.get("email") or "").strip().casefold()
        remote_key = str(row.get("mindbody_client_id") or "").strip()
        counts = by_remote.get(remote_key) if row.get("local_id") is None and remote_key in by_remote else by_email.get(email_key)
        counts = counts or {"total": 0, "active": 0}
        row["booking_count"] = int(counts["total"])
        row["active_bookings"] = int(counts["active"])


@app.get("/api/staff/customers")
def list_customers(
    q: str = Query("", max_length=160),
    source: str = Query("", max_length=40),
    status: str = Query("", max_length=20),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    include_accounts: bool = Query(False),
    user: User = Depends(require("customers.view")),
    db: Session = Depends(db_session),
):
    """Fast server-side unified customer directory with search, filters and pagination."""
    from mindbody_sync import cached_mindbody_customers_for_emails, cached_mindbody_customers_page

    source = source if source in {"", "Classy", "Mindbody", "Classy + Mindbody"} else ""
    status = status if status in {"", "active", "inactive"} else ""
    q = " ".join((q or "").strip().split()).casefold()
    active_filter = True if status == "active" else False if status == "inactive" else None

    local_customers = db.scalars(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.name == "Customer")
        .order_by(func.lower(User.last_name), func.lower(User.first_name), func.lower(User.email))
    ).all()
    local_ids = [customer.id for customer in local_customers]
    profiles = {
        profile.user_id: profile
        for profile in (db.scalars(select(CustomerProfile).where(CustomerProfile.user_id.in_(local_ids))).all() if local_ids else [])
    }
    local_emails = {customer.email.strip().casefold() for customer in local_customers if customer.email.strip()}
    matched_remote_all = cached_mindbody_customers_for_emails(local_emails)
    remote_by_email: dict[str, dict[str, Any]] = {}
    for remote in matched_remote_all:
        key = str(remote.get("email") or "").strip().casefold()
        if key and key not in remote_by_email:
            remote_by_email[key] = remote

    local_rows = [
        _staff_local_customer_row(customer, profiles.get(customer.id), remote_by_email.get(customer.email.strip().casefold()))
        for customer in local_customers
    ]
    local_filtered = [row for row in local_rows if _staff_customer_matches(row, q, status, source)]

    def remote_cache_matches(remote: dict[str, Any]) -> bool:
        row = _staff_remote_customer_row(remote)
        return _staff_customer_matches(row, q, status, "Mindbody")

    matched_remote_filtered_count = sum(1 for remote in matched_remote_all if remote_cache_matches(remote))
    remote_all = cached_mindbody_customers_page(query="", active=None, limit=1, offset=0)
    remote_total_all = int(remote_all.get("total") or 0)

    remote_filtered_total = 0
    remote_rows: list[dict[str, Any]] = []
    if source not in {"Classy", "Classy + Mindbody"}:
        fetch_limit = min(25000, offset + limit + len(local_customers) + matched_remote_filtered_count + 25)
        remote_page = cached_mindbody_customers_page(
            query=q,
            active=active_filter,
            limit=max(limit, fetch_limit),
            offset=0,
        )
        remote_filtered_total = int(remote_page.get("total") or 0)
        for remote in remote_page.get("customers") or []:
            email_key = str(remote.get("email") or "").strip().casefold()
            if email_key and email_key in local_emails:
                continue
            remote_rows.append(_staff_remote_customer_row(remote))
    elif source == "Classy":
        remote_filtered_total = 0
    elif source == "Classy + Mindbody":
        remote_filtered_total = 0

    if source == "Classy":
        filtered_total = len(local_filtered)
        combined = local_filtered
    elif source == "Classy + Mindbody":
        filtered_total = len(local_filtered)
        combined = local_filtered
    elif source == "Mindbody":
        filtered_total = max(0, remote_filtered_total - matched_remote_filtered_count)
        combined = remote_rows
    else:
        remote_page_for_count = cached_mindbody_customers_page(query=q, active=active_filter, limit=1, offset=0)
        remote_filtered_total = int(remote_page_for_count.get("total") or 0)
        filtered_total = len(local_filtered) + max(0, remote_filtered_total - matched_remote_filtered_count)
        if not remote_rows:
            fetch_limit = min(25000, offset + limit + len(local_customers) + matched_remote_filtered_count + 25)
            remote_page = cached_mindbody_customers_page(query=q, active=active_filter, limit=max(limit, fetch_limit), offset=0)
            for remote in remote_page.get("customers") or []:
                email_key = str(remote.get("email") or "").strip().casefold()
                if email_key and email_key in local_emails:
                    continue
                remote_rows.append(_staff_remote_customer_row(remote))
        combined = local_filtered + remote_rows

    combined.sort(key=lambda row: (
        str(row.get("last_name") or "").casefold(),
        str(row.get("first_name") or "").casefold(),
        str(row.get("email") or "").casefold(),
        str(row.get("mindbody_client_id") or ""),
    ))
    rows = combined[offset:offset + limit]
    _staff_attach_booking_counts(rows, db)

    matched_remote_rows_count = len(matched_remote_all)
    both_local_count = sum(1 for row in local_rows if row["source"] == "Classy + Mindbody")
    counts = {
        "total": len(local_rows) + max(0, remote_total_all - matched_remote_rows_count),
        "classy": len(local_rows) - both_local_count,
        "mindbody": max(0, remote_total_all - matched_remote_rows_count),
        "both": both_local_count,
        "classy_logins": len(local_rows),
        "bookings": int(db.scalar(select(func.count(Booking.id))) or 0),
    }

    local_accounts = []
    if include_accounts:
        local_accounts = [{
            "id": customer.id,
            "first_name": customer.first_name,
            "last_name": customer.last_name,
            "email": customer.email,
        } for customer in local_customers]

    return {
        "customers": rows,
        "counts": counts,
        "filtered_total": int(filtered_total),
        "limit": limit,
        "offset": offset,
        "local_accounts": local_accounts,
    }


@app.get("/api/staff/customer-profile")
def staff_customer_profile(
    email: str = Query("", max_length=255),
    mindbody_client_id: str = Query("", max_length=120),
    local_id: Optional[int] = Query(None, ge=1),
    user: User = Depends(require("customers.view")),
    db: Session = Depends(db_session),
):
    """Return one unified cached profile plus recent booking history."""
    from mindbody_sync import cached_mindbody_customers_for_emails, cached_mindbody_customers_page

    email = (email or "").strip().lower()
    mindbody_client_id = (mindbody_client_id or "").strip()
    if not email and not mindbody_client_id and local_id is None:
        raise HTTPException(400, "customer_identifier_required")

    customer = db.get(User, local_id) if local_id else None
    if customer is None and email:
        customer = db.scalar(select(User).where(func.lower(User.email) == email))
        if customer and not any(role.name == "Customer" for role in customer.roles):
            customer = None

    remote: Optional[dict[str, Any]] = None
    if mindbody_client_id:
        candidates = cached_mindbody_customers_page(query=mindbody_client_id, limit=25, offset=0).get("customers") or []
        remote = next((row for row in candidates if str(row.get("remote_id") or "") == mindbody_client_id), None)
    if remote is None and email:
        matches = cached_mindbody_customers_for_emails({email})
        remote = matches[0] if matches else None
    if customer is not None and remote is None:
        matches = cached_mindbody_customers_for_emails({customer.email})
        remote = matches[0] if matches else None

    if customer is not None:
        profile = db.get(CustomerProfile, customer.id)
        unified = _staff_local_customer_row(customer, profile, remote)
    elif remote is not None:
        unified = _staff_remote_customer_row(remote)
    else:
        raise HTTPException(404, "customer_not_found")

    _staff_attach_booking_counts([unified], db)
    remote_id = str(unified.get("mindbody_client_id") or "")
    customer_email = str(unified.get("email") or "").strip().casefold()
    condition = None
    if customer_email:
        condition = func.lower(Booking.email) == customer_email
    if remote_id:
        remote_condition = Booking.mindbody_client_id == remote_id
        condition = remote_condition if condition is None else (condition | remote_condition)
    bookings = db.scalars(
        select(Booking).where(condition).order_by(Booking.created_at.desc()).limit(50)
    ).all() if condition is not None else []

    history = [{
        "id": b.id,
        "reference": b.reference,
        "class_name": b.klass.title,
        "starts_at": b.klass.starts_at.isoformat(),
        "studio": b.klass.studio.name,
        "status": b.status,
        "payment_status": b.payment_status,
        "payment_method": b.payment_method,
        "amount_cents": b.amount_cents,
        "source": b.source,
    } for b in bookings]
    result = {"customer": unified, "bookings": history}
    if customer is not None and can(user, "customers.manage"):
        adjustments = db.scalars(select(CreditAdjustment).where(
            CreditAdjustment.customer_id == customer.id
        ).order_by(CreditAdjustment.id.desc()).limit(100)).all()
        result["credit_history"] = [{
            "id": entry.id, "before": entry.balance_before, "after": entry.balance_after,
            "delta": entry.delta, "reason": entry.reason, "actor_id": entry.actor_id,
            "actor_name": entry.actor_name, "actor_email": entry.actor_email,
            "created_at": as_utc(entry.created_at).isoformat(),
        } for entry in adjustments]
    if can(user, "finance.view") and customer_email:
        result["shop_orders"] = _staff_shop_orders(db, email=customer_email, limit=10)
    return result


@app.patch("/api/staff/customers/{customer_id}")
def update_customer(customer_id: int, data: CustomerAdminUpdate, user: User = Depends(require("customers.manage")), db: Session = Depends(db_session)):
    customer = db.scalar(select(User).where(User.id == customer_id).with_for_update())
    if not customer or not any(role.name == "Customer" for role in customer.roles):
        raise HTTPException(404, "customer_not_found")
    if data.credits is not None:
        reason = (data.reason or "").strip()
        if not reason or len(reason) > 500:
            raise HTTPException(400, "credit_reason_required")
        if not 0 <= data.credits <= 2147483647:
            raise HTTPException(400, "invalid_credit_balance")
        if data.expected_credits is None:
            raise HTTPException(400, "expected_credit_balance_required")
        profile = db.scalar(select(CustomerProfile).where(
            CustomerProfile.user_id == customer.id
        ).with_for_update())
        before = int(profile.credits or 0) if profile else 0
        if before != data.expected_credits:
            raise HTTPException(409, "credit_balance_changed")
        if before != data.credits:
            if profile is None:
                profile = CustomerProfile(user_id=customer.id, credits=0)
                db.add(profile)
            profile.credits = data.credits
            db.add(CreditAdjustment(
                customer_id=customer.id, actor_id=user.id,
                actor_email=user.email,
                actor_name=" ".join(filter(None, [user.first_name, user.last_name])) or user.email,
                balance_before=before, balance_after=data.credits,
                delta=data.credits - before, reason=reason,
            ))
    if data.is_active is not None:
        customer.is_active = data.is_active
    db.commit()
    return {"ok": True}

@app.get("/api/staff/class-passes")
def list_class_pass_sales(user: User = Depends(require("customers.view")), db: Session = Depends(db_session)):
    rows = db.scalars(select(ClassPassSale).order_by(ClassPassSale.created_at.desc()).limit(100)).all()
    return {"sales": [{
        "id": row.id, "mode": row.mode, "credits": row.credits, "code": row.code,
        "amount_cents": row.amount_cents, "payment_method": row.payment_method,
        "customer_id": row.customer_user_id, "status": row.status,
        "created_at": row.created_at.isoformat(), "redeemed_at": row.redeemed_at.isoformat() if row.redeemed_at else None,
    } for row in rows]}

# Legacy implementation intentionally not registered; canonical route lives in feedback_app.py.
# disabled legacy decorator: app.post("/api/staff/class-passes/sell")
def sell_class_pass(data: ClassPassSaleIn, user: User = Depends(require("customers.manage")), db: Session = Depends(db_session)):
    mode = data.mode.strip().lower()
    if mode not in {"account", "gift"}:
        raise HTTPException(400, "invalid_pass_mode")
    payment_method = data.payment_method.strip().lower()
    if payment_method not in {"cash", "card", "bank_transfer", "other"}:
        raise HTTPException(400, "invalid_payment_method")
    now = datetime.now(timezone.utc)
    if mode == "account":
        customer = db.get(User, data.customer_id) if data.customer_id else None
        if not customer or not any(role.name == "Customer" for role in customer.roles):
            raise HTTPException(404, "customer_not_found")
        profile = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == customer.id).with_for_update())
        if not profile:
            profile = CustomerProfile(user_id=customer.id)
            db.add(profile); db.flush()
        profile.credits += 10
        sale = ClassPassSale(mode="account", credits=10, amount_cents=21900, payment_method=payment_method, customer_user_id=customer.id, redeemed_by_user_id=customer.id, created_by=user.id, status="assigned", redeemed_at=now)
        db.add(sale); db.commit(); db.refresh(sale)
        return {"sale":{"id":sale.id,"mode":sale.mode,"credits":10,"customer_id":customer.id,"balance":profile.credits,"status":sale.status}}
    code = "CLASSY-" + secrets.token_hex(3).upper() + "-" + secrets.token_hex(3).upper()
    while db.scalar(select(ClassPassSale.id).where(ClassPassSale.code == code)):
        code = "CLASSY-" + secrets.token_hex(3).upper() + "-" + secrets.token_hex(3).upper()
    sale = ClassPassSale(mode="gift", credits=10, amount_cents=21900, payment_method=payment_method, code=code, created_by=user.id, status="active")
    db.add(sale); db.commit(); db.refresh(sale)
    return {"sale":{"id":sale.id,"mode":sale.mode,"credits":10,"code":sale.code,"status":sale.status}}

@app.post("/api/staff/users")
def create_staff(data: StaffIn, user: User = Depends(require("users.manage")), db: Session = Depends(db_session)):
    if len(data.password) < 8: raise HTTPException(400, "password_too_short")
    roles = db.scalars(select(Role).where(Role.id.in_(data.role_ids))).all() if data.role_ids else []
    u = User(email=data.email.lower(), password_hash=pwd.hash(data.password), first_name=data.first_name, last_name=data.last_name, roles=list(roles))
    db.add(u)
    try: db.flush()
    except Exception: db.rollback(); raise HTTPException(409, "email_exists")
    coach = None
    if data.coach_name:
        coach = Coach(
            user_id=u.id,
            display_name=data.coach_name,
            photo_url=data.coach_photo,
            languages=",".join(normalize_coach_languages(data.coach_languages)),
        )
        db.add(coach)
        db.flush()
    db.commit(); db.refresh(u)
    if coach:
        from mindbody_sync import mark_local_change
        mark_local_change("coach", coach.id)
    return user_dict(u)

@app.patch("/api/staff/users/{user_id}")
def update_staff(user_id: int, data: StaffUpdate, user: User = Depends(require("users.manage")), db: Session = Depends(db_session)):
    target = db.get(User, user_id)
    if not target: raise HTTPException(404, "not_found")
    if data.first_name is not None: target.first_name = data.first_name
    if data.last_name is not None: target.last_name = data.last_name
    if data.is_active is not None: target.is_active = data.is_active
    if data.role_ids is not None: target.roles = list(db.scalars(select(Role).where(Role.id.in_(data.role_ids))).all())
    db.commit(); return user_dict(target)

@app.post("/api/staff/change-password")
def staff_change_password(data: PasswordChangeIn, user: User = Depends(current_user), db: Session = Depends(db_session)):
    if any(role.name == "Customer" for role in user.roles) and not user.coach:
        raise HTTPException(403, "staff_account_required")
    if not pwd.verify(data.current_password, user.password_hash):
        raise HTTPException(400, "current_password_invalid")
    if len(data.new_password) < 8:
        raise HTTPException(400, "password_too_short")
    user.password_hash = pwd.hash(data.new_password)
    db.commit()
    return {"ok": True}

@app.get("/api/staff/coaches")
def list_coaches(
    include_inactive: bool = False,
    user: User = Depends(require("coaches.view")),
    db: Session = Depends(db_session),
):
    query = select(Coach)
    if not include_inactive:
        query = query.where(Coach.active == True)
    coaches = db.scalars(query.order_by(Coach.display_name)).all()
    return {"coaches": [coach_dict(c) for c in coaches]}

@app.post("/api/staff/coaches/{coach_id}/account")
def create_coach_account(coach_id: int, data: CoachAccountIn, user: User = Depends(require("users.manage")), db: Session = Depends(db_session)):
    coach = db.get(Coach, coach_id)
    if not coach:
        raise HTTPException(404, "coach_not_found")
    if coach.user_id:
        raise HTTPException(409, "coach_account_exists")
    if len(data.password) < 8:
        raise HTTPException(400, "password_too_short")
    coach_role = db.scalar(select(Role).where(Role.name == "Coach"))
    if not coach_role:
        raise HTTPException(500, "coach_role_missing")
    account = User(
        email=data.email.lower(), password_hash=pwd.hash(data.password),
        first_name=data.first_name.strip(), last_name=data.last_name.strip(),
        roles=[coach_role],
    )
    db.add(account)
    try:
        db.flush()
    except Exception:
        db.rollback()
        raise HTTPException(409, "email_exists")
    coach.user_id = account.id
    db.commit()
    return coach_dict(coach)

@app.post("/api/staff/coaches/{coach_id}/reset-password")
def reset_coach_password(coach_id: int, data: PasswordResetIn, user: User = Depends(require("users.manage")), db: Session = Depends(db_session)):
    coach = db.get(Coach, coach_id)
    if not coach:
        raise HTTPException(404, "coach_not_found")
    if not coach.user:
        raise HTTPException(404, "coach_account_not_found")
    if len(data.new_password) < 8:
        raise HTTPException(400, "password_too_short")
    coach.user.password_hash = pwd.hash(data.new_password)
    db.commit()
    return {"ok": True}

@app.get("/api/staff/profile")
def coach_profile(user: User = Depends(current_user)):
    if not user.coach:
        raise HTTPException(404, "coach_profile_not_found")
    return coach_dict(user.coach)

@app.patch("/api/staff/profile")
def update_coach_profile(data: CoachProfileIn, user: User = Depends(current_user), db: Session = Depends(db_session)):
    if not user.coach:
        raise HTTPException(404, "coach_profile_not_found")
    display_name = data.display_name.strip()
    if len(display_name) < 2:
        raise HTTPException(400, "coach_name_required")
    user.coach.display_name = display_name
    user.coach.bio = data.bio.strip()[:2000]
    if data.languages is not None:
        user.coach.languages = ",".join(normalize_coach_languages(data.languages))
    db.commit()
    from mindbody_sync import mark_local_change
    mark_local_change("coach", user.coach.id)
    return coach_dict(user.coach)

@app.post("/api/staff/profile/photo")
async def upload_own_coach_photo(file: UploadFile = File(...), user: User = Depends(current_user), db: Session = Depends(db_session)):
    if not user.coach:
        raise HTTPException(404, "coach_profile_not_found")
    return await store_coach_photo(file, user.coach, db)

@app.delete("/api/staff/profile/photo")
def delete_own_coach_photo(user: User = Depends(current_user), db: Session = Depends(db_session)):
    if not user.coach:
        raise HTTPException(404, "coach_profile_not_found")
    old_photo = user.coach.photo_url
    user.coach.photo_url = ""
    db.commit()
    from mindbody_sync import mark_local_change
    mark_local_change("coach", user.coach.id)
    remove_managed_coach_photo(old_photo)
    return coach_dict(user.coach)

@app.patch("/api/staff/coaches/{coach_id}")
def update_coach(coach_id: int, data: CoachProfileIn, user: User = Depends(require("coaches.manage")), db: Session = Depends(db_session)):
    coach = db.get(Coach, coach_id)
    if not coach:
        raise HTTPException(404, "coach_not_found")
    display_name = data.display_name.strip()
    if len(display_name) < 2:
        raise HTTPException(400, "coach_name_required")
    coach.display_name = display_name
    coach.bio = data.bio.strip()[:2000]
    if data.languages is not None:
        coach.languages = ",".join(normalize_coach_languages(data.languages))
    if data.active is not None:
        coach.active = data.active
    db.commit()
    from mindbody_sync import mark_local_change
    mark_local_change("coach", coach.id)
    return coach_dict(coach)

@app.post("/api/staff/coaches/{coach_id}/photo")
async def upload_coach_photo(coach_id: int, file: UploadFile = File(...), user: User = Depends(require("coaches.manage")), db: Session = Depends(db_session)):
    coach = db.get(Coach, coach_id)
    if not coach:
        raise HTTPException(404, "coach_not_found")
    return await store_coach_photo(file, coach, db)

@app.delete("/api/staff/coaches/{coach_id}/photo")
def delete_coach_photo(coach_id: int, user: User = Depends(require("coaches.manage")), db: Session = Depends(db_session)):
    coach = db.get(Coach, coach_id)
    if not coach:
        raise HTTPException(404, "coach_not_found")
    old_photo = coach.photo_url
    coach.photo_url = ""
    db.commit()
    from mindbody_sync import mark_local_change
    mark_local_change("coach", coach.id)
    remove_managed_coach_photo(old_photo)
    return coach_dict(coach)

@app.get("/api/staff/classes")
def staff_classes(user: User = Depends(require("classes.view")), db: Session = Depends(db_session)):
    # Admin schedule navigation is week-based, so returning the newest rows first can
    # hide the current/next weeks whenever Mindbody has many future recurring sessions.
    # Keep a practical rolling window around "now" and sort chronologically.
    now_berlin = datetime.now(ZoneInfo("Europe/Berlin"))
    week_start = (now_berlin - timedelta(days=now_berlin.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    window_start = week_start - timedelta(days=7)
    window_end = week_start + timedelta(days=120)
    q = (
        select(ClassSession)
        .where(
            ClassSession.starts_at >= window_start.astimezone(timezone.utc),
            ClassSession.starts_at < window_end.astimezone(timezone.utc),
        )
        .order_by(ClassSession.starts_at.asc())
        .limit(2500)
    )
    rows = db.scalars(q).all()
    if user.coach and not can(user, "classes.edit"):
        rows = [r for r in rows if r.coach_id == user.coach.id]

    # Avoid one COUNT query per class when loading a larger date window.
    row_ids = [r.id for r in rows]
    live_counts = {}
    if row_ids:
        live_counts = dict(db.execute(
            select(Booking.class_id, func.count(Booking.id))
            .where(Booking.class_id.in_(row_ids), Booking.status == "reserved")
            .group_by(Booking.class_id)
        ).all())
    for row in rows:
        row._live_reserved = int(live_counts.get(row.id, 0))

    return {"classes": [class_dict(c, db) for c in rows]}

# Legacy implementation intentionally not registered; canonical route lives in feedback_app.py.
# disabled legacy decorator: app.post("/api/staff/classes")
def create_class(data: ClassIn, user: User = Depends(require("classes.create")), db: Session = Depends(db_session)):
    from mindbody_sync import capability_status
    if capability_status()["configured"]:
        raise HTTPException(409, "mindbody_managed_schedule_create_in_mindbody")
    coach_id = data.coach_id
    if user.coach and not can(user, "classes.edit"):
        coach_id = user.coach.id
    studio = db.get(Studio, data.studio_id)
    if not studio: raise HTTPException(400, "invalid_studio")
    title = data.title.strip()
    if not 2 <= len(title) <= 180:
        raise HTTPException(400, "invalid_class_title")
    description = data.description.strip()[:2000]
    repeat_weeks = min(52, max(1, data.repeat_weeks))
    created = []
    for week in range(repeat_weeks):
        starts_at = data.starts_at + timedelta(weeks=week)
        duplicate = db.scalar(select(ClassSession.id).where(ClassSession.studio_id == data.studio_id, ClassSession.title == title, ClassSession.starts_at == starts_at, ClassSession.status == "active"))
        if duplicate:
            continue
        c = ClassSession(studio_id=data.studio_id, title=title, description=description, class_type=data.class_type, coach_id=coach_id, starts_at=starts_at, duration=min(180, max(15, data.duration)), capacity=min(100, max(1, data.capacity)), created_by=user.id)
        db.add(c); db.flush(); created.append(c)
    if not created:
        raise HTTPException(409, "all_recurring_classes_exist")
    db.commit()
    return {"class": class_dict(created[0], db), "created_count": len(created), "requested_count": repeat_weeks}

# Legacy implementation intentionally not registered; canonical route lives in feedback_app.py.
# disabled legacy decorator: app.patch("/api/staff/classes/{class_id}")
def edit_class(class_id: int, data: ClassIn, user: User = Depends(current_user), db: Session = Depends(db_session)):
    c = db.get(ClassSession, class_id)
    if not c: raise HTTPException(404, "not_found")
    if not can(user, "classes.edit"):
        if not (can(user, "classes.edit_own") and user.coach and c.coach_id == user.coach.id): raise HTTPException(403, "permission_denied")
    title = data.title.strip()
    if not 2 <= len(title) <= 180:
        raise HTTPException(400, "invalid_class_title")
    if c.mindbody_class_id:
        provider_field_changes = []
        if data.studio_id != c.studio_id: provider_field_changes.append("studio")
        if title != c.title: provider_field_changes.append("title")
        if data.description.strip()[:2000] != (c.description or ""): provider_field_changes.append("description")
        if data.class_type != c.class_type: provider_field_changes.append("type")
        if abs((as_utc(data.starts_at) - as_utc(c.starts_at)).total_seconds()) > 1: provider_field_changes.append("starts_at")
        if min(180, max(15, data.duration)) != c.duration: provider_field_changes.append("duration")
        if min(100, max(1, data.capacity)) != c.capacity: provider_field_changes.append("capacity")
        if provider_field_changes:
            raise HTTPException(409, detail={"error":"mindbody_managed_schedule_fields","fields":provider_field_changes})
    c.studio_id=data.studio_id; c.title=title; c.description=data.description.strip()[:2000]; c.class_type=data.class_type; c.starts_at=data.starts_at; c.duration=min(180, max(15, data.duration)); c.capacity=min(100, max(1, data.capacity))
    if can(user, "classes.edit"): c.coach_id=data.coach_id
    db.commit(); return class_dict(c, db)

# Legacy implementation intentionally not registered; canonical route lives in feedback_app.py.
# disabled legacy decorator: app.delete("/api/staff/classes/{class_id}")
def delete_class(class_id: int, user: User = Depends(require("classes.delete")), db: Session = Depends(db_session)):
    c=db.get(ClassSession,class_id)
    if not c: raise HTTPException(404,"not_found")
    if c.mindbody_class_id:
        from mindbody_sync import WriteClient
        try:
            WriteClient.from_env().cancel_single_class(str(c.mindbody_class_id))
        except Exception as exc:
            raise HTTPException(503,"mindbody_class_cancellation_unavailable") from exc
    c.status="cancelled"; db.commit(); return {"ok":True}

@app.get("/api/staff/bookings")
def staff_bookings(user: User = Depends(require("bookings.view")), db: Session = Depends(db_session)):
    rows = db.scalars(select(Booking).order_by(Booking.created_at.desc()).limit(500)).all()
    if user.coach and not can(user, "bookings.manage"):
        rows = [b for b in rows if b.klass.coach_id == user.coach.id]
    imported_total = db.scalar(select(func.coalesce(func.sum(ClassSession.source_bookings_total), 0))) or 0
    return {
        "bookings": [{"id":b.id,"reference":b.reference,"class_id":b.class_id,"class_name":b.klass.title,"starts_at":b.klass.starts_at.isoformat(),"studio":b.klass.studio.name,"customer_name":b.customer_name,"email":b.email,"phone":b.phone,"spot_number":b.spot_number,"status":b.status,"payment_status":b.payment_status,"payment_method":b.payment_method,"amount_cents":b.amount_cents,"source":b.source,"mindbody_client_id":b.mindbody_client_id,"mindbody_sync_status":b.mindbody_sync_status,"mindbody_sync_error":b.mindbody_sync_error,"mindbody_visit_id":b.mindbody_visit_id} for b in rows],
        "imported_booking_count": int(imported_total),
        "imported_booking_mode": "live_mirror_with_customer_data" if any(b.source == "mindbody" for b in rows) else "aggregated_without_personal_data",
    }

@app.patch("/api/staff/bookings/{booking_id}")
def staff_booking_update(booking_id: int, data: BookingUpdate, user: User = Depends(require("bookings.manage")), db: Session = Depends(db_session)):
    b=db.get(Booking,booking_id)
    if not b: raise HTTPException(404,"not_found")
    if data.status is not None and data.status == "reserved" and b.status != "reserved" and b.klass.mindbody_class_id:
        raise HTTPException(409, "mindbody_booking_reactivation_requires_new_booking")
    if data.status is not None and data.status == "cancelled" and b.status == "reserved":
        from mindbody_sync import cancel_local_booking_strict
        try:
            cancel_local_booking_strict(b.id)
        except Exception as exc:
            raise HTTPException(503, "mindbody_cancellation_unavailable") from exc
    if data.status is not None: b.status=data.status
    if data.payment_status is not None: b.payment_status=data.payment_status
    if data.amount_cents is not None: b.amount_cents=max(0,data.amount_cents)
    db.commit(); return {"ok":True}

def parse_upload_rows(content: bytes, filename: str):
    ext = Path(filename).suffix.lower()
    if ext == ".csv":
        text = content.decode("utf-8-sig", errors="replace")
        return list(csv.DictReader(io.StringIO(text)))
    if ext in (".xlsx", ".xlsm"):
        wb=load_workbook(io.BytesIO(content), read_only=True, data_only=True); ws=wb.active
        rows=list(ws.iter_rows(values_only=True));
        if not rows: return []
        headers=[str(x or "").strip() for x in rows[0]]
        return [{headers[i]: row[i] for i in range(min(len(headers),len(row)))} for row in rows[1:] if any(v is not None for v in row)]
    return []

def pick(row, *names):
    normalized={str(k).strip().lower():v for k,v in row.items()}
    for n in names:
        if n.lower() in normalized and normalized[n.lower()] not in (None,""): return normalized[n.lower()]
    return None

def studio_from_value(value, db):
    s=str(value or "").lower()
    for sid,name,_,_ in STUDIOS:
        if sid in s or name.lower().split(" · ")[0] in s: return sid
    return None

@app.get("/api/staff/uploads")
def list_uploads(user: User = Depends(require("schedules.upload")), db: Session = Depends(db_session)):
    rows=db.scalars(select(ScheduleUpload).order_by(ScheduleUpload.created_at.desc()).limit(100)).all()
    return {"uploads":[{"id":x.id,"filename":x.filename,"status":x.status,"imported_rows":x.imported_rows,"created_at":x.created_at.isoformat()} for x in rows]}

@app.post("/api/staff/uploads/schedule")
async def upload_schedule(file: UploadFile = File(...), user: User = Depends(require("schedules.upload")), db: Session = Depends(db_session)):
    content=await file.read()
    if len(content)>10*1024*1024: raise HTTPException(413,"file_too_large")
    ext=Path(file.filename or "upload").suffix.lower()
    if ext not in (".csv",".xlsx",".xlsm",".pdf"): raise HTTPException(400,"unsupported_file")
    safe_name=f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(4)}{ext}"
    path=UPLOAD_DIR/safe_name; path.write_bytes(content)
    record=ScheduleUpload(filename=file.filename or safe_name,saved_path=str(path),uploaded_by=user.id,status="received")
    db.add(record); db.flush(); imported=0
    if ext != ".pdf":
        try:
            for row in parse_upload_rows(content,file.filename or safe_name):
                sid=studio_from_value(pick(row,"studio","standort","location"),db)
                title=str(pick(row,"kurs","class","title","name") or "Class").strip()
                ctype=str(pick(row,"type","class type","typ") or "Reformer").strip()
                datev=pick(row,"datum","date","tag"); timev=pick(row,"uhrzeit","time","start"); combined=pick(row,"starts_at","start at")
                if combined: starts=date_parser.parse(str(combined))
                elif datev and timev: starts=date_parser.parse(f"{datev} {timev}")
                else: continue
                coach_id=user.coach.id if user.coach and not can(user,"classes.edit") else None
                coach_name=str(pick(row,"coach","trainer","instructor") or "").strip()
                if coach_id is None and coach_name:
                    coach=db.scalar(select(Coach).where(func.lower(Coach.display_name)==coach_name.lower())); coach_id=coach.id if coach else None
                cap=int(pick(row,"capacity","plätze","plaetze","anzahl der plätze") or (db.get(Studio,sid).capacity if sid and db.get(Studio,sid) else 10))
                duration=int(pick(row,"duration","dauer") or 50)
                if not sid: continue
                db.add(ClassSession(studio_id=sid,title=title,class_type=ctype,coach_id=coach_id,starts_at=starts,duration=duration,capacity=cap,created_by=user.id)); imported+=1
            record.status="imported" if imported else "received_no_rows"; record.imported_rows=imported
        except Exception as exc:
            record.status="received_parse_error"
    else:
        record.status="received_pdf"
    db.commit(); return {"ok":True,"status":record.status,"imported_rows":imported}

@app.get("/api/staff/marketing")
def marketing(user: User = Depends(require("pro.view"))):
    return {"locked": True, "premium": True, "title": "Email Marketing", "message": "Premium module — available as a future upgrade."}

@app.get("/api/public/overview")
def public_overview(db: Session = Depends(db_session)):
    latest = db.scalar(select(func.max(ClassSession.starts_at)))
    earliest = db.scalar(select(func.min(ClassSession.starts_at)))
    return {
        "studios": db.scalar(select(func.count(Studio.id))) or 0,
        "coaches": db.scalar(select(func.count(Coach.id)).where(Coach.active == True)) or 0,
        "class_formats": db.scalar(select(func.count(func.distinct(ClassSession.title)))) or 0,
        "sessions": db.scalar(select(func.count(ClassSession.id))) or 0,
        "bookings": int(db.scalar(select(func.coalesce(func.sum(ClassSession.source_bookings_total), 0))) or 0),
        "available_from": earliest.isoformat() if earliest else None,
        "available_to": latest.isoformat() if latest else None,
        "source": "Mindbody export",
    }


@app.get("/api/public/coaches")
def public_coaches(db: Session = Depends(db_session)):
    session_counts = dict(db.execute(
        select(ClassSession.coach_id, func.count(ClassSession.id))
        .where(ClassSession.coach_id.is_not(None))
        .group_by(ClassSession.coach_id)
    ).all())
    booking_counts = dict(db.execute(
        select(ClassSession.coach_id, func.coalesce(func.sum(ClassSession.source_bookings_total), 0))
        .where(ClassSession.coach_id.is_not(None))
        .group_by(ClassSession.coach_id)
    ).all())
    coach_studios: dict[int, set[str]] = {}
    for coach_id, studio_name in db.execute(
        select(ClassSession.coach_id, Studio.name)
        .join(Studio, Studio.id == ClassSession.studio_id)
        .where(ClassSession.coach_id.is_not(None))
        .distinct()
    ).all():
        coach_studios.setdefault(coach_id, set()).add(studio_name)
    coaches = db.scalars(select(Coach).where(Coach.active == True).order_by(Coach.display_name)).all()
    return {"coaches": [{
        "id": coach.id,
        "display_name": coach.display_name,
        "photo_url": coach.photo_url,
        "bio": coach.bio,
        "languages": coach_languages(coach),
        "sessions": int(session_counts.get(coach.id, 0)),
        "bookings": int(booking_counts.get(coach.id, 0)),
        "studios": sorted(coach_studios.get(coach.id, set())),
    } for coach in coaches]}


@app.get("/api/public/classes")
def public_class_catalog(db: Session = Depends(db_session)):
    rows = db.execute(
        select(
            ClassSession.title,
            ClassSession.class_type,
            Studio.id,
            Studio.name,
            func.count(ClassSession.id),
            func.coalesce(func.sum(ClassSession.source_bookings_total), 0),
            func.count(func.distinct(ClassSession.coach_id)),
        )
        .join(Studio, Studio.id == ClassSession.studio_id)
        .group_by(ClassSession.title, ClassSession.class_type, Studio.id, Studio.name)
        .order_by(ClassSession.title)
    ).all()
    return {"classes": [{
        "name": title, "type": class_type, "studio": studio_id, "studio_name": studio_name,
        "sessions": int(sessions), "bookings": int(bookings), "coaches": int(coaches),
    } for title, class_type, studio_id, studio_name, sessions, bookings, coaches in rows]}


def berlin_day(value: str, *, end: bool = False) -> datetime:
    parsed = date.fromisoformat(value)
    if end:
        parsed += timedelta(days=1)
    return datetime.combine(parsed, time.min, tzinfo=ZoneInfo("Europe/Berlin"))


@app.get("/api/schedule")
def public_schedule(
    response: Response,
    from_: Optional[str] = Query(default=None, alias="from"),
    to: Optional[str] = Query(default=None),
    db: Session = Depends(db_session),
):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    try:
        start = berlin_day(from_) if from_ else datetime.now(ZoneInfo("Europe/Berlin")).replace(hour=0, minute=0, second=0, microsecond=0)
        end = berlin_day(to, end=True) if to else start + timedelta(days=90)
    except ValueError:
        raise HTTPException(422, "invalid_date_range")
    if end <= start or end - start > timedelta(days=90):
        raise HTTPException(422, "invalid_date_range")
    now = datetime.now(timezone.utc)
    visible_from = max(as_utc(start), now)
    q=select(ClassSession).options(
        joinedload(ClassSession.studio),
        joinedload(ClassSession.coach),
    ).where(
        ClassSession.starts_at >= visible_from,
        ClassSession.starts_at < end,
        ClassSession.status == "active",
    ).order_by(ClassSession.starts_at).limit(1200)
    rows=db.scalars(q).all()
    class_ids = [row.id for row in rows]
    if class_ids:
        live_counts = dict(db.execute(
            select(Booking.class_id, func.count(Booking.id))
            .where(Booking.class_id.in_(class_ids), Booking.status == "reserved")
            .group_by(Booking.class_id)
        ).all())
        for row in rows:
            row._live_reserved = int(live_counts.get(row.id, 0))

        language_model = globals().get("ClassLanguage")
        if language_model is not None:
            languages = dict(db.execute(
                select(language_model.class_id, language_model.language)
                .where(language_model.class_id.in_(class_ids))
            ).all())
            for row in rows:
                row._class_language = str(languages.get(row.id, "de")).lower()
    return {"classes":[class_dict(c,db) for c in rows], "from": from_, "to": to}

FALLBACK_COACHES = {"Anna", "Andrea", "Christina", "Gabriella", "Ida", "Jessi", "Kimberley", "Melina", "Nathalie", "Sani", "Zora", "Laetitia"}
FALLBACK_CLASS_TYPES = {"Reformer", "Powerformer", "Mat", "Barre"}

def resolve_public_class(data: PublicBookingIn, user: Optional[User], db: Session):
    try:
        class_id = int(data.classId)
    except (TypeError, ValueError):
        class_id = None
    if class_id is not None:
        return db.get(ClassSession, class_id)

    external_id = str(data.classId).strip()
    mapped = db.get(PublicClassMap, external_id)
    if mapped:
        mapped_class = db.get(ClassSession, mapped.class_id)
        if mapped_class and mapped_class.mindbody_class_id:
            return mapped_class

    # Production schedule is Mindbody-authoritative. Never create a bookable class
    # from browser-supplied title/time/capacity metadata when the provider is
    # configured; that could create a phantom local-only session.
    try:
        from mindbody_sync import capability_status
        mindbody_managed = bool(capability_status().get("configured"))
    except Exception:
        mindbody_managed = bool(os.getenv("MINDBODY_API_KEY") and os.getenv("MINDBODY_SITE_ID"))
    if mindbody_managed:
        raise HTTPException(409, "mindbody_managed_schedule")

    if not user or portal_for(user) != "/account":
        raise HTTPException(401, "customer_login_required")
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})-(bhf1|ladies|sachsen|bornheim|mid|oval)-(\d{4})", external_id)
    if not match or data.studioId != match.group(2) or data.classType not in FALLBACK_CLASS_TYPES or not data.startsAt:
        raise HTTPException(400, "invalid_public_class")
    starts_at = as_utc(data.startsAt)
    now = datetime.now(timezone.utc)
    if starts_at < now - timedelta(hours=1) or starts_at > now + timedelta(days=21):
        raise HTTPException(400, "invalid_public_class_time")
    if not (2 <= len(data.title.strip()) <= 180):
        raise HTTPException(400, "invalid_public_class_title")
    coach_id = None
    coach_name = data.coachName.strip()
    if coach_name in FALLBACK_COACHES:
        coach = db.scalar(select(Coach).where(func.lower(Coach.display_name) == coach_name.lower()))
        if not coach:
            coach = Coach(display_name=coach_name)
            db.add(coach); db.flush()
        coach_id = coach.id
    klass = ClassSession(
        studio_id=data.studioId,
        title=data.title.strip(),
        class_type=data.classType,
        coach_id=coach_id,
        starts_at=starts_at,
        duration=min(120, max(15, data.duration)),
        capacity=min(30, max(1, data.capacity)),
        created_by=user.id,
    )
    db.add(klass); db.flush()
    db.add(PublicClassMap(external_id=external_id, class_id=klass.id)); db.flush()
    return klass

# Legacy implementation intentionally not registered; canonical route lives in feedback_app.py.
# disabled legacy decorator: app.post("/api/bookings")
def public_booking(data: PublicBookingIn, background_tasks: BackgroundTasks, user: Optional[User] = Depends(optional_user), db: Session = Depends(db_session)):
    c=resolve_public_class(data,user,db)
    if not c or c.status!="active": raise HTTPException(409,"class_unavailable")
    if as_utc(c.starts_at) <= datetime.now(timezone.utc): raise HTTPException(409,"class_started")
    live_reserved=db.scalar(select(func.count(Booking.id)).where(Booking.class_id==c.id,Booking.status=="reserved")) or 0
    reserved=int(c.imported_bookings or 0)+int(live_reserved)
    if reserved>=c.capacity: raise HTTPException(409,"class_full")
    duplicate=db.scalar(select(Booking).where(Booking.class_id==c.id,Booking.email==data.email.lower(),Booking.status=="reserved"))
    if duplicate: raise HTTPException(409,"duplicate_booking")
    if data.spot:
        if data.spot <= int(c.imported_bookings or 0): raise HTTPException(409,"spot_taken")
        spot_taken=db.scalar(select(Booking).where(Booking.class_id==c.id,Booking.spot_number==data.spot,Booking.status=="reserved"))
        if spot_taken: raise HTTPException(409,"spot_taken")
    ref="CP-"+secrets.token_hex(4).upper()
    use_credit = False
    profile = None
    if user and portal_for(user) == "/account" and user.email.lower() == data.email.lower():
        profile = db.scalar(select(CustomerProfile).where(CustomerProfile.user_id == user.id).with_for_update())
        if profile and profile.credits > 0:
            profile.credits -= 1
            use_credit = True
    b=Booking(reference=ref,class_id=c.id,customer_name=(data.firstName+" "+data.lastName).strip(),email=data.email.lower(),phone=data.phone,spot_number=data.spot,payment_method="class_credit" if use_credit else data.paymentMethod,payment_status="paid" if use_credit else "pending",amount_cents=0 if use_credit else (2800 if data.paymentMethod else 0))
    db.add(b); db.flush()
    if user and portal_for(user) == "/account" and user.email.lower() == data.email.lower():
        db.add(CustomerBookingLink(booking_id=b.id, user_id=user.id))
    db.commit()
    background_tasks.add_task(send_transactional_email, *booking_email_data(b))
    return {"booking":{"reference":ref},"payment_status":b.payment_status,"credit_used":use_credit,"credits_remaining":profile.credits if profile else None}

@app.get("/api/bookings")
def public_bookings(email: str, reference: str, db: Session = Depends(db_session)):
    normalized_ref = reference.strip().upper()
    booking = db.scalar(select(Booking).where(Booking.email == email.strip().lower(), Booking.reference == normalized_ref))
    if not booking:
        raise HTTPException(404, "booking_not_found")
    return {"credits":0,"bookings":[{"reference":booking.reference,"status":booking.status,"starts_at":booking.klass.starts_at.isoformat(),"name":booking.klass.title,"studio_name":booking.klass.studio.name,"spot_number":booking.spot_number}]}

@app.delete("/api/bookings")
def public_cancel(payload: dict, background_tasks: BackgroundTasks, db: Session = Depends(db_session)):
    ref=str(payload.get("reference", "")); email=str(payload.get("email", "")).lower()
    b=db.scalar(select(Booking).where(Booking.reference==ref,Booking.email==email))
    if not b: raise HTTPException(404,"not_found")
    if b.status != "reserved": raise HTTPException(409,"booking_not_active")
    if datetime.now(timezone.utc) >= as_utc(b.klass.starts_at) - timedelta(hours=12):
        raise HTTPException(409, "cancellation_window_closed")
    from mindbody_sync import cancel_local_booking_strict
    try:
        cancel_local_booking_strict(b.id)
    except Exception as exc:
        raise HTTPException(503, "mindbody_cancellation_unavailable") from exc
    b.status="cancelled"
    refunded_credits = credit_refund_for_cancelled_booking(b, db)
    db.commit()
    background_tasks.add_task(send_transactional_email, *cancellation_email_data(b))
    return {"ok":True, "credits_refunded": refunded_credits}

@app.post("/api/waitlist")
def join_waitlist(data: WaitlistIn, background_tasks: BackgroundTasks, user: Optional[User] = Depends(optional_user), db: Session = Depends(db_session)):
    c = db.get(ClassSession, data.classId)
    if not c:
        raise HTTPException(404, "not_found")

    if c.mindbody_class_id:
        from mindbody_sync import refresh_class_availability_strict
        try:
            refreshed = refresh_class_availability_strict(c.id)
        except Exception as exc:
            raise HTTPException(503, "mindbody_waitlist_unavailable") from exc
        if int(refreshed.get("spots", 0) or 0) > 0:
            raise HTTPException(409, "spots_available")

    # Serialize waitlist joins for this class. This prevents two simultaneous
    # requests from both creating a provider waitlist entry before either local
    # insert becomes visible.
    c = db.scalar(
        select(ClassSession)
        .where(ClassSession.id == c.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not c:
        raise HTTPException(404, "not_found")

    live_reserved = db.scalar(select(func.count(Booking.id)).where(Booking.class_id == c.id, Booking.status == "reserved")) or 0
    reserved = int(c.imported_bookings or 0) + int(live_reserved)
    if reserved < c.capacity:
        raise HTTPException(409, "spots_available")

    email = data.email.lower()
    existing = db.scalar(select(Waitlist).where(Waitlist.class_id == c.id, Waitlist.email == email))
    if existing:
        raise HTTPException(409, "already_waitlisted")

    first_name = data.firstName.strip()
    last_name = data.lastName.strip()
    if user and portal_for(user) == "/account" and user.email.lower() == email:
        first_name = first_name or user.first_name
        last_name = last_name or user.last_name

    remote_client_id = None
    remote_entry_id = None
    if c.mindbody_class_id:
        from mindbody_sync import add_remote_waitlist
        try:
            remote_client_id, remote_entry_id = add_remote_waitlist(
                class_id=str(c.mindbody_class_id),
                email=email,
                first_name=first_name,
                last_name=last_name,
                phone=data.phone.strip(),
            )
        except Exception as exc:
            if "waitlist_name_required" in str(exc):
                raise HTTPException(422, "waitlist_name_required") from exc
            raise HTTPException(503, "mindbody_waitlist_unavailable") from exc

    reference = "WL-" + secrets.token_hex(6).upper()
    while db.scalar(select(Waitlist.id).where(Waitlist.reference == reference)):
        reference = "WL-" + secrets.token_hex(6).upper()

    try:
        w = Waitlist(
            class_id=c.id,
            email=email,
            first_name=first_name,
            last_name=last_name,
            reference=reference,
            mindbody_client_id=remote_client_id,
            mindbody_waitlist_entry_id=remote_entry_id,
            mindbody_sync_status="synced" if remote_entry_id else "local",
            mindbody_sync_error="",
        )
        db.add(w)
        db.flush()
        if user and portal_for(user) == "/account" and user.email.lower() == email:
            db.add(CustomerWaitlistLink(waitlist_id=w.id, user_id=user.id))
        db.commit()
    except Exception:
        db.rollback()
        if remote_entry_id:
            from mindbody_sync import remove_remote_waitlist
            try:
                remove_remote_waitlist(remote_entry_id)
            except Exception:
                pass
        raise

    starts = as_utc(c.starts_at).astimezone(ZoneInfo("Europe/Berlin"))
    background_tasks.add_task(send_transactional_email, email, f"Warteliste · {c.title}", "Du bist auf der Warteliste", [
        f"{c.title} · {starts.strftime('%d.%m.%Y um %H:%M Uhr')} · {c.studio.name}",
        "Dein Wartelisteneintrag wurde bestätigt.",
        "Wir informieren dich, sobald ein Platz frei wird.",
    ])
    return {"reference": reference, "synced": bool(remote_entry_id)}

@app.delete("/api/waitlist")
def leave_waitlist_public(data: WaitlistCancelIn, db: Session = Depends(db_session)):
    reference = data.reference.strip().upper()
    email = data.email.lower()
    row = db.scalar(select(Waitlist).where(Waitlist.reference == reference, Waitlist.email == email))
    if not row:
        raise HTTPException(404, "waitlist_not_found")
    if row.mindbody_waitlist_entry_id:
        from mindbody_sync import remove_remote_waitlist
        try:
            remove_remote_waitlist(row.mindbody_waitlist_entry_id)
        except Exception as exc:
            row.mindbody_sync_status = "remove_failed"
            row.mindbody_sync_error = str(exc)[:1500]
            db.commit()
            raise HTTPException(503, "mindbody_waitlist_unavailable") from exc
    db.delete(row)
    db.commit()
    return {"ok": True}
