"""Reusable MongoDB Atlas connection manager and index initializer for EventEase."""

import threading
import certifi
from flask import current_app, has_app_context
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database

from config import Config

_CLIENT_LOCK = threading.Lock()
_MONGO_CLIENT: MongoClient | None = None
_INDEXES_READY: set[str] = set()


def get_mongo_client() -> MongoClient:
    """Return a reusable MongoClient instance (serverless-safe connection pooling)."""
    global _MONGO_CLIENT

    if has_app_context() and current_app.config.get("MONGO_CLIENT") is not None:
        return current_app.config["MONGO_CLIENT"]

    uri = (
        current_app.config.get("MONGODB_URI")
        if has_app_context() and current_app.config.get("MONGODB_URI")
        else Config.MONGODB_URI
    )
    if not uri:
        raise RuntimeError(
            "MONGODB_URI is not configured. Set MONGODB_URI in your .env file or Vercel Environment Variables."
        )

    with _CLIENT_LOCK:
        if _MONGO_CLIENT is None:
            _MONGO_CLIENT = MongoClient(
                uri,
                tlsCAFile=certifi.where(),
                maxPoolSize=10,
                minPoolSize=0,
                serverSelectionTimeoutMS=8000,
                connectTimeoutMS=8000,
                retryWrites=True,
            )
    return _MONGO_CLIENT


def ensure_indexes(db: Database) -> None:
    """Create unique and query indexes across EventEase collections once per database."""
    db_key = f"{id(db.client)}:{db.name}"
    if db_key in _INDEXES_READY:
        return

    with _CLIENT_LOCK:
        if db_key in _INDEXES_READY:
            return

        # 1. students: unique student_id and unique email
        db.students.create_index([("student_id", ASCENDING)], unique=True, name="uniq_student_id")
        db.students.create_index([("email", ASCENDING)], unique=True, name="uniq_student_email")

        # 2. events: unique string id (e.g. EVT-101) + query indexes
        db.events.create_index([("id", ASCENDING)], unique=True, name="uniq_event_id")
        db.events.create_index([("date", ASCENDING)], name="idx_event_date")
        db.events.create_index([("category", ASCENDING)], name="idx_event_category")

        # 3. registrations: unique registration_id + partial unique index preventing duplicate Confirmed bookings
        db.registrations.create_index(
            [("registration_id", ASCENDING)],
            unique=True,
            name="uniq_registration_id",
        )
        db.registrations.create_index(
            [("event_id", ASCENDING), ("student_id", ASCENDING)],
            unique=True,
            partialFilterExpression={"status": "Confirmed"},
            name="uniq_active_event_student",
        )
        db.registrations.create_index([("event_oid", ASCENDING)], name="idx_reg_event_oid")
        db.registrations.create_index([("student_oid", ASCENDING)], name="idx_reg_student_oid")

        # 4. categories: unique case-insensitive name
        db.categories.create_index([("name_lower", ASCENDING)], unique=True, name="uniq_category_lower")

        # 5. activity_logs: chronological ordering
        db.activity_logs.create_index([("created_at", DESCENDING)], name="idx_logs_created_at")

        # 6. otp_records: secure temporary OTP verification store
        db.otp_records.create_index([("otp_id", ASCENDING)], unique=True, name="uniq_otp_id")
        db.otp_records.create_index(
            [("email", ASCENDING), ("purpose", ASCENDING), ("verified", ASCENDING), ("invalidated", ASCENDING)],
            name="idx_otp_lookup",
        )
        db.otp_records.create_index([("expires_at_dt", ASCENDING)], name="idx_otp_expires")

        # 7. rate_limits: serverless-safe rate limiting buckets
        db.rate_limits.create_index([("bucket_key", ASCENDING)], unique=True, name="uniq_rate_bucket")

        _INDEXES_READY.add(db_key)


def get_db() -> Database:
    """Resolve the active MongoDB Database and guarantee indexes exist."""
    client = get_mongo_client()
    db_name = (
        current_app.config.get("MONGODB_DATABASE")
        if has_app_context() and current_app.config.get("MONGODB_DATABASE")
        else Config.MONGODB_DATABASE
    )
    db = client[db_name]
    ensure_indexes(db)
    return db
