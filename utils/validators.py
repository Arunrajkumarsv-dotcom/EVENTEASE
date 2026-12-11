"""Input validation utilities for EventEase."""

from datetime import datetime
import re


EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
STUDENT_ID_REGEX = re.compile(r"^[A-Za-z0-9_-]{4,20}$")
PHONE_REGEX = re.compile(r"^[0-9+\-\s()]{7,18}$")


def validate_student_signup(form_data: dict) -> tuple[bool, list[str]]:
    """Validate all student registration fields."""
    errors = []

    full_name = (form_data.get("full_name") or "").strip()
    student_id = (form_data.get("student_id") or "").strip()
    email = (form_data.get("email") or "").strip()
    password = form_data.get("password") or ""
    confirm_password = form_data.get("confirm_password") or ""
    department = (form_data.get("department") or "").strip()
    year = (form_data.get("year") or "").strip()
    phone = (form_data.get("phone") or "").strip()

    if len(full_name) < 2 or len(full_name) > 80:
        errors.append("Full name must be between 2 and 80 characters.")

    if not STUDENT_ID_REGEX.match(student_id):
        errors.append("Student ID must be 4–20 alphanumeric characters (hyphens/underscores allowed).")

    if not EMAIL_REGEX.match(email):
        errors.append("Please enter a valid college email address.")

    if len(password) < 6:
        errors.append("Password must be at least 6 characters long.")

    if confirm_password and password != confirm_password:
        errors.append("Passwords do not match.")

    if not department:
        errors.append("Please select or enter your department.")

    if not year:
        errors.append("Please select your year of study.")

    if not PHONE_REGEX.match(phone):
        errors.append("Please enter a valid phone number (7–18 digits).")

    return len(errors) == 0, errors


def validate_event_form(form_data: dict) -> tuple[bool, list[str]]:
    """Validate admin event creation and editing payloads."""
    errors = []

    title = (form_data.get("title") or "").strip()
    category = (form_data.get("category") or "").strip()
    date_str = (form_data.get("date") or "").strip()
    time_str = (form_data.get("time") or "").strip()
    venue = (form_data.get("venue") or "").strip()
    deadline_str = (form_data.get("registration_deadline") or "").strip()
    capacity_raw = form_data.get("capacity")
    description = (form_data.get("description") or "").strip()

    if len(title) < 3 or len(title) > 120:
        errors.append("Event title must be between 3 and 120 characters.")

    if not category:
        errors.append("Event category is required.")

    parsed_event_date = None
    try:
        parsed_event_date = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        errors.append("Please provide a valid event date (YYYY-MM-DD).")

    if not time_str:
        errors.append("Event time is required.")

    if len(venue) < 2:
        errors.append("Event venue is required.")

    try:
        parsed_deadline = datetime.strptime(deadline_str, "%Y-%m-%d")
        if parsed_event_date and parsed_deadline > parsed_event_date:
            errors.append("Registration deadline cannot be after the event date.")
    except ValueError:
        errors.append("Please provide a valid registration deadline (YYYY-MM-DD).")

    try:
        capacity = int(capacity_raw)
        if capacity < 1 or capacity > 10000:
            errors.append("Capacity must be between 1 and 10,000 seats.")
    except (TypeError, ValueError):
        errors.append("Capacity must be a valid whole number.")

    if len(description) < 15:
        errors.append("Please enter an event description of at least 15 characters.")

    return len(errors) == 0, errors


def validate_contact_form(form_data: dict) -> tuple[bool, list[str]]:
    """Validate contact inquiry inputs."""
    errors = []
    name = (form_data.get("name") or "").strip()
    email = (form_data.get("email") or "").strip()
    subject = (form_data.get("subject") or "").strip()
    message = (form_data.get("message") or "").strip()

    if len(name) < 2:
        errors.append("Please provide your name.")
    if not EMAIL_REGEX.match(email):
        errors.append("Please provide a valid email address.")
    if len(subject) < 3:
        errors.append("Please provide a subject.")
    if len(message) < 10:
        errors.append("Please provide a message of at least 10 characters.")

    return len(errors) == 0, errors
