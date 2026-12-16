"""Protected student dashboard, event registration, and cancellation routes."""

from datetime import datetime
from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

from utils.data_store import (
    cancel_registration_atomic,
    create_student_record,
    find_student_by_identifier,
    get_all_events,
    get_all_registrations,
    register_student_for_event_atomic,
)
from utils.helpers import format_pretty_date, login_required

student_bp = Blueprint("student", __name__, url_prefix="/student")


def _get_current_student() -> dict | None:
    """Look up the logged-in student record or recreate from signed session on ephemeral instances."""
    sid = session.get("student_id")
    if not sid:
        return None
    student = find_student_by_identifier(sid, include_password_hash=False)
    if student is not None:
        return student

    # Re-provision from signed session if routed to a fresh serverless container
    email = (session.get("student_email") or f"{str(sid).lower()}@campus.edu").strip().lower()
    full_name = (session.get("student_name") or str(sid)).strip()
    ok, _msg, created = create_student_record({
        "student_id": str(sid).strip().upper(),
        "full_name": full_name,
        "email": email,
        "password_hash": generate_password_hash("EventEase@123"),
        "department": "Computer Science",
        "year": "3rd Year",
        "phone": "+91 90000 00000",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    if ok and created is not None:
        return created
    return find_student_by_identifier(sid, include_password_hash=False)


@student_bp.route("/dashboard")
@login_required
def dashboard():
    """Render the personalized student dashboard with real registration analytics."""
    student = _get_current_student()
    if student is None:
        session.clear()
        flash("Your student profile could not be found. Please log in again.", "warning")
        return redirect(url_for("auth.login"))

    all_regs = get_all_registrations()
    events_by_id = {str(e.get("id")): e for e in get_all_events()}
    today = datetime.now().strftime("%Y-%m-%d")

    my_registrations = []
    confirmed_upcoming = 0
    confirmed_completed = 0
    cancelled_count = 0

    for reg in reversed(all_regs):
        if str(reg.get("student_id", "")).upper() != student["student_id"].upper():
            continue

        linked_event = events_by_id.get(str(reg.get("event_id")), {})
        event_date = linked_event.get("date") or reg.get("event_date", "")
        status = reg.get("status", "Confirmed")

        if status == "Cancelled":
            cancelled_count += 1
            display_phase = "Cancelled"
        elif event_date and event_date < today:
            confirmed_completed += 1
            display_phase = "Completed"
        else:
            confirmed_upcoming += 1
            display_phase = "Upcoming"

        enriched = {
            **reg,
            "event_title": linked_event.get("title") or reg.get("event_title", ""),
            "event_image": linked_event.get("image") or reg.get("event_image", "/static/images/technova.png"),
            "event_date": event_date,
            "pretty_event_date": format_pretty_date(event_date),
            "pretty_reg_date": reg.get("registered_at", "")[:10],
            "event_venue": linked_event.get("venue") or reg.get("event_venue", ""),
            "display_phase": display_phase,
            "can_cancel": status == "Confirmed" and (not event_date or event_date >= today),
        }
        my_registrations.append(enriched)

    student_stats = {
        "total_registered": confirmed_upcoming + confirmed_completed,
        "upcoming_events": confirmed_upcoming,
        "completed_events": confirmed_completed,
        "cancelled_registrations": cancelled_count,
    }

    return render_template(
        "student_dashboard.html",
        student=student,
        registrations=my_registrations,
        stats=student_stats,
    )


@student_bp.route("/register/<event_id>", methods=["POST"])
@login_required
def register_event(event_id: str):
    """Register the logged-in student for an event using atomic MongoDB updates."""
    student = _get_current_student()
    if student is None:
        if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"success": False, "message": "Session expired. Please log in again."}), 401
        flash("Please log in again to continue.", "warning")
        return redirect(url_for("auth.login"))

    success, message, registration = register_student_for_event_atomic(student, event_id)

    if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        status_code = 200 if success else 400
        return jsonify({"success": success, "message": message, "registration": registration}), status_code

    flash(message, "success" if success else "danger")
    return redirect(url_for("events.event_details", event_id=event_id))


@student_bp.route("/cancel/<registration_id>", methods=["POST"])
@login_required
def cancel_registration(registration_id: str):
    """Cancel a student's event registration and restore the seat count."""
    success, message = cancel_registration_atomic(
        registration_id=registration_id,
        student_id=session.get("student_id"),
        is_admin=False,
    )

    if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": success, "message": message}), (200 if success else 400)

    flash(message, "success" if success else "danger")
    next_target = request.form.get("next")
    if next_target and next_target.startswith("/"):
        return redirect(next_target)
    return redirect(url_for("student.dashboard"))
