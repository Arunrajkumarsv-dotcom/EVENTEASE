"""MongoDB Atlas data-access layer for EventEase.

Handles all CRUD operations, ObjectId relationships, atomic seat locking,
activity logging, contact inquiries, and in-memory CSV exports.
"""

import csv
from datetime import datetime, timedelta, timezone
import io
import re
import uuid

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from config import Config
from utils.db import get_db


def _serialize_doc(doc: dict | None, strip_fields: tuple[str, ...] = ()) -> dict | None:
    """Convert MongoDB ObjectIds into JSON-safe strings for templates and jsonify()."""
    if doc is None:
        return None
    clean = {}
    for key, val in doc.items():
        if key in strip_fields:
            continue
        if isinstance(val, ObjectId):
            if key == "_id":
                clean["mongo_id"] = str(val)
            else:
                clean[key] = str(val)
        elif isinstance(val, datetime):
            clean[key] = val.strftime("%Y-%m-%d %H:%M:%S")
        else:
            clean[key] = val
    return clean


# ---------------------------------------------------------------------------
# Activity Logs & Contact Inquiries
# ---------------------------------------------------------------------------

def append_activity_log(action: str, actor: str = "system", details: str = "") -> None:
    """Persist an audit log entry in MongoDB activity_logs collection."""
    now = datetime.now(timezone.utc)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    safe_details = str(details).replace("\n", " ").strip()
    formatted = f"[{timestamp}] [{actor}] [{action}] {safe_details}"
    try:
        db = get_db()
        db.activity_logs.insert_one({
            "timestamp": timestamp,
            "actor": actor,
            "action": action,
            "details": safe_details,
            "formatted": formatted,
            "created_at": now,
        })
    except PyMongoError:
        pass


def read_activity_log(limit: int = 50) -> list[str]:
    """Return recent formatted audit log strings ordered newest-first."""
    try:
        db = get_db()
        cursor = db.activity_logs.find({}, {"formatted": 1, "_id": 0}).sort("created_at", DESCENDING).limit(limit)
        return [doc["formatted"] for doc in cursor if doc.get("formatted")]
    except PyMongoError:
        return []


def append_contact_inquiry(name: str, email: str, subject: str, message: str) -> None:
    """Store a contact inquiry in MongoDB contact_inquiries and log the action."""
    db = get_db()
    db.contact_inquiries.insert_one({
        "name": name,
        "email": email,
        "subject": subject,
        "message": message.strip(),
        "created_at": datetime.now(timezone.utc),
    })
    append_activity_log("CONTACT_INQUIRY", actor=email, details=f"Subject: {subject}")


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

def get_categories() -> list[str]:
    """Load ordered event categories from MongoDB categories collection."""
    db = get_db()
    docs = list(db.categories.find({}, {"name": 1, "_id": 0}).sort([("order", ASCENDING), ("name", ASCENDING)]))
    if not docs:
        save_categories(Config.DEFAULT_CATEGORIES)
        return list(Config.DEFAULT_CATEGORIES)
    return [d["name"] for d in docs if d.get("name")]


def save_categories(categories: list[str]) -> list[str]:
    """Synchronize category list into MongoDB categories collection."""
    db = get_db()
    seen = set()
    ordered = []
    for cat in categories:
        clean = (cat or "").strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            ordered.append(clean)

    db.categories.delete_many({})
    if ordered:
        db.categories.insert_many([
            {
                "name": name,
                "name_lower": name.lower(),
                "order": idx,
                "created_at": datetime.now(timezone.utc),
            }
            for idx, name in enumerate(ordered)
        ])
    return ordered


def add_category_record(category_name: str) -> tuple[bool, str]:
    """Insert a new category into MongoDB categories collection."""
    clean = (category_name or "").strip()
    db = get_db()
    next_order = db.categories.count_documents({})
    try:
        db.categories.insert_one({
            "name": clean,
            "name_lower": clean.lower(),
            "order": next_order,
            "created_at": datetime.now(timezone.utc),
        })
        append_activity_log("CATEGORY_ADD", actor="admin", details=f"Added category '{clean}'.")
        return True, f"Category '{clean}' added."
    except DuplicateKeyError:
        return False, f"Category '{clean}' already exists."


