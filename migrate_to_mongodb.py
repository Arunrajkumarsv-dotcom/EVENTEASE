"""Backup existing JSON/TXT files and migrate EventEase data into MongoDB Atlas.

Usage:
    python migrate_to_mongodb.py

Environment variables required (or stored in .env):
    MONGODB_URI       MongoDB Atlas connection string
    MONGODB_DATABASE  Target database name (default: eventease)
"""

from datetime import datetime, timezone
import json
import os
import shutil
import sys

import certifi
from dotenv import load_dotenv
from pymongo import MongoClient

from config import Config
from utils.db import ensure_indexes


def backup_data_directory(data_dir: str, backup_root: str) -> str:
    """Create a timestamped non-destructive backup of all original JSON/TXT files."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = os.path.join(backup_root, f"json_backup_{timestamp}")
    os.makedirs(backup_dir, exist_ok=True)

    if os.path.isdir(data_dir):
        for name in os.listdir(data_dir):
            src = os.path.join(data_dir, name)
            dst = os.path.join(backup_dir, name)
            if os.path.isfile(src) and not name.startswith("."):
                shutil.copy2(src, dst)

    return backup_dir


def _load_json_list(filepath: str) -> list[dict]:
    if not os.path.exists(filepath):
        return []
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
        if not isinstance(data, list):
            raise ValueError(f"Expected JSON list in {filepath}")
        return data


def _load_text_lines(filepath: str) -> list[str]:
    if not os.path.exists(filepath):
        return []
    with open(filepath, "r", encoding="utf-8") as f:
        return [line.strip() for line in f.read().splitlines() if line.strip()]


def run_migration(
    client: MongoClient | None = None,
    db_name: str | None = None,
    data_dir: str | None = None,
    backup_root: str | None = None,
) -> dict:
    """Execute backup, validation, idempotent MongoDB import, and verification."""
    load_dotenv()

    data_dir = data_dir or Config.DATA_DIR
    backup_root = backup_root or os.path.join(Config.BASE_DIR, "backups")
    db_name = db_name or os.environ.get("MONGODB_DATABASE", Config.MONGODB_DATABASE)

    if client is None:
        uri = os.environ.get("MONGODB_URI", "").strip()
        if not uri:
            raise RuntimeError("MONGODB_URI is not set. Configure it in .env or environment variables.")
        client = MongoClient(uri, tlsCAFile=certifi.where(), serverSelectionTimeoutMS=10000, retryWrites=True)

    # 1. Backup original JSON/TXT files (never modify or delete originals)
    backup_dir = backup_data_directory(data_dir, backup_root)

    # 2. Load & validate source records
    students = _load_json_list(os.path.join(data_dir, "students.json"))
    events = _load_json_list(os.path.join(data_dir, "events.json"))
    registrations = _load_json_list(os.path.join(data_dir, "registrations.json"))
    categories = _load_text_lines(os.path.join(data_dir, "categories.txt")) or list(Config.DEFAULT_CATEGORIES)
    activity_lines = _load_text_lines(os.path.join(data_dir, "activity_log.txt"))
    contact_lines = [
        line for line in _load_text_lines(os.path.join(data_dir, "contact_messages.txt"))
        if not line.startswith("#")
    ]

    for stu in students:
        if not stu.get("student_id") or not stu.get("email"):
            raise ValueError(f"Invalid student record missing student_id/email: {stu}")
    for ev in events:
        if not ev.get("id") or not ev.get("title"):
            raise ValueError(f"Invalid event record missing id/title: {ev}")
    for reg in registrations:
        if not reg.get("registration_id") or not reg.get("event_id") or not reg.get("student_id"):
            raise ValueError(f"Invalid registration record missing required IDs: {reg}")

    # 3. Connect & ensure unique indexes
    db = client[db_name]
    ensure_indexes(db)

    summary = {
        "backup_dir": backup_dir,
        "database": db_name,
        "categories_imported": 0,
        "students_imported": 0,
        "events_imported": 0,
        "registrations_imported": 0,
        "logs_imported": 0,
        "contacts_imported": 0,
    }

    # 4. Import Categories (idempotent upsert by name_lower)
    for idx, cat in enumerate(categories):
        res = db.categories.update_one(
            {"name_lower": cat.lower()},
            {
                "$setOnInsert": {
                    "name": cat,
                    "name_lower": cat.lower(),
                    "order": idx,
                    "created_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )
        if res.upserted_id is not None:
            summary["categories_imported"] += 1

    # 5. Import Students (idempotent upsert by student_id)
    student_oid_map = {}
    for stu in students:
        sid = str(stu["student_id"]).strip().upper()
        email = str(stu["email"]).strip().lower()
        doc = {**stu, "student_id": sid, "email": email}
        doc.pop("_id", None)
        res = db.students.update_one(
            {"student_id": sid},
            {"$setOnInsert": doc},
            upsert=True,
        )
        if res.upserted_id is not None:
            summary["students_imported"] += 1
        stored = db.students.find_one({"student_id": sid}, {"_id": 1})
        if stored:
            student_oid_map[sid] = stored["_id"]

    # 6. Import Events (idempotent upsert by id)
    event_oid_map = {}
    for ev in events:
        eid = str(ev["id"]).strip()
        doc = {**ev, "id": eid}
        doc.pop("_id", None)
        res = db.events.update_one(
            {"id": eid},
            {"$setOnInsert": doc},
            upsert=True,
        )
        if res.upserted_id is not None:
            summary["events_imported"] += 1
        stored = db.events.find_one({"id": eid}, {"_id": 1})
        if stored:
            event_oid_map[eid] = stored["_id"]

    # 7. Import Registrations with ObjectId relationships (idempotent upsert by registration_id)
    for reg in registrations:
        rid = str(reg["registration_id"]).strip()
        eid = str(reg["event_id"]).strip()
        sid = str(reg["student_id"]).strip().upper()
        doc = {
            **reg,
            "registration_id": rid,
            "event_id": eid,
            "student_id": sid,
            "event_oid": event_oid_map.get(eid),
            "student_oid": student_oid_map.get(sid),
        }
        doc.pop("_id", None)
        res = db.registrations.update_one(
            {"registration_id": rid},
            {"$setOnInsert": doc},
            upsert=True,
        )
        if res.upserted_id is not None:
            summary["registrations_imported"] += 1

    # 8. Import Activity Logs (idempotent by formatted string)
    for line in activity_lines:
        res = db.activity_logs.update_one(
            {"formatted": line},
            {
                "$setOnInsert": {
                    "timestamp": line[1:20] if line.startswith("[") and len(line) > 20 else datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "actor": "migrated",
                    "action": "MIGRATED_LOG",
                    "details": line,
                    "formatted": line,
                    "created_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )
        if res.upserted_id is not None:
            summary["logs_imported"] += 1

    # 9. Import Contact Inquiries (idempotent by raw line)
    for line in contact_lines:
        res = db.contact_inquiries.update_one(
            {"raw_entry": line},
            {
                "$setOnInsert": {
                    "raw_entry": line,
                    "created_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )
        if res.upserted_id is not None:
            summary["contacts_imported"] += 1

    # 10. Verify collection totals
    summary["verified_counts"] = {
        "categories": db.categories.count_documents({}),
        "students": db.students.count_documents({}),
        "events": db.events.count_documents({}),
        "registrations": db.registrations.count_documents({}),
        "activity_logs": db.activity_logs.count_documents({}),
    }
    return summary


if __name__ == "__main__":
    try:
        report = run_migration()
        print("EventEase MongoDB Migration Complete")
        print(json.dumps(report, indent=2, default=str))
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        sys.exit(1)
