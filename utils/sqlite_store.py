"""SQLite relational storage backend for EventEase (zero-config persistent local DB).

Provides ACID transactions, foreign-key relationships, partial unique indexes
to prevent duplicate bookings, and atomic seat updates to prevent overbooking.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
import re
import sqlite3
import uuid

from flask import current_app, has_app_context

from config import Config


def get_sqlite_path() -> str:
    """Resolve the SQLite database file path (uses /tmp on read-only serverless runtimes)."""
    if has_app_context() and current_app.config.get("SQLITE_DB_PATH"):
        return current_app.config["SQLITE_DB_PATH"]
    if os.environ.get("VERCEL"):
        return "/tmp/eventease.db"
    return os.path.join(Config.DATA_DIR, "eventease.db")


@contextmanager
def get_conn():
    """Open a configured SQLite connection with foreign keys and WAL/busy timeout."""
    db_path = get_sqlite_path()
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    try:
        yield conn
    finally:
        conn.close()


def ensure_schema() -> None:
    """Create relational tables and unique indexes if they do not exist."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_lower TEXT NOT NULL UNIQUE,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                department TEXT NOT NULL,
                year TEXT NOT NULL,
                phone TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS events (
                pk INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                tagline TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL,
                event_type TEXT NOT NULL DEFAULT 'Event',
                date TEXT NOT NULL,
                time TEXT NOT NULL DEFAULT '',
                venue TEXT NOT NULL DEFAULT '',
                organizer TEXT NOT NULL DEFAULT '',
                organizer_email TEXT NOT NULL DEFAULT '',
                registration_deadline TEXT NOT NULL DEFAULT '',
                capacity INTEGER NOT NULL,
                registered_count INTEGER NOT NULL DEFAULT 0,
                available_seats INTEGER NOT NULL,
                registration_open INTEGER NOT NULL DEFAULT 1,
                featured INTEGER NOT NULL DEFAULT 0,
                image TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                eligibility TEXT NOT NULL DEFAULT '',
                rules_json TEXT NOT NULL DEFAULT '[]',
                prizes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS registrations (
                pk INTEGER PRIMARY KEY AUTOINCREMENT,
                registration_id TEXT NOT NULL UNIQUE,
                event_id TEXT NOT NULL,
                student_id TEXT NOT NULL,
                event_title TEXT NOT NULL DEFAULT '',
                event_category TEXT NOT NULL DEFAULT '',
                event_date TEXT NOT NULL DEFAULT '',
                event_time TEXT NOT NULL DEFAULT '',
                event_venue TEXT NOT NULL DEFAULT '',
                event_image TEXT NOT NULL DEFAULT '',
                student_name TEXT NOT NULL DEFAULT '',
                student_email TEXT NOT NULL DEFAULT '',
                department TEXT NOT NULL DEFAULT '',
                year TEXT NOT NULL DEFAULT '',
                phone TEXT NOT NULL DEFAULT '',
                registered_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'Confirmed',
                cancelled_at TEXT,
                FOREIGN KEY (event_id) REFERENCES events(id) ON DELETE CASCADE,
                FOREIGN KEY (student_id) REFERENCES students(student_id) ON DELETE CASCADE
            );

            CREATE UNIQUE INDEX IF NOT EXISTS uniq_active_reg
            ON registrations(event_id, student_id)
            WHERE status = 'Confirmed';

            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                details TEXT NOT NULL,
                formatted TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS contact_inquiries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS otp_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                otp_id TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL,
                otp_hash TEXT NOT NULL,
                purpose TEXT NOT NULL,
                student_id TEXT NOT NULL DEFAULT '',
                pending_payload_json TEXT NOT NULL DEFAULT '{}',
                expires_at TEXT NOT NULL,
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                last_sent_at TEXT NOT NULL,
                verified INTEGER NOT NULL DEFAULT 0,
                invalidated INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                verified_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_otp_lookup
            ON otp_records(email, purpose, verified, invalidated);

            CREATE TABLE IF NOT EXISTS rate_limits (
                bucket_key TEXT PRIMARY KEY,
                hit_count INTEGER NOT NULL DEFAULT 0,
                reset_at INTEGER NOT NULL
            );
            """
        )


def _row_to_event(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    try:
        d["rules"] = json.loads(d.pop("rules_json", "[]"))
    except (ValueError, TypeError):
        d["rules"] = []
    d["registration_open"] = bool(d.get("registration_open", 1))
    d["featured"] = bool(d.get("featured", 0))
    d.pop("pk", None)
    return d


def _row_to_student(row: sqlite3.Row | None, include_password_hash: bool = False) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d.pop("id", None)
    if not include_password_hash:
        d.pop("password_hash", None)
    return d


def _row_to_reg(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d.pop("pk", None)
    return d


def append_activity_log(action: str, actor: str = "system", details: str = "") -> None:
    ensure_schema()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    safe_details = str(details).replace("\n", " ").strip()
    formatted = f"[{timestamp}] [{actor}] [{action}] {safe_details}"
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO activity_logs (timestamp, actor, action, details, formatted) VALUES (?, ?, ?, ?, ?)",
            (timestamp, actor, action, safe_details, formatted),
        )


def read_activity_log(limit: int = 50) -> list[str]:
    ensure_schema()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT formatted FROM activity_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [r["formatted"] for r in rows]


def append_contact_inquiry(name: str, email: str, subject: str, message: str) -> None:
    ensure_schema()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO contact_inquiries (name, email, subject, message, created_at) VALUES (?, ?, ?, ?, ?)",
            (name, email, subject, message.strip(), now),
        )
    append_activity_log("CONTACT_INQUIRY", actor=email, details=f"Subject: {subject}")


def get_categories() -> list[str]:
    ensure_schema()
    with get_conn() as conn:
        rows = conn.execute("SELECT name FROM categories ORDER BY sort_order ASC, name ASC").fetchall()
        if not rows:
            save_categories(Config.DEFAULT_CATEGORIES)
            return list(Config.DEFAULT_CATEGORIES)
        return [r["name"] for r in rows]


def save_categories(categories: list[str]) -> list[str]:
    ensure_schema()
    seen = set()
    ordered = []
    for cat in categories:
        clean = (cat or "").strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            ordered.append(clean)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM categories")
        for idx, name in enumerate(ordered):
            conn.execute(
                "INSERT INTO categories (name, name_lower, sort_order, created_at) VALUES (?, ?, ?, ?)",
                (name, name.lower(), idx, now),
            )
        conn.execute("COMMIT")
    return ordered


def add_category_record(category_name: str) -> tuple[bool, str]:
    ensure_schema()
    clean = (category_name or "").strip()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        next_order = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
        try:
            conn.execute(
                "INSERT INTO categories (name, name_lower, sort_order, created_at) VALUES (?, ?, ?, ?)",
                (clean, clean.lower(), next_order, now),
            )
        except sqlite3.IntegrityError:
            return False, f"Category '{clean}' already exists."
    append_activity_log("CATEGORY_ADD", actor="admin", details=f"Added category '{clean}'.")
    return True, f"Category '{clean}' added."


def delete_category_record(category_name: str) -> tuple[bool, str]:
    ensure_schema()
    clean = (category_name or "").strip()
    with get_conn() as conn:
        in_use = conn.execute(
            "SELECT COUNT(*) FROM events WHERE LOWER(category) = LOWER(?)",
            (clean,),
        ).fetchone()[0]
        if in_use > 0:
            return False, f"Cannot delete category '{clean}' while events still belong to it."
        cur = conn.execute("DELETE FROM categories WHERE name_lower = ?", (clean.lower(),))
        if cur.rowcount == 0:
            return False, f"Category '{clean}' not found."
    append_activity_log("CATEGORY_DELETE", actor="admin", details=f"Deleted category '{clean}'.")
    return True, f"Category '{clean}' removed."


def get_all_students(include_password_hash: bool = False) -> list[dict]:
    ensure_schema()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM students ORDER BY student_id ASC").fetchall()
        return [_row_to_student(r, include_password_hash=include_password_hash) for r in rows]


def find_student_by_identifier(identifier: str, include_password_hash: bool = True) -> dict | None:
    ensure_schema()
    ident = (identifier or "").strip()
    if not ident:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM students WHERE LOWER(TRIM(email)) = LOWER(?) OR UPPER(TRIM(student_id)) = UPPER(?)",
            (ident, ident),
        ).fetchone()
        return _row_to_student(row, include_password_hash=include_password_hash)


def create_student_record(student_data: dict) -> tuple[bool, str, dict | None]:
    ensure_schema()
    sid = student_data["student_id"].strip().upper()
    email = student_data["email"].strip().lower()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT student_id, email FROM students WHERE LOWER(TRIM(email)) = ? OR UPPER(TRIM(student_id)) = ?",
            (email, sid),
        ).fetchone()
        if existing:
            if existing["email"].strip().lower() == email:
                return False, "An account with this college email already exists.", None
            return False, "An account with this Student ID already exists.", None

        try:
            conn.execute(
                """
                INSERT INTO students (student_id, full_name, email, password_hash, department, year, phone, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    student_data["full_name"],
                    email,
                    student_data["password_hash"],
                    student_data.get("department", ""),
                    student_data.get("year", ""),
                    student_data.get("phone", ""),
                    student_data.get("created_at") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
        except sqlite3.IntegrityError:
            return False, "An account with this email or Student ID already exists.", None

    append_activity_log(
        "STUDENT_SIGNUP",
        actor=sid,
        details=f"Registered new student account: {student_data['full_name']} ({email})",
    )
    created = find_student_by_identifier(sid, include_password_hash=False)
    return True, "Account created successfully!", created


def get_all_events() -> list[dict]:
    ensure_schema()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM events ORDER BY date ASC").fetchall()
        return [_row_to_event(r) for r in rows]


def get_event_by_id(event_id: str) -> dict | None:
    ensure_schema()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (str(event_id),)).fetchone()
        return _row_to_event(row)


def create_event_record(event_payload: dict) -> dict:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute("SELECT id FROM events").fetchall()
        nums = [
            int(r["id"][4:])
            for r in rows
            if isinstance(r["id"], str) and r["id"].startswith("EVT-") and r["id"][4:].isdigit()
        ]
        next_num = (max(nums) + 1) if nums else 101
        new_id = f"EVT-{next_num}"

        conn.execute(
            """
            INSERT INTO events (
                id, title, tagline, category, event_type, date, time, venue,
                organizer, organizer_email, registration_deadline, capacity,
                registered_count, available_seats, registration_open, featured,
                image, description, eligibility, rules_json, prizes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id,
                event_payload["title"],
                event_payload.get("tagline", ""),
                event_payload["category"],
                event_payload.get("event_type", "Event"),
                event_payload["date"],
                event_payload.get("time", ""),
                event_payload.get("venue", ""),
                event_payload.get("organizer", ""),
                event_payload.get("organizer_email", ""),
                event_payload.get("registration_deadline", ""),
                int(event_payload["capacity"]),
                int(event_payload.get("registered_count", 0)),
                int(event_payload.get("available_seats", event_payload["capacity"])),
                1 if event_payload.get("registration_open", True) else 0,
                1 if event_payload.get("featured", False) else 0,
                event_payload.get("image", ""),
                event_payload.get("description", ""),
                event_payload.get("eligibility", ""),
                json.dumps(event_payload.get("rules", [])),
                event_payload.get("prizes", ""),
            ),
        )
        conn.execute("COMMIT")

    append_activity_log(
        "EVENT_CREATE",
        actor="admin",
        details=f"Created event '{event_payload['title']}' ({new_id}) with capacity {event_payload['capacity']}.",
    )
    return get_event_by_id(new_id)


def update_event_record(event_id: str, updates: dict) -> tuple[bool, str, dict | None]:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM events WHERE id = ?", (str(event_id),)).fetchone()
        if existing is None:
            conn.execute("ROLLBACK")
            return False, "Event not found.", None

        confirmed_count = conn.execute(
            "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'Confirmed'",
            (str(event_id),),
        ).fetchone()[0]
        new_capacity = int(updates["capacity"])
        if new_capacity < confirmed_count:
            conn.execute("ROLLBACK")
            return (
                False,
                f"Cannot reduce capacity to {new_capacity} because {confirmed_count} students are already confirmed.",
                None,
            )

        available_seats = max(0, new_capacity - confirmed_count)
        conn.execute(
            """
            UPDATE events SET
                title = ?, tagline = ?, category = ?, event_type = ?, date = ?, time = ?,
                venue = ?, organizer = ?, organizer_email = ?, registration_deadline = ?,
                capacity = ?, registered_count = ?, available_seats = ?,
                registration_open = ?, featured = ?, image = ?, description = ?,
                eligibility = ?, rules_json = ?, prizes = ?
            WHERE id = ?
            """,
            (
                updates["title"],
                updates.get("tagline", ""),
                updates["category"],
                updates.get("event_type", "Event"),
                updates["date"],
                updates.get("time", ""),
                updates.get("venue", ""),
                updates.get("organizer", ""),
                updates.get("organizer_email", ""),
                updates.get("registration_deadline", ""),
                new_capacity,
                confirmed_count,
                available_seats,
                1 if updates.get("registration_open", True) else 0,
                1 if updates.get("featured", False) else 0,
                updates.get("image", ""),
                updates.get("description", ""),
                updates.get("eligibility", ""),
                json.dumps(updates.get("rules", [])),
                updates.get("prizes", ""),
                str(event_id),
            ),
        )

        conn.execute(
            """
            UPDATE registrations SET
                event_title = ?, event_category = ?, event_date = ?,
                event_time = ?, event_venue = ?, event_image = ?
            WHERE event_id = ?
            """,
            (
                updates["title"],
                updates["category"],
                updates["date"],
                updates.get("time", ""),
                updates.get("venue", ""),
                updates.get("image", ""),
                str(event_id),
            ),
        )
        conn.execute("COMMIT")

    append_activity_log(
        "EVENT_UPDATE",
        actor="admin",
        details=f"Updated event '{updates['title']}' ({event_id}), capacity={new_capacity}.",
    )
    return True, f"Event '{updates['title']}' updated successfully.", get_event_by_id(event_id)


def toggle_event_registration_status(event_id: str) -> tuple[bool, str, bool | None]:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT title, registration_open FROM events WHERE id = ?", (str(event_id),)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return False, "Event not found.", None
        new_state = not bool(row["registration_open"])
        conn.execute(
            "UPDATE events SET registration_open = ? WHERE id = ?",
            (1 if new_state else 0, str(event_id)),
        )
        conn.execute("COMMIT")
        title = row["title"]

    state_label = "OPENED" if new_state else "CLOSED"
    append_activity_log("EVENT_TOGGLE_REG", actor="admin", details=f"{state_label} registration for '{title}' ({event_id}).")
    return True, f"Registration for '{title}' is now {'Open' if new_state else 'Closed'}.", new_state


def delete_event_record(event_id: str) -> tuple[bool, str]:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT title FROM events WHERE id = ?", (str(event_id),)).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return False, "Event not found."
        reg_count = conn.execute("SELECT COUNT(*) FROM registrations WHERE event_id = ?", (str(event_id),)).fetchone()[0]
        conn.execute("DELETE FROM registrations WHERE event_id = ?", (str(event_id),))
        conn.execute("DELETE FROM events WHERE id = ?", (str(event_id),))
        conn.execute("COMMIT")
        title = row["title"]

    append_activity_log(
        "EVENT_DELETE",
        actor="admin",
        details=f"Deleted event '{title}' ({event_id}) and {reg_count} linked registrations.",
    )
    return True, f"Deleted event '{title}' successfully."


def get_all_registrations() -> list[dict]:
    ensure_schema()
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM registrations ORDER BY registered_at ASC, pk ASC").fetchall()
        return [_row_to_reg(r) for r in rows]


def register_student_for_event_atomic(student: dict, event_id: str) -> tuple[bool, str, dict | None]:
    ensure_schema()
    student_id = student["student_id"].upper()
    today_str = datetime.now().strftime("%Y-%m-%d")

    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        ev = conn.execute("SELECT * FROM events WHERE id = ?", (str(event_id),)).fetchone()
        if ev is None:
            conn.execute("ROLLBACK")
            return False, "The requested event could not be found.", None

        if not bool(ev["registration_open"]):
            conn.execute("ROLLBACK")
            return False, "Registration for this event is currently closed by the administrator.", None

        if ev["registration_deadline"] and ev["registration_deadline"] < today_str:
            conn.execute("ROLLBACK")
            return False, "The registration deadline for this event has already passed.", None

        if ev["date"] and ev["date"] < today_str:
            conn.execute("ROLLBACK")
            return False, "This event has already taken place.", None

        dup = conn.execute(
            "SELECT registration_id FROM registrations WHERE event_id = ? AND student_id = ? AND status = 'Confirmed'",
            (str(event_id), student_id),
        ).fetchone()
        if dup is not None:
            conn.execute("ROLLBACK")
            return False, "You are already registered for this event.", None

        upd = conn.execute(
            """
            UPDATE events
            SET registered_count = registered_count + 1,
                available_seats = available_seats - 1
            WHERE id = ? AND registration_open = 1 AND available_seats > 0
            """,
            (str(event_id),),
        )
        if upd.rowcount == 0:
            conn.execute("ROLLBACK")
            return False, "Sorry, all seats for this event are currently full.", None

        reg_id = f"REG-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"
        while conn.execute("SELECT 1 FROM registrations WHERE registration_id = ?", (reg_id,)).fetchone():
            reg_id = f"REG-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"

        now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            conn.execute(
                """
                INSERT INTO registrations (
                    registration_id, event_id, student_id, event_title, event_category,
                    event_date, event_time, event_venue, event_image,
                    student_name, student_email, department, year, phone,
                    registered_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Confirmed')
                """,
                (
                    reg_id,
                    ev["id"],
                    student_id,
                    ev["title"],
                    ev["category"],
                    ev["date"],
                    ev["time"],
                    ev["venue"],
                    ev["image"],
                    student["full_name"],
                    student["email"],
                    student.get("department", ""),
                    student.get("year", ""),
                    student.get("phone", ""),
                    now_ts,
                ),
            )
            conn.execute("COMMIT")
        except sqlite3.IntegrityError:
            conn.execute("ROLLBACK")
            return False, "You are already registered for this event.", None

        remaining = max(0, int(ev["available_seats"]) - 1)
        new_reg = dict(
            conn.execute("SELECT * FROM registrations WHERE registration_id = ?", (reg_id,)).fetchone()
        )
        new_reg.pop("pk", None)

    append_activity_log(
        "EVENT_REGISTER",
        actor=student_id,
        details=f"Registered for '{ev['title']}' ({reg_id}). Remaining seats: {remaining}",
    )
    return True, f"Successfully registered! Your Registration ID is {reg_id}.", new_reg


def cancel_registration_atomic(
    registration_id: str,
    student_id: str | None = None,
    is_admin: bool = False,
) -> tuple[bool, str]:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM registrations WHERE registration_id = ?",
            (registration_id,),
        ).fetchone()
        if existing is None:
            conn.execute("ROLLBACK")
            return False, "Registration record not found."

        if not is_admin and student_id and existing["student_id"].upper() != str(student_id).upper():
            conn.execute("ROLLBACK")
            return False, "You are not authorized to cancel this registration."

        if existing["status"] == "Cancelled":
            conn.execute("ROLLBACK")
            return False, "This registration is already cancelled."

        cancelled_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE registrations SET status = 'Cancelled', cancelled_at = ? WHERE registration_id = ? AND status = 'Confirmed'",
            (cancelled_at, registration_id),
        )

        event_id = existing["event_id"]
        confirmed_count = conn.execute(
            "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'Confirmed'",
            (event_id,),
        ).fetchone()[0]
        ev = conn.execute("SELECT capacity FROM events WHERE id = ?", (event_id,)).fetchone()
        if ev is not None:
            cap = int(ev["capacity"])
            conn.execute(
                "UPDATE events SET registered_count = ?, available_seats = ? WHERE id = ?",
                (confirmed_count, max(0, cap - confirmed_count), event_id),
            )
        conn.execute("COMMIT")
        ev_title = existing["event_title"]

    actor = "admin" if is_admin else (student_id or "student")
    append_activity_log(
        "REGISTRATION_CANCEL",
        actor=actor,
        details=f"Cancelled registration {registration_id} for event '{ev_title}'",
    )
    return True, f"Registration {registration_id} has been cancelled and the seat was released."


def import_legacy_files_if_empty(data_dir: str | None = None) -> dict:
    """Import existing data/*.json and data/*.txt records into SQLite if database is empty."""
    ensure_schema()
    data_dir = data_dir or Config.DATA_DIR

    with get_conn() as conn:
        has_data = (
            conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] > 0
            or conn.execute("SELECT COUNT(*) FROM students").fetchone()[0] > 0
        )
        if has_data:
            return {"imported": False}

    def _load_json(name):
        p = os.path.join(data_dir, name)
        if not os.path.exists(p):
            return []
        try:
            with open(p, "r", encoding="utf-8") as f:
                val = json.load(f)
                return val if isinstance(val, list) else []
        except (OSError, ValueError):
            return []

    def _load_lines(name):
        p = os.path.join(data_dir, name)
        if not os.path.exists(p):
            return []
        with open(p, "r", encoding="utf-8") as f:
            return [line.strip() for line in f.read().splitlines() if line.strip()]

    students = _load_json("students.json")
    events = _load_json("events.json")
    registrations = _load_json("registrations.json")
    categories = _load_lines("categories.txt") or list(Config.DEFAULT_CATEGORIES)
    logs = _load_lines("activity_log.txt")

    if not students and not events:
        return {"imported": False}

    save_categories(categories)

    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for stu in students:
            conn.execute(
                """
                INSERT OR IGNORE INTO students (student_id, full_name, email, password_hash, department, year, phone, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(stu["student_id"]).upper(),
                    stu["full_name"],
                    str(stu["email"]).lower(),
                    stu["password_hash"],
                    stu.get("department", ""),
                    stu.get("year", ""),
                    stu.get("phone", ""),
                    stu.get("created_at", ""),
                ),
            )
        for ev in events:
            conn.execute(
                """
                INSERT OR IGNORE INTO events (
                    id, title, tagline, category, event_type, date, time, venue,
                    organizer, organizer_email, registration_deadline, capacity,
                    registered_count, available_seats, registration_open, featured,
                    image, description, eligibility, rules_json, prizes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(ev["id"]),
                    ev["title"],
                    ev.get("tagline", ""),
                    ev["category"],
                    ev.get("event_type", "Event"),
                    ev["date"],
                    ev.get("time", ""),
                    ev.get("venue", ""),
                    ev.get("organizer", ""),
                    ev.get("organizer_email", ""),
                    ev.get("registration_deadline", ""),
                    int(ev["capacity"]),
                    int(ev.get("registered_count", 0)),
                    int(ev.get("available_seats", ev["capacity"])),
                    1 if ev.get("registration_open", True) else 0,
                    1 if ev.get("featured", False) else 0,
                    ev.get("image", ""),
                    ev.get("description", ""),
                    ev.get("eligibility", ""),
                    json.dumps(ev.get("rules", [])),
                    ev.get("prizes", ""),
                ),
            )
        for reg in registrations:
            conn.execute(
                """
                INSERT OR IGNORE INTO registrations (
                    registration_id, event_id, student_id, event_title, event_category,
                    event_date, event_time, event_venue, event_image,
                    student_name, student_email, department, year, phone,
                    registered_at, status, cancelled_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reg["registration_id"],
                    str(reg["event_id"]),
                    str(reg["student_id"]).upper(),
                    reg.get("event_title", ""),
                    reg.get("event_category", ""),
                    reg.get("event_date", ""),
                    reg.get("event_time", ""),
                    reg.get("event_venue", ""),
                    reg.get("event_image", ""),
                    reg.get("student_name", ""),
                    reg.get("student_email", ""),
                    reg.get("department", ""),
                    reg.get("year", ""),
                    reg.get("phone", ""),
                    reg.get("registered_at", ""),
                    reg.get("status", "Confirmed"),
                    reg.get("cancelled_at"),
                ),
            )
        for line in logs:
            ts = line[1:20] if line.startswith("[") and len(line) > 20 else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "INSERT INTO activity_logs (timestamp, actor, action, details, formatted) VALUES (?, ?, ?, ?, ?)",
                (ts, "migrated", "LEGACY_IMPORT", line, line),
            )
        conn.execute("COMMIT")

    return {"imported": True, "students": len(students), "events": len(events), "registrations": len(registrations)}


# ---------------------------------------------------------------------------
# OTP Records & Rate Limits (SQLite Persistence)
# ---------------------------------------------------------------------------

def _row_to_otp(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d.pop("id", None)
    try:
        d["pending_payload"] = json.loads(d.pop("pending_payload_json", "{}"))
    except (ValueError, TypeError):
        d["pending_payload"] = {}
    d["verified"] = bool(d.get("verified", 0))
    d["invalidated"] = bool(d.get("invalidated", 0))
    return d


def cleanup_expired_otps() -> None:
    ensure_schema()
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with get_conn() as conn:
        conn.execute("DELETE FROM otp_records WHERE expires_at < ?", (cutoff,))


def get_latest_active_otp(email: str, purpose: str) -> dict | None:
    ensure_schema()
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT * FROM otp_records
            WHERE email = ? AND purpose = ? AND verified = 0 AND invalidated = 0
            ORDER BY id DESC LIMIT 1
            """,
            (email.strip().lower(), purpose),
        ).fetchone()
        return _row_to_otp(row)


def get_otp_record_by_id(otp_id: str) -> dict | None:
    ensure_schema()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM otp_records WHERE otp_id = ?", (str(otp_id),)).fetchone()
        return _row_to_otp(row)


def invalidate_previous_otps(email: str, purpose: str) -> None:
    ensure_schema()
    with get_conn() as conn:
        conn.execute(
            "UPDATE otp_records SET invalidated = 1 WHERE email = ? AND purpose = ? AND verified = 0 AND invalidated = 0",
            (email.strip().lower(), purpose),
        )


def create_otp_record(record: dict) -> dict:
    ensure_schema()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO otp_records (
                otp_id, email, otp_hash, purpose, student_id, pending_payload_json,
                expires_at, failed_attempts, last_sent_at, verified, invalidated, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["otp_id"],
                record["email"].strip().lower(),
                record["otp_hash"],
                record["purpose"],
                record.get("student_id", ""),
                json.dumps(record.get("pending_payload", {})),
                record["expires_at"],
                int(record.get("failed_attempts", 0)),
                record["last_sent_at"],
                1 if record.get("verified") else 0,
                1 if record.get("invalidated") else 0,
                record["created_at"],
            ),
        )
    return get_otp_record_by_id(record["otp_id"])


def invalidate_otp_record(otp_id: str) -> None:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("UPDATE otp_records SET invalidated = 1 WHERE otp_id = ?", (str(otp_id),))


def increment_otp_failed_attempts(otp_id: str, max_attempts: int = 5) -> dict | None:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE otp_records SET failed_attempts = failed_attempts + 1 WHERE otp_id = ? AND verified = 0 AND invalidated = 0",
            (str(otp_id),),
        )
        row = conn.execute("SELECT * FROM otp_records WHERE otp_id = ?", (str(otp_id),)).fetchone()
        if row is not None and int(row["failed_attempts"]) >= max_attempts:
            conn.execute("UPDATE otp_records SET invalidated = 1 WHERE otp_id = ?", (str(otp_id),))
            row = conn.execute("SELECT * FROM otp_records WHERE otp_id = ?", (str(otp_id),)).fetchone()
        conn.execute("COMMIT")
        return _row_to_otp(row)


def mark_otp_verified_atomic(otp_id: str) -> dict | None:
    ensure_schema()
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM otp_records WHERE otp_id = ? AND verified = 0 AND invalidated = 0",
            (str(otp_id),),
        ).fetchone()
        if row is None:
            conn.execute("ROLLBACK")
            return None
        upd = conn.execute(
            """
            UPDATE otp_records
            SET verified = 1, verified_at = ?
            WHERE otp_id = ? AND verified = 0 AND invalidated = 0
            """,
            (datetime.now(timezone.utc).isoformat(), str(otp_id)),
        )
        if upd.rowcount == 0:
            conn.execute("ROLLBACK")
            return None
        conn.execute("COMMIT")
        return _row_to_otp(row)


def check_and_increment_rate_limit(bucket_key: str, max_hits: int, window_seconds: int) -> tuple[bool, int]:
    ensure_schema()
    now_ts = int(datetime.now(timezone.utc).timestamp())
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT hit_count, reset_at FROM rate_limits WHERE bucket_key = ?", (bucket_key,)).fetchone()
        if row is None or int(row["reset_at"]) <= now_ts:
            reset_at = now_ts + window_seconds
            conn.execute(
                "INSERT OR REPLACE INTO rate_limits (bucket_key, hit_count, reset_at) VALUES (?, 1, ?)",
                (bucket_key, reset_at),
            )
            conn.execute("COMMIT")
            return True, 0

        if int(row["hit_count"]) >= max_hits:
            conn.execute("COMMIT")
            return False, max(1, int(row["reset_at"]) - now_ts)

        conn.execute("UPDATE rate_limits SET hit_count = hit_count + 1 WHERE bucket_key = ?", (bucket_key,))
        conn.execute("COMMIT")
        return True, 0
