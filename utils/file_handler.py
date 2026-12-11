"""Python file-handling engine for EventEase.

Demonstrates robust file I/O using open(), read(), write(), append mode,
with open(), try/except error recovery, json.load(), json.dump(),
csv.writer(), csv.DictWriter(), atomic file replacement, and file locking.
"""

from contextlib import contextmanager
import csv
from datetime import datetime
import fcntl
import json
import os
import re
import shutil
import tempfile
import threading
import uuid

from flask import has_app_context, current_app
from config import Config

# In-process reentrant lock paired with POSIX flock for safe multi-threaded/multi-process updates
_THREAD_LOCK = threading.RLock()
_LOCK_STATE = threading.local()


def _get_path(config_key: str) -> str:
    """Resolve a configured file or directory path."""
    if has_app_context() and config_key in current_app.config:
        return current_app.config[config_key]
    return getattr(Config, config_key)


@contextmanager
def file_transaction_lock():
    """Acquire a reentrant thread lock and an exclusive OS file lock on the data directory."""
    data_dir = _get_path("DATA_DIR")
    os.makedirs(data_dir, exist_ok=True)
    lock_path = os.path.join(data_dir, ".eventease.lock")

    with _THREAD_LOCK:
        depth = getattr(_LOCK_STATE, "depth", 0)
        if depth > 0:
            _LOCK_STATE.depth = depth + 1
            try:
                yield
            finally:
                _LOCK_STATE.depth = depth
            return

        with open(lock_path, "a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            _LOCK_STATE.depth = 1
            try:
                yield
            finally:
                _LOCK_STATE.depth = 0
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def ensure_data_files() -> None:
    """Ensure all required directories and storage files exist on disk."""
    data_dir = _get_path("DATA_DIR")
    exports_dir = _get_path("EXPORTS_DIR")
    participant_dir = _get_path("PARTICIPANT_EXPORTS_DIR")

    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(exports_dir, exist_ok=True)
    os.makedirs(participant_dir, exist_ok=True)

    json_defaults = {
        _get_path("STUDENTS_FILE"): [],
        _get_path("EVENTS_FILE"): [],
        _get_path("REGISTRATIONS_FILE"): [],
    }

    for filepath, default_data in json_defaults.items():
        if not os.path.exists(filepath):
            write_json_file(filepath, default_data)

    categories_file = _get_path("CATEGORIES_FILE")
    if not os.path.exists(categories_file):
        write_text_lines(categories_file, Config.DEFAULT_CATEGORIES)

    activity_log_file = _get_path("ACTIVITY_LOG_FILE")
    if not os.path.exists(activity_log_file):
        with open(activity_log_file, "w", encoding="utf-8") as f:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"[{timestamp}] [SYSTEM] [INIT] EventEase activity log initialized.\n")

    contact_log_file = _get_path("CONTACT_LOG_FILE")
    if not os.path.exists(contact_log_file):
        with open(contact_log_file, "w", encoding="utf-8") as f:
            f.write("# EventEase Contact Inquiries Log\n")


def read_json_file(filepath: str, default=None):
    """Read and parse a JSON file safely, handling missing or corrupted files."""
    if default is None:
        default = []

    if not os.path.exists(filepath):
        write_json_file(filepath, default)
        return list(default) if isinstance(default, list) else dict(default)

    try:
        with open(filepath, "r", encoding="utf-8") as file_obj:
            data = json.load(file_obj)
            if isinstance(default, list) and not isinstance(data, list):
                return list(default)
            if isinstance(default, dict) and not isinstance(data, dict):
                return dict(default)
            return data
    except json.JSONDecodeError as exc:
        # Preserve corrupted file for inspection before recovering cleanly
        corrupt_backup = f"{filepath}.corrupt.{datetime.now().strftime('%Y%m%d%H%M%S')}"
        try:
            shutil.copy2(filepath, corrupt_backup)
        except OSError:
            pass
        append_activity_log(
            "JSON_RECOVERY",
            actor="system",
            details=f"Recovered corrupted JSON in {os.path.basename(filepath)}: {exc}",
        )
        write_json_file(filepath, default)
        return list(default) if isinstance(default, list) else dict(default)
    except (OSError, ValueError):
        return list(default) if isinstance(default, list) else dict(default)


def write_json_file(filepath: str, data) -> bool:
    """Write data to a JSON file atomically using a temporary file and os.replace."""
    parent_dir = os.path.dirname(filepath)
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent_dir,
            prefix=".tmp_",
            suffix=".json",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            json.dump(data, tmp_file, indent=2, ensure_ascii=False)
            tmp_file.write("\n")
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        os.replace(tmp_path, filepath)
        return True
    except OSError as exc:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise RuntimeError(f"Failed to write JSON file {filepath}: {exc}") from exc


