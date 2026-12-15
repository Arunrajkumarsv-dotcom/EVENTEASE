"""OTP generation, hashing, expiration, attempt tracking, and verification service."""

from datetime import datetime, timedelta, timezone
import hmac
import re
import secrets
import uuid

from flask import current_app, has_app_context

from config import Config
from utils.data_store import (
    append_activity_log,
    cleanup_expired_otps,
    create_otp_record,
    get_latest_active_otp,
    get_otp_record_by_id,
    increment_otp_failed_attempts,
    invalidate_otp_record,
    invalidate_previous_otps,
    mark_otp_verified_atomic,
)
from utils.email_service import send_otp_email

OTP_CODE_REGEX = re.compile(r"^\d{6}$")


def _cfg_int(key: str, default: int) -> int:
    if has_app_context() and key in current_app.config:
        return int(current_app.config[key])
    return int(getattr(Config, key, default))


def _secret_key() -> bytes:
    secret = (
        current_app.config.get("SECRET_KEY")
        if has_app_context() and current_app.config.get("SECRET_KEY")
        else Config.SECRET_KEY
    )
    return str(secret).encode("utf-8")


def generate_otp() -> str:
    """Generate a cryptographically secure 6-digit OTP using Python's secrets module."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(otp_id: str, otp_code: str) -> str:
    """Hash an OTP with the application secret key and unique otp_id."""
    payload = f"{otp_id}:{otp_code}".encode("utf-8")
    return hmac.new(_secret_key(), payload, "sha256").hexdigest()


def mask_email(email: str) -> str:
    """Mask an email address for UI display (e.g., a***@campus.edu)."""
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        masked_local = "*"
    elif len(local) == 2:
        masked_local = local[0] + "*"
    else:
        masked_local = local[0] + "***" + local[-1]
    return f"{masked_local}@{domain}"


def issue_otp(
    email: str,
    purpose: str,
    recipient_name: str = "Student",
    student_id: str = "",
    pending_payload: dict | None = None,
) -> tuple[bool, int, str, dict]:
    """Enforce resend cooldown, invalidate old OTPs, store hashed OTP, and send real email."""
    normalized_email = (email or "").strip().lower()
    cooldown_seconds = _cfg_int("OTP_RESEND_COOLDOWN_SECONDS", 60)
    expiry_seconds = _cfg_int("OTP_EXPIRY_SECONDS", 300)

    cleanup_expired_otps()

    # Check 60-second resend cooldown against database record
    latest = get_latest_active_otp(normalized_email, purpose)
    if latest is not None and latest.get("last_sent_at"):
        try:
            last_sent_dt = datetime.fromisoformat(latest["last_sent_at"])
            elapsed = (datetime.now(timezone.utc) - last_sent_dt).total_seconds()
            if elapsed < cooldown_seconds:
                retry_after = max(1, int(cooldown_seconds - elapsed + 0.999))
                return (
                    False,
                    429,
                    f"Please wait {retry_after} seconds before requesting another verification code.",
                    {"retry_after": retry_after},
                )
        except ValueError:
            pass

    # Invalidate previous active OTPs for this (email, purpose)
    invalidate_previous_otps(normalized_email, purpose)

    now_dt = datetime.now(timezone.utc)
    expires_dt = now_dt + timedelta(seconds=expiry_seconds)
    otp_id = f"OTP-{uuid.uuid4().hex[:12].upper()}"
    otp_code = generate_otp()
    otp_hash = hash_otp(otp_id, otp_code)

    record = {
        "otp_id": otp_id,
        "email": normalized_email,
        "otp_hash": otp_hash,
        "purpose": purpose,
        "student_id": (student_id or "").strip().upper(),
        "pending_payload": pending_payload or {},
        "expires_at": expires_dt.isoformat(),
        "failed_attempts": 0,
        "last_sent_at": now_dt.isoformat(),
        "verified": False,
        "invalidated": False,
        "created_at": now_dt.isoformat(),
    }
    create_otp_record(record)

    sent_ok, delivery_msg = send_otp_email(
        to_email=normalized_email,
        otp_code=otp_code,
        purpose=purpose,
        recipient_name=recipient_name,
    )
    if not sent_ok:
        invalidate_otp_record(otp_id)
        append_activity_log(
            "OTP_EMAIL_FAILED",
            actor=student_id or normalized_email,
            details=f"Purpose={purpose}: {delivery_msg}",
        )
        return False, 502, delivery_msg, {}

    append_activity_log(
        "OTP_SENT",
        actor=student_id or normalized_email,
        details=f"Issued {purpose} verification code to {mask_email(normalized_email)} ({otp_id}).",
    )
    return (
        True,
        200,
        f"A 6-digit verification code has been sent to {mask_email(normalized_email)}.",
        {
            "otp_id": otp_id,
            "masked_email": mask_email(normalized_email),
            "expires_in": expiry_seconds,
            "cooldown": cooldown_seconds,
        },
    )


def verify_otp(
    otp_id: str,
    email: str,
    purpose: str,
    submitted_code: str,
) -> tuple[bool, int, str, dict | None]:
    """Verify a submitted 6-digit OTP against stored hash, expiry, attempts, and replay protection."""
    code = (submitted_code or "").strip()
    if not OTP_CODE_REGEX.match(code):
        return False, 400, "Please enter a valid 6-digit numeric verification code.", None

    normalized_email = (email or "").strip().lower()
    record = get_otp_record_by_id(otp_id) if otp_id else get_latest_active_otp(normalized_email, purpose)

    if record is None or record.get("purpose") != purpose:
        return False, 400, "Verification session is invalid or expired. Please request a new code.", None

    if normalized_email and record.get("email") != normalized_email:
        return False, 400, "Verification session does not match this email address.", None

    if record.get("verified"):
        return False, 400, "This verification code has already been used. Please request a new one.", None

    if record.get("invalidated"):
        return False, 400, "This verification code is no longer valid. Please request a new code.", None

    # Check 5-minute expiration
    try:
        expires_dt = datetime.fromisoformat(record["expires_at"])
        if datetime.now(timezone.utc) > expires_dt:
            invalidate_otp_record(record["otp_id"])
            return False, 400, "Verification code has expired (5-minute limit). Please click Resend OTP.", None
    except ValueError:
        invalidate_otp_record(record["otp_id"])
        return False, 400, "Verification session corrupted. Please request a new code.", None

    max_attempts = _cfg_int("OTP_MAX_ATTEMPTS", 5)
    if int(record.get("failed_attempts", 0)) >= max_attempts:
        invalidate_otp_record(record["otp_id"])
        return False, 429, "Maximum incorrect attempts (5) reached. Please request a new verification code.", None

    expected_hash = record["otp_hash"]
    actual_hash = hash_otp(record["otp_id"], code)

    if not hmac.compare_digest(expected_hash, actual_hash):
        updated = increment_otp_failed_attempts(record["otp_id"], max_attempts=max_attempts)
        attempts = int(updated.get("failed_attempts", 1)) if updated else max_attempts
        remaining = max(0, max_attempts - attempts)
        append_activity_log(
            "OTP_VERIFY_FAILED",
            actor=record.get("student_id") or record.get("email"),
            details=f"Purpose={purpose}, failed_attempts={attempts}/{max_attempts}.",
        )
        if remaining == 0:
            return False, 429, "Maximum incorrect attempts (5) reached. Please request a new verification code.", None
        return False, 400, f"Invalid verification code. {remaining} attempt(s) remaining.", None

    # Atomically mark verified to eliminate replay attacks
    verified_doc = mark_otp_verified_atomic(record["otp_id"])
    if verified_doc is None:
        return False, 400, "This verification code has already been used.", None

    append_activity_log(
        "OTP_VERIFIED",
        actor=record.get("student_id") or record.get("email"),
        details=f"Verified {purpose} OTP ({record['otp_id']}).",
    )
    return True, 200, "Email verification successful.", verified_doc