def delete_category_record(category_name: str) -> tuple[bool, str]:
    """Delete an unused category from MongoDB categories collection."""
    clean = (category_name or "").strip()
    db = get_db()
    in_use = db.events.count_documents({"category": {"$regex": f"^{re.escape(clean)}$", "$options": "i"}}) > 0
    if in_use:
        return False, f"Cannot delete category '{clean}' while events still belong to it."
    res = db.categories.delete_one({"name_lower": clean.lower()})
    if res.deleted_count:
        append_activity_log("CATEGORY_DELETE", actor="admin", details=f"Deleted category '{clean}'.")
        return True, f"Category '{clean}' removed."
    return False, f"Category '{clean}' not found."


# ---------------------------------------------------------------------------
# Students
# ---------------------------------------------------------------------------

_PASSWORD_HASH_KEYS = ("password_hash", "passwordHash", "hashed_password", "password")


def _normalize_student_doc(doc: dict | None, include_password_hash: bool = False) -> dict | None:
    """Serialize a MongoDB student document with safe fallback for legacy field names."""
    if doc is None:
        return None
    strip = () if include_password_hash else _PASSWORD_HASH_KEYS
    clean = _serialize_doc(doc, strip_fields=strip)
    if clean is None:
        return None

    raw_sid = clean.get("student_id") or clean.get("studentId") or clean.get("id") or ""
    raw_email = clean.get("email") or clean.get("college_email") or clean.get("email_address") or ""
    raw_name = clean.get("full_name") or clean.get("name") or clean.get("student_name") or ""

    clean["student_id"] = str(raw_sid).strip().upper()
    clean["email"] = str(raw_email).strip().lower()
    clean["full_name"] = str(raw_name).strip()

    if include_password_hash and not clean.get("password_hash"):
        for candidate_key in ("passwordHash", "hashed_password", "password"):
            candidate_val = clean.get(candidate_key)
            if isinstance(candidate_val, str) and candidate_val.startswith(("scrypt:", "pbkdf2:", "$2a$", "$2b$", "$2y$")):
                clean["password_hash"] = candidate_val
                break
    return clean


def get_all_students(include_password_hash: bool = False) -> list[dict]:
    """Load all student documents from MongoDB students collection."""
    db = get_db()
    docs = db.students.find({}).sort("student_id", ASCENDING)
    return [_normalize_student_doc(doc, include_password_hash=include_password_hash) for doc in docs]


def find_student_by_identifier(identifier: str, include_password_hash: bool = True) -> dict | None:
    """Look up a single student by student_id or email (case-insensitive & trimmed)."""
    ident = (identifier or "").strip()
    if not ident:
        return None
    db = get_db()
    doc = db.students.find_one({
        "$or": [
            {"email": ident.lower()},
            {"student_id": ident.upper()},
        ]
    })
    if doc is None:
        # Fallback for legacy/migrated documents stored with mixed casing, whitespace, or alternate field names
        ci_pattern = {"$regex": f"^\\s*{re.escape(ident)}\\s*$", "$options": "i"}
        doc = db.students.find_one({
            "$or": [
                {"email": ci_pattern},
                {"college_email": ci_pattern},
                {"email_address": ci_pattern},
                {"student_id": ci_pattern},
                {"studentId": ci_pattern},
            ]
        })
    return _normalize_student_doc(doc, include_password_hash=include_password_hash)


