"""Unified database backend dispatcher for EventEase.

Uses MongoDB Atlas (`utils/db_store.py`) when MONGODB_URI or a test MONGO_CLIENT
is configured; otherwise automatically uses SQLite (`utils/sqlite_store.py`).
"""

import csv
from datetime import datetime
import io
import re

from flask import current_app, has_app_context

from config import Config
from utils import db_store as _mongo
from utils import sqlite_store as _sqlite


def using_mongodb() -> bool:
    """Return True when MongoDB Atlas or a test MongoClient is active."""
    if has_app_context():
        if current_app.config.get("USE_SQLITE"):
            return False
        if current_app.config.get("MONGO_CLIENT") is not None:
            return True
        return bool(current_app.config.get("MONGODB_URI"))
    return bool(Config.MONGODB_URI)


def active_backend_name() -> str:
    """Human-readable label for the active persistence engine."""
    return "MongoDB Atlas" if using_mongodb() else "SQLite"


def _backend():
    return _mongo if using_mongodb() else _sqlite


def append_activity_log(action: str, actor: str = "system", details: str = "") -> None:
    _backend().append_activity_log(action, actor=actor, details=details)


def read_activity_log(limit: int = 50) -> list[str]:
    return _backend().read_activity_log(limit=limit)


def append_contact_inquiry(name: str, email: str, subject: str, message: str) -> None:
    _backend().append_contact_inquiry(name, email, subject, message)


def get_categories() -> list[str]:
    return _backend().get_categories()


def save_categories(categories: list[str]) -> list[str]:
    return _backend().save_categories(categories)


def add_category_record(category_name: str) -> tuple[bool, str]:
    return _backend().add_category_record(category_name)


def delete_category_record(category_name: str) -> tuple[bool, str]:
    return _backend().delete_category_record(category_name)


def get_all_students(include_password_hash: bool = False) -> list[dict]:
    return _backend().get_all_students(include_password_hash=include_password_hash)


def find_student_by_identifier(identifier: str, include_password_hash: bool = True) -> dict | None:
    return _backend().find_student_by_identifier(identifier, include_password_hash=include_password_hash)


def create_student_record(student_data: dict) -> tuple[bool, str, dict | None]:
    return _backend().create_student_record(student_data)


def get_all_events() -> list[dict]:
    return _backend().get_all_events()


def get_event_by_id(event_id: str) -> dict | None:
    return _backend().get_event_by_id(event_id)


def create_event_record(event_payload: dict) -> dict:
    return _backend().create_event_record(event_payload)


def update_event_record(event_id: str, updates: dict) -> tuple[bool, str, dict | None]:
    return _backend().update_event_record(event_id, updates)


def toggle_event_registration_status(event_id: str) -> tuple[bool, str, bool | None]:
    return _backend().toggle_event_registration_status(event_id)


def delete_event_record(event_id: str) -> tuple[bool, str]:
    return _backend().delete_event_record(event_id)


def get_all_registrations() -> list[dict]:
    return _backend().get_all_registrations()


def register_student_for_event_atomic(student: dict, event_id: str) -> tuple[bool, str, dict | None]:
    return _backend().register_student_for_event_atomic(student, event_id)


def cancel_registration_atomic(
    registration_id: str,
    student_id: str | None = None,
    is_admin: bool = False,
) -> tuple[bool, str]:
    return _backend().cancel_registration_atomic(registration_id, student_id=student_id, is_admin=is_admin)


def cleanup_expired_otps() -> None:
    _backend().cleanup_expired_otps()


def get_latest_active_otp(email: str, purpose: str) -> dict | None:
    return _backend().get_latest_active_otp(email, purpose)


def get_otp_record_by_id(otp_id: str) -> dict | None:
    return _backend().get_otp_record_by_id(otp_id)


def invalidate_previous_otps(email: str, purpose: str) -> None:
    _backend().invalidate_previous_otps(email, purpose)


def create_otp_record(record: dict) -> dict:
    return _backend().create_otp_record(record)


def invalidate_otp_record(otp_id: str) -> None:
    _backend().invalidate_otp_record(otp_id)


def increment_otp_failed_attempts(otp_id: str, max_attempts: int = 5) -> dict | None:
    return _backend().increment_otp_failed_attempts(otp_id, max_attempts=max_attempts)


def mark_otp_verified_atomic(otp_id: str) -> dict | None:
    return _backend().mark_otp_verified_atomic(otp_id)


def check_and_increment_rate_limit(bucket_key: str, max_hits: int, window_seconds: int) -> tuple[bool, int]:
    return _backend().check_and_increment_rate_limit(bucket_key, max_hits, window_seconds)


def build_participants_csv_bytes(event: dict, registrations: list[dict]) -> tuple[io.BytesIO, str]:
    """Generate participant CSV in memory using csv.writer + csv.DictWriter and log to active backend."""
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", event.get("title", "event")).strip("_").lower()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{safe_slug}_{event.get('id', 'evt')}_{timestamp}.csv"

    fieldnames = [
        "registration_id",
        "student_id",
        "student_name",
        "student_email",
        "department",
        "year",
        "phone",
        "registered_at",
        "status",
    ]

    text_buf = io.StringIO()
    summary_writer = csv.writer(text_buf)
    summary_writer.writerow(["EventEase Participant Export"])
    summary_writer.writerow(["Event Title", event.get("title", ""), "Category", event.get("category", "")])
    summary_writer.writerow(["Event Date", event.get("date", ""), "Venue", event.get("venue", "")])
    summary_writer.writerow(["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Total Records", len(registrations)])
    summary_writer.writerow([])

    dict_writer = csv.DictWriter(text_buf, fieldnames=fieldnames)
    dict_writer.writeheader()
    for reg in registrations:
        dict_writer.writerow({field: reg.get(field, "") for field in fieldnames})

    append_activity_log(
        "CSV_EXPORT",
        actor="admin",
        details=f"Exported {len(registrations)} participants for '{event.get('title')}' ({filename})",
    )

    byte_buf = io.BytesIO(text_buf.getvalue().encode("utf-8-sig"))
    byte_buf.seek(0)
    return byte_buf, filename


__all__ = [
    "active_backend_name",
    "using_mongodb",
    "append_activity_log",
    "read_activity_log",
    "append_contact_inquiry",
    "get_categories",
    "save_categories",
    "add_category_record",
    "delete_category_record",
    "get_all_students",
    "find_student_by_identifier",
    "create_student_record",
    "get_all_events",
    "get_event_by_id",
    "create_event_record",
    "update_event_record",
    "toggle_event_registration_status",
    "delete_event_record",
    "get_all_registrations",
    "register_student_for_event_atomic",
    "cancel_registration_atomic",
    "build_participants_csv_bytes",
    "cleanup_expired_otps",
    "get_latest_active_otp",
    "get_otp_record_by_id",
    "invalidate_previous_otps",
    "create_otp_record",
    "invalidate_otp_record",
    "increment_otp_failed_attempts",
    "mark_otp_verified_atomic",
    "check_and_increment_rate_limit",
]