def read_text_lines(filepath: str) -> list[str]:
    """Read non-empty lines from a plain text file using open() and read()."""
    if not os.path.exists(filepath):
        return []

    try:
        with open(filepath, "r", encoding="utf-8") as file_obj:
            content = file_obj.read()
        return [line.strip() for line in content.splitlines() if line.strip()]
    except OSError:
        return []


def write_text_lines(filepath: str, lines: list[str]) -> bool:
    """Write lines to a plain text file atomically using open() and write()."""
    parent_dir = os.path.dirname(filepath)
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None

    cleaned = [line.strip() for line in lines if line and line.strip()]
    text_payload = "\n".join(cleaned) + ("\n" if cleaned else "")

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent_dir,
            prefix=".tmp_",
            suffix=".txt",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            tmp_file.write(text_payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        os.replace(tmp_path, filepath)
        return True
    except OSError as exc:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise RuntimeError(f"Failed to write text file {filepath}: {exc}") from exc


def append_activity_log(action: str, actor: str = "system", details: str = "") -> None:
    """Append a timestamped audit entry to activity_log.txt using append mode ('a')."""
    log_path = _get_path("ACTIVITY_LOG_FILE")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    safe_details = str(details).replace("\n", " ").strip()
    entry = f"[{timestamp}] [{actor}] [{action}] {safe_details}\n"

    try:
        with open(log_path, "a", encoding="utf-8") as log_file:
            log_file.write(entry)
    except OSError:
        pass


def append_contact_inquiry(name: str, email: str, subject: str, message: str) -> None:
    """Append a contact inquiry to contact_messages.txt and log the action."""
    contact_path = _get_path("CONTACT_LOG_FILE")
    os.makedirs(os.path.dirname(contact_path), exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clean_msg = message.replace("\n", " ").strip()
    entry = f"[{timestamp}] Name: {name} | Email: {email} | Subject: {subject} | Message: {clean_msg}\n"

    with open(contact_path, "a", encoding="utf-8") as f:
        f.write(entry)
    append_activity_log("CONTACT_INQUIRY", actor=email, details=f"Subject: {subject}")


def read_activity_log(limit: int = 50) -> list[str]:
    """Read the most recent lines from activity_log.txt."""
    log_path = _get_path("ACTIVITY_LOG_FILE")
    lines = read_text_lines(log_path)
    return list(reversed(lines[-limit:]))


def update_record(filepath: str, id_field: str, record_id: str, updates: dict) -> dict | None:
    """Find a record in a JSON list by id_field, apply updates, and persist atomically."""
    with file_transaction_lock():
        records = read_json_file(filepath, default=[])
        updated_record = None
        for idx, record in enumerate(records):
            if str(record.get(id_field)) == str(record_id):
                records[idx] = {**record, **updates}
                updated_record = records[idx]
                break

        if updated_record is not None:
            write_json_file(filepath, records)
        return updated_record


def delete_record(filepath: str, id_field: str, record_id: str) -> dict | None:
    """Delete a record from a JSON list by id_field and persist atomically."""
    with file_transaction_lock():
        records = read_json_file(filepath, default=[])
        deleted_record = None
        remaining = []
        for record in records:
            if str(record.get(id_field)) == str(record_id) and deleted_record is None:
                deleted_record = record
            else:
                remaining.append(record)

        if deleted_record is not None:
            write_json_file(filepath, remaining)
        return deleted_record


def search_records(filepath: str, query: str = "", filters: dict | None = None) -> list[dict]:
    """Search and filter records stored in a JSON list."""
    records = read_json_file(filepath, default=[])
    query_lower = (query or "").strip().lower()
    filters = filters or {}

    results = []
    for record in records:
        if filters:
            matched_filters = True
            for key, expected in filters.items():
                if expected is None or expected == "" or expected == "all":
                    continue
                if str(record.get(key, "")).lower() != str(expected).lower():
                    matched_filters = False
                    break
            if not matched_filters:
                continue

        if query_lower:
            searchable = " ".join(
                str(v) for v in record.values() if isinstance(v, (str, int, float))
            ).lower()
            if query_lower not in searchable:
                continue

        results.append(record)

    return results


# Domain-specific convenience helpers built on the file-handling primitives

def get_categories() -> list[str]:
    """Load event categories from categories.txt."""
    cat_path = _get_path("CATEGORIES_FILE")
    categories = read_text_lines(cat_path)
    if not categories:
        write_text_lines(cat_path, Config.DEFAULT_CATEGORIES)
        return list(Config.DEFAULT_CATEGORIES)
    return categories


def save_categories(categories: list[str]) -> list[str]:
    """Deduplicate and save categories to categories.txt."""
    cat_path = _get_path("CATEGORIES_FILE")
    seen = set()
    ordered = []
    for cat in categories:
        clean = cat.strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            ordered.append(clean)
    write_text_lines(cat_path, ordered)
    return ordered


def get_all_students() -> list[dict]:
    """Load all student records from students.json."""
    return read_json_file(_get_path("STUDENTS_FILE"), default=[])


def save_all_students(students: list[dict]) -> None:
    """Persist student records to students.json."""
    with file_transaction_lock():
        write_json_file(_get_path("STUDENTS_FILE"), students)


def get_all_events() -> list[dict]:
    """Load all event records from events.json."""
    return read_json_file(_get_path("EVENTS_FILE"), default=[])


def get_event_by_id(event_id: str) -> dict | None:
    """Retrieve a single event from events.json by its ID."""
    events = get_all_events()
    for event in events:
        if str(event.get("id")) == str(event_id):
            return event
    return None


def save_all_events(events: list[dict]) -> None:
    """Persist all event records to events.json."""
    with file_transaction_lock():
        write_json_file(_get_path("EVENTS_FILE"), events)


def get_all_registrations() -> list[dict]:
    """Load all registration records from registrations.json."""
    return read_json_file(_get_path("REGISTRATIONS_FILE"), default=[])


def create_student_record(student_data: dict) -> tuple[bool, str, dict | None]:
    """Atomically validate uniqueness and store a new student in students.json."""
    students_file = _get_path("STUDENTS_FILE")
    with file_transaction_lock():
        students = read_json_file(students_file, default=[])
        email_lower = student_data["email"].strip().lower()
        sid_upper = student_data["student_id"].strip().upper()

        for existing in students:
            if existing.get("email", "").strip().lower() == email_lower:
                return False, "An account with this college email already exists.", None
            if existing.get("student_id", "").strip().upper() == sid_upper:
                return False, "An account with this Student ID already exists.", None

        students.append(student_data)
        write_json_file(students_file, students)
        append_activity_log(
            "STUDENT_SIGNUP",
            actor=student_data["student_id"],
            details=f"Registered new student account: {student_data['full_name']} ({student_data['email']})",
        )
        return True, "Account created successfully!", student_data


def register_student_for_event_atomic(student: dict, event_id: str) -> tuple[bool, str, dict | None]:
    """Atomically register a student for an event with full capacity, deadline, and duplicate checks."""
    events_file = _get_path("EVENTS_FILE")
    registrations_file = _get_path("REGISTRATIONS_FILE")

    with file_transaction_lock():
        events = read_json_file(events_file, default=[])
        registrations = read_json_file(registrations_file, default=[])

        target_index = None
        target_event = None
        for idx, ev in enumerate(events):
            if str(ev.get("id")) == str(event_id):
                target_index = idx
                target_event = ev
                break

        if target_event is None:
            return False, "The requested event could not be found.", None

        if not target_event.get("registration_open", True):
            return False, "Registration for this event is currently closed by the administrator.", None

        # Check registration deadline
        deadline_str = target_event.get("registration_deadline", "")
        today_str = datetime.now().strftime("%Y-%m-%d")
        if deadline_str and deadline_str < today_str:
            return False, "The registration deadline for this event has already passed.", None

        # Check event date not in past
        event_date_str = target_event.get("date", "")
        if event_date_str and event_date_str < today_str:
            return False, "This event has already taken place.", None

        # Prevent duplicate confirmed registration
        student_id = student["student_id"]
        for reg in registrations:
            if (
                str(reg.get("event_id")) == str(event_id)
                and str(reg.get("student_id")).upper() == str(student_id).upper()
                and reg.get("status") == "Confirmed"
            ):
                return False, "You are already registered for this event.", None

        # Check live seat capacity
        capacity = int(target_event.get("capacity", 0))
        confirmed_count = sum(
            1
            for reg in registrations
            if str(reg.get("event_id")) == str(event_id) and reg.get("status") == "Confirmed"
        )
        available_seats = max(0, capacity - confirmed_count)

        if available_seats <= 0:
            return False, "Sorry, all seats for this event are currently full.", None

        # Generate unique registration ID
        unique_suffix = uuid.uuid4().hex[:4].upper()
        reg_id = f"REG-{datetime.now().strftime('%Y%m%d')}-{unique_suffix}"
        while any(r.get("registration_id") == reg_id for r in registrations):
            reg_id = f"REG-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:4].upper()}"

        new_registration = {
            "registration_id": reg_id,
            "event_id": target_event["id"],
            "event_title": target_event["title"],
            "event_category": target_event["category"],
            "event_date": target_event["date"],
            "event_time": target_event.get("time", ""),
            "event_venue": target_event.get("venue", ""),
            "event_image": target_event.get("image", ""),
            "student_id": student["student_id"],
            "student_name": student["full_name"],
            "student_email": student["email"],
            "department": student.get("department", ""),
            "year": student.get("year", ""),
            "phone": student.get("phone", ""),
            "registered_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": "Confirmed",
        }

        registrations.append(new_registration)
        new_confirmed = confirmed_count + 1
        events[target_index]["registered_count"] = new_confirmed
        events[target_index]["available_seats"] = max(0, capacity - new_confirmed)

        write_json_file(registrations_file, registrations)
        write_json_file(events_file, events)

        append_activity_log(
            "EVENT_REGISTER",
            actor=student["student_id"],
            details=f"Registered for '{target_event['title']}' ({reg_id}). Remaining seats: {events[target_index]['available_seats']}",
        )
        return True, f"Successfully registered! Your Registration ID is {reg_id}.", new_registration


def cancel_registration_atomic(registration_id: str, student_id: str | None = None, is_admin: bool = False) -> tuple[bool, str]:
    """Atomically cancel a registration and restore the event's available seat count."""
    events_file = _get_path("EVENTS_FILE")
    registrations_file = _get_path("REGISTRATIONS_FILE")

    with file_transaction_lock():
        events = read_json_file(events_file, default=[])
        registrations = read_json_file(registrations_file, default=[])

        target_reg = None
        for reg in registrations:
            if reg.get("registration_id") == registration_id:
                if not is_admin and student_id and str(reg.get("student_id")).upper() != str(student_id).upper():
                    return False, "You are not authorized to cancel this registration."
                if reg.get("status") == "Cancelled":
                    return False, "This registration is already cancelled."
                reg["status"] = "Cancelled"
                reg["cancelled_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                target_reg = reg
                break

        if target_reg is None:
            return False, "Registration record not found."

        # Recalculate seats accurately from confirmed registrations
        event_id = target_reg.get("event_id")
        for ev in events:
            if str(ev.get("id")) == str(event_id):
                capacity = int(ev.get("capacity", 0))
                confirmed_count = sum(
                    1
                    for r in registrations
                    if str(r.get("event_id")) == str(event_id) and r.get("status") == "Confirmed"
                )
                ev["registered_count"] = confirmed_count
                ev["available_seats"] = max(0, capacity - confirmed_count)
                break

        write_json_file(registrations_file, registrations)
        write_json_file(events_file, events)

        actor = "admin" if is_admin else (student_id or "student")
        append_activity_log(
            "REGISTRATION_CANCEL",
            actor=actor,
            details=f"Cancelled registration {registration_id} for event '{target_reg.get('event_title')}'",
        )
        return True, f"Registration {registration_id} has been cancelled and the seat was released."


def export_participants_csv(event: dict, registrations: list[dict]) -> str:
    """Export an event's participant list to CSV using csv.DictWriter and a summary using csv.writer."""
    export_dir = _get_path("PARTICIPANT_EXPORTS_DIR")
    os.makedirs(export_dir, exist_ok=True)

    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", event.get("title", "event")).strip("_").lower()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{safe_slug}_{event.get('id', 'evt')}_{timestamp}.csv"
    filepath = os.path.join(export_dir, filename)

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

    with open(filepath, "w", newline="", encoding="utf-8") as csv_file:
        # Use csv.writer for metadata header rows
        summary_writer = csv.writer(csv_file)
        summary_writer.writerow(["EventEase Participant Export"])
        summary_writer.writerow(["Event Title", event.get("title", ""), "Category", event.get("category", "")])
        summary_writer.writerow(["Event Date", event.get("date", ""), "Venue", event.get("venue", "")])
        summary_writer.writerow(["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "Total Records", len(registrations)])
        summary_writer.writerow([])

        # Use csv.DictWriter for structured participant rows
        dict_writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        dict_writer.writeheader()
        for reg in registrations:
            dict_writer.writerow({field: reg.get(field, "") for field in fieldnames})

    append_activity_log(
        "CSV_EXPORT",
        actor="admin",
        details=f"Exported {len(registrations)} participants for '{event.get('title')}' to {filename}",
    )
    return filepath