def create_student_record(student_data: dict) -> tuple[bool, str, dict | None]:
    """Insert a new student into MongoDB while enforcing unique student_id and email."""
    db = get_db()
    clean_sid = student_data["student_id"].strip().upper()
    clean_email = student_data["email"].strip().lower()
    payload = {
        **student_data,
        "student_id": clean_sid,
        "email": clean_email,
    }

    email_ci = {"$regex": f"^\\s*{re.escape(clean_email)}\\s*$", "$options": "i"}
    sid_ci = {"$regex": f"^\\s*{re.escape(clean_sid)}\\s*$", "$options": "i"}
    existing = db.students.find_one({
        "$or": [
            {"email": clean_email},
            {"student_id": clean_sid},
            {"email": email_ci},
            {"college_email": email_ci},
            {"email_address": email_ci},
            {"student_id": sid_ci},
            {"studentId": sid_ci},
        ]
    })
    if existing:
        existing_norm = _normalize_student_doc(existing, include_password_hash=False)
        if existing_norm and existing_norm.get("email") == clean_email:
            return False, "An account with this college email already exists.", None
        return False, "An account with this Student ID already exists.", None

    try:
        res = db.students.insert_one(payload)
        payload["_id"] = res.inserted_id
        append_activity_log(
            "STUDENT_SIGNUP",
            actor=payload["student_id"],
            details=f"Registered new student account: {payload['full_name']} ({payload['email']})",
        )
        return True, "Account created successfully!", _normalize_student_doc(payload, include_password_hash=False)
    except DuplicateKeyError:
        return False, "An account with this email or Student ID already exists.", None


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

def get_all_events() -> list[dict]:
    """Load all event documents from MongoDB events collection."""
    db = get_db()
    docs = db.events.find({}).sort("date", ASCENDING)
    return [_serialize_doc(doc) for doc in docs]


def get_event_by_id(event_id: str) -> dict | None:
    """Retrieve a single event from MongoDB by its public string ID (e.g. EVT-101)."""
    db = get_db()
    doc = db.events.find_one({"id": str(event_id)})
    return _serialize_doc(doc)


def create_event_record(event_payload: dict) -> dict:
    """Generate next sequential EVT-XXX id and insert event into MongoDB."""
    db = get_db()
    existing_ids = [doc.get("id", "") for doc in db.events.find({}, {"id": 1, "_id": 0})]
    nums = [int(eid[4:]) for eid in existing_ids if isinstance(eid, str) and eid.startswith("EVT-") and eid[4:].isdigit()]
    next_num = (max(nums) + 1) if nums else 101
    new_id = f"EVT-{next_num}"

    doc = {
        **event_payload,
        "id": new_id,
    }
    res = db.events.insert_one(doc)
    doc["_id"] = res.inserted_id
    append_activity_log(
        "EVENT_CREATE",
        actor="admin",
        details=f"Created event '{doc['title']}' ({new_id}) with capacity {doc['capacity']}.",
    )
    return _serialize_doc(doc)


def update_event_record(event_id: str, updates: dict) -> tuple[bool, str, dict | None]:
    """Update an existing event in MongoDB and keep linked registration snapshots synchronized."""
    db = get_db()
    existing = db.events.find_one({"id": str(event_id)})
    if existing is None:
        return False, "Event not found.", None

    confirmed_count = db.registrations.count_documents({"event_id": str(event_id), "status": "Confirmed"})
    new_capacity = int(updates["capacity"])
    if new_capacity < confirmed_count:
        return (
            False,
            f"Cannot reduce capacity to {new_capacity} because {confirmed_count} students are already confirmed.",
            None,
        )

    merged_updates = {
        **updates,
        "capacity": new_capacity,
        "registered_count": confirmed_count,
        "available_seats": max(0, new_capacity - confirmed_count),
    }

    updated_doc = db.events.find_one_and_update(
        {"id": str(event_id)},
        {"$set": merged_updates},
        return_document=ReturnDocument.AFTER,
    )

    db.registrations.update_many(
        {"event_id": str(event_id)},
        {
            "$set": {
                "event_title": updated_doc["title"],
                "event_category": updated_doc["category"],
                "event_date": updated_doc["date"],
                "event_time": updated_doc["time"],
                "event_venue": updated_doc["venue"],
                "event_image": updated_doc["image"],
            }
        },
    )

    append_activity_log(
        "EVENT_UPDATE",
        actor="admin",
        details=f"Updated event '{updated_doc['title']}' ({event_id}), capacity={new_capacity}.",
    )
    return True, f"Event '{updated_doc['title']}' updated successfully.", _serialize_doc(updated_doc)


def toggle_event_registration_status(event_id: str) -> tuple[bool, str, bool | None]:
    """Toggle registration_open boolean for an event in MongoDB."""
    db = get_db()
    existing = db.events.find_one({"id": str(event_id)})
    if existing is None:
        return False, "Event not found.", None

    new_state = not bool(existing.get("registration_open", True))
    db.events.update_one({"id": str(event_id)}, {"$set": {"registration_open": new_state}})
    state_label = "OPENED" if new_state else "CLOSED"
    append_activity_log(
        "EVENT_TOGGLE_REG",
        actor="admin",
        details=f"{state_label} registration for '{existing['title']}' ({event_id}).",
    )
    return True, f"Registration for '{existing['title']}' is now {'Open' if new_state else 'Closed'}.", new_state


def delete_event_record(event_id: str) -> tuple[bool, str]:
    """Delete an event and its linked registrations from MongoDB."""
    db = get_db()
    deleted_event = db.events.find_one_and_delete({"id": str(event_id)})
    if deleted_event is None:
        return False, "Event not found."

    reg_res = db.registrations.delete_many({"event_id": str(event_id)})
    append_activity_log(
        "EVENT_DELETE",
        actor="admin",
        details=f"Deleted event '{deleted_event.get('title')}' ({event_id}) and {reg_res.deleted_count} linked registrations.",
    )
    return True, f"Deleted event '{deleted_event.get('title')}' successfully."


# ---------------------------------------------------------------------------
# Registrations (Atomic Overbooking Prevention + ObjectId Relationships)
# ---------------------------------------------------------------------------

def get_all_registrations() -> list[dict]:
    """Load all registration records from MongoDB ordered chronologically."""
    db = get_db()
    docs = db.registrations.find({}).sort("registered_at", ASCENDING)
    return [_serialize_doc(doc) for doc in docs]


def register_student_for_event_atomic(student: dict, event_id: str) -> tuple[bool, str, dict | None]:
    """Atomically book one seat in MongoDB using conditional $inc + unique partial index."""
    db = get_db()
    student_id = student["student_id"].upper()

    # Resolve ObjectId for student relationship
    student_doc = db.students.find_one({"student_id": student_id}, {"_id": 1})
    if student_doc is None:
        return False, "Student profile not found.", None

    event_doc = db.events.find_one({"id": str(event_id)})
    if event_doc is None:
        return False, "The requested event could not be found.", None

    if not event_doc.get("registration_open", True):
        return False, "Registration for this event is currently closed by the administrator.", None

    today_str = datetime.now().strftime("%Y-%m-%d")
    deadline_str = event_doc.get("registration_deadline", "")
    if deadline_str and deadline_str < today_str:
        return False, "The registration deadline for this event has already passed.", None

    event_date_str = event_doc.get("date", "")
    if event_date_str and event_date_str < today_str:
        return False, "This event has already taken place.", None

    # Fast pre-check for existing confirmed registration
    existing_reg = db.registrations.find_one({
        "event_id": str(event_id),
        "student_id": student_id,
        "status": "Confirmed",
    })
    if existing_reg is not None:
        return False, "You are already registered for this event.", None

    # Atomic conditional seat decrement (prevents race-condition overbooking)
    updated_event = db.events.find_one_and_update(
        {
            "id": str(event_id),
            "registration_open": True,
            "available_seats": {"$gt": 0},
        },
        {
            "$inc": {"registered_count": 1, "available_seats": -1},
        },
        return_document=ReturnDocument.AFTER,
    )
    if updated_event is None:
        return False, "Sorry, all seats for this event are currently full.", None

    reg_id = f"REG-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"
    while db.registrations.count_documents({"registration_id": reg_id}) > 0:
        reg_id = f"REG-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"

    new_reg_doc = {
        "registration_id": reg_id,
        "event_oid": updated_event["_id"],
        "student_oid": student_doc["_id"],
        "event_id": updated_event["id"],
        "event_title": updated_event["title"],
        "event_category": updated_event["category"],
        "event_date": updated_event["date"],
        "event_time": updated_event.get("time", ""),
        "event_venue": updated_event.get("venue", ""),
        "event_image": updated_event.get("image", ""),
        "student_id": student_id,
        "student_name": student["full_name"],
        "student_email": student["email"],
        "department": student.get("department", ""),
        "year": student.get("year", ""),
        "phone": student.get("phone", ""),
        "registered_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "Confirmed",
    }

    try:
        res = db.registrations.insert_one(new_reg_doc)
        new_reg_doc["_id"] = res.inserted_id
    except DuplicateKeyError:
        # Roll back atomic seat decrement if concurrent duplicate request collided
        db.events.update_one(
            {"_id": updated_event["_id"]},
            {"$inc": {"registered_count": -1, "available_seats": 1}},
        )
        return False, "You are already registered for this event.", None

    append_activity_log(
        "EVENT_REGISTER",
        actor=student_id,
        details=f"Registered for '{updated_event['title']}' ({reg_id}). Remaining seats: {updated_event['available_seats']}",
    )
    return True, f"Successfully registered! Your Registration ID is {reg_id}.", _serialize_doc(new_reg_doc)


def cancel_registration_atomic(
    registration_id: str,
    student_id: str | None = None,
    is_admin: bool = False,
) -> tuple[bool, str]:
    """Atomically cancel a Confirmed registration and restore 1 available seat."""
    db = get_db()
    existing = db.registrations.find_one({"registration_id": registration_id})
    if existing is None:
        return False, "Registration record not found."

    if not is_admin and student_id and str(existing.get("student_id", "")).upper() != str(student_id).upper():
        return False, "You are not authorized to cancel this registration."

    if existing.get("status") == "Cancelled":
        return False, "This registration is already cancelled."

    # Atomic status transition ensures seat is restored at most once
    cancelled_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    query = {"registration_id": registration_id, "status": "Confirmed"}
    if not is_admin and student_id:
        query["student_id"] = str(student_id).upper()

    prev_doc = db.registrations.find_one_and_update(
        query,
        {"$set": {"status": "Cancelled", "cancelled_at": cancelled_at}},
        return_document=ReturnDocument.BEFORE,
    )
    if prev_doc is None:
        return False, "This registration is already cancelled."

    # Restore seat accurately without exceeding capacity
    event_id = prev_doc.get("event_id")
    confirmed_count = db.registrations.count_documents({"event_id": event_id, "status": "Confirmed"})
    ev = db.events.find_one({"id": event_id})
    if ev is not None:
        cap = int(ev.get("capacity", 0))
        db.events.update_one(
            {"_id": ev["_id"]},
            {
                "$set": {
                    "registered_count": confirmed_count,
                    "available_seats": max(0, cap - confirmed_count),
                }
            },
        )

    actor = "admin" if is_admin else (student_id or "student")
    append_activity_log(
        "REGISTRATION_CANCEL",
        actor=actor,
        details=f"Cancelled registration {registration_id} for event '{prev_doc.get('event_title')}'",
    )
    return True, f"Registration {registration_id} has been cancelled and the seat was released."


# ---------------------------------------------------------------------------
# Serverless-Safe In-Memory CSV Export
# ---------------------------------------------------------------------------

def build_participants_csv_bytes(event: dict, registrations: list[dict]) -> tuple[io.BytesIO, str]:
    """Generate participant CSV in memory using csv.writer + csv.DictWriter (Vercel-safe)."""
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


# ---------------------------------------------------------------------------
# OTP Records & Rate Limits (Serverless-Safe MongoDB Persistence)
# ---------------------------------------------------------------------------

def cleanup_expired_otps() -> None:
    """Remove expired or stale verified OTP records safely."""
    db = get_db()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
    db.otp_records.delete_many({"expires_at_dt": {"$lt": cutoff}})


def get_latest_active_otp(email: str, purpose: str) -> dict | None:
    """Fetch the most recent non-invalidated, unverified OTP record for (email, purpose)."""
    db = get_db()
    doc = db.otp_records.find_one(
        {
            "email": email.strip().lower(),
            "purpose": purpose,
            "verified": False,
            "invalidated": False,
        },
        sort=[("created_at_dt", DESCENDING)],
    )
    return _serialize_doc(doc)


def get_otp_record_by_id(otp_id: str) -> dict | None:
    """Fetch an OTP record by its public otp_id."""
    db = get_db()
    doc = db.otp_records.find_one({"otp_id": str(otp_id)})
    return _serialize_doc(doc)


def invalidate_previous_otps(email: str, purpose: str) -> None:
    """Mark all prior unverified OTPs for (email, purpose) as invalidated."""
    db = get_db()
    db.otp_records.update_many(
        {"email": email.strip().lower(), "purpose": purpose, "verified": False, "invalidated": False},
        {"$set": {"invalidated": True}},
    )


def create_otp_record(record: dict) -> dict:
    """Insert a hashed OTP record into MongoDB otp_records."""
    db = get_db()
    now_dt = datetime.now(timezone.utc)
    expires_dt = datetime.fromisoformat(record["expires_at"])
    doc = {
        **record,
        "created_at_dt": now_dt,
        "expires_at_dt": expires_dt,
    }
    res = db.otp_records.insert_one(doc)
    doc["_id"] = res.inserted_id
    return _serialize_doc(doc)


def invalidate_otp_record(otp_id: str) -> None:
    """Invalidate a single OTP record by otp_id."""
    db = get_db()
    db.otp_records.update_one({"otp_id": str(otp_id)}, {"$set": {"invalidated": True}})


def increment_otp_failed_attempts(otp_id: str, max_attempts: int = 5) -> dict | None:
    """Atomically increment failed_attempts and invalidate if max_attempts reached."""
    db = get_db()
    updated = db.otp_records.find_one_and_update(
        {"otp_id": str(otp_id), "verified": False, "invalidated": False},
        {"$inc": {"failed_attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        return None
    if int(updated.get("failed_attempts", 0)) >= max_attempts:
        updated = db.otp_records.find_one_and_update(
            {"otp_id": str(otp_id)},
            {"$set": {"invalidated": True}},
            return_document=ReturnDocument.AFTER,
        )
    return _serialize_doc(updated)


def mark_otp_verified_atomic(otp_id: str) -> dict | None:
    """Atomically transition verified False->True to prevent replay attacks."""
    db = get_db()
    prev = db.otp_records.find_one_and_update(
        {"otp_id": str(otp_id), "verified": False, "invalidated": False},
        {"$set": {"verified": True, "verified_at": datetime.now(timezone.utc).isoformat()}},
        return_document=ReturnDocument.BEFORE,
    )
    return _serialize_doc(prev)


def check_and_increment_rate_limit(bucket_key: str, max_hits: int, window_seconds: int) -> tuple[bool, int]:
    """Serverless-safe fixed-window rate limiter stored in MongoDB rate_limits."""
    db = get_db()
    now_ts = int(datetime.now(timezone.utc).timestamp())
    doc = db.rate_limits.find_one({"bucket_key": bucket_key})

    if doc is None or int(doc.get("reset_at", 0)) <= now_ts:
        reset_at = now_ts + window_seconds
        db.rate_limits.update_one(
            {"bucket_key": bucket_key},
            {"$set": {"count": 1, "reset_at": reset_at}},
            upsert=True,
        )
        return True, 0

    if int(doc.get("count", 0)) >= max_hits:
        retry_after = max(1, int(doc["reset_at"]) - now_ts)
        return False, retry_after

    db.rate_limits.update_one({"bucket_key": bucket_key}, {"$inc": {"count": 1}})
    return True, 0
