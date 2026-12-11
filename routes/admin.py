"""Role-protected Administrator Dashboard, Event CRUD, Category & CSV Export routes."""

from flask import Blueprint, flash, jsonify, redirect, render_template, request, send_file, url_for

from utils.data_store import (
    add_category_record,
    build_participants_csv_bytes,
    cancel_registration_atomic,
    create_event_record,
    delete_category_record,
    delete_event_record,
    get_all_events,
    get_all_registrations,
    get_all_students,
    get_categories,
    get_event_by_id,
    read_activity_log,
    toggle_event_registration_status,
    update_event_record,
)
from utils.helpers import (
    admin_required,
    compute_admin_analytics,
    compute_event_status,
    compute_platform_stats,
    format_pretty_date,
)
from utils.validators import validate_event_form

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

DEFAULT_IMAGE_BY_CATEGORY = {
    "Coding Competitions": "/static/images/codestorm.png",
    "Technical Events": "/static/images/technova.png",
    "Hackathons": "/static/images/innovatex.png",
    "Workshops": "/static/images/cybershield.png",
    "Cultural Events": "/static/images/campus_beats.png",
    "Seminars": "/static/images/ai_future.png",
    "Sports": "/static/images/gameverse.png",
    "Arts and Photography": "/static/images/designathon.png",
}


@admin_bp.route("/dashboard")
@admin_required
def dashboard():
    """Render the EventEase Admin Console with live metrics, CRUD tables, and Chart.js analytics."""
    stats = compute_platform_stats()
    analytics = compute_admin_analytics()
    categories = get_categories()
    students = get_all_students(include_password_hash=False)
    activity_logs = read_activity_log(limit=35)

    events = [
        {
            **compute_event_status(ev),
            "pretty_date": format_pretty_date(ev.get("date", "")),
            "pretty_deadline": format_pretty_date(ev.get("registration_deadline", "")),
        }
        for ev in get_all_events()
    ]
    events.sort(key=lambda e: e.get("date", ""))

    reg_query = (request.args.get("reg_q") or "").strip().lower()
    reg_event_filter = (request.args.get("reg_event") or "all").strip()
    reg_status_filter = (request.args.get("reg_status") or "all").strip()

    all_regs = list(reversed(get_all_registrations()))
    filtered_regs = []
    for r in all_regs:
        if reg_event_filter != "all" and str(r.get("event_id")) != reg_event_filter:
            continue
        if reg_status_filter != "all" and r.get("status", "").lower() != reg_status_filter.lower():
            continue
        if reg_query:
            haystack = " ".join([
                str(r.get("registration_id", "")),
                str(r.get("student_id", "")),
                str(r.get("student_name", "")),
                str(r.get("student_email", "")),
                str(r.get("event_title", "")),
                str(r.get("department", "")),
            ]).lower()
            if reg_query not in haystack:
                continue
        filtered_regs.append(r)

    return render_template(
        "admin_dashboard.html",
        stats=stats,
        analytics=analytics,
        events=events,
        categories=categories,
        students=students,
        registrations=filtered_regs,
        activity_logs=activity_logs,
        reg_filters={
            "reg_q": request.args.get("reg_q", ""),
            "reg_event": reg_event_filter,
            "reg_status": reg_status_filter,
        },
        default_images=DEFAULT_IMAGE_BY_CATEGORY,
    )


@admin_bp.route("/events/create", methods=["POST"])
@admin_required
def create_event():
    """Create a new campus event and persist it to MongoDB events collection."""
    is_valid, errors = validate_event_form(request.form)
    if not is_valid:
        for err in errors:
            flash(err, "danger")
        return redirect(url_for("admin.dashboard") + "#events-section")

    category = request.form.get("category", "").strip()
    capacity = int(request.form.get("capacity"))
    rules_raw = request.form.get("rules", "")
    rules_list = [line.strip() for line in rules_raw.splitlines() if line.strip()]
    image_path = (request.form.get("image") or "").strip() or DEFAULT_IMAGE_BY_CATEGORY.get(
        category, "/static/images/technova.png"
    )

    payload = {
        "title": request.form.get("title", "").strip(),
        "tagline": (request.form.get("tagline") or "").strip() or "Campus Signature Event",
        "category": category,
        "event_type": (request.form.get("event_type") or "Event").strip(),
        "date": request.form.get("date", "").strip(),
        "time": request.form.get("time", "").strip(),
        "venue": request.form.get("venue", "").strip(),
        "organizer": (request.form.get("organizer") or "Campus Student Council").strip(),
        "organizer_email": (request.form.get("organizer_email") or "events@eventease.edu").strip(),
        "registration_deadline": request.form.get("registration_deadline", "").strip(),
        "capacity": capacity,
        "registered_count": 0,
        "available_seats": capacity,
        "registration_open": request.form.get("registration_open") == "on",
        "featured": request.form.get("featured") == "on",
        "image": image_path,
        "description": request.form.get("description", "").strip(),
        "eligibility": (request.form.get("eligibility") or "Open to all enrolled campus students.").strip(),
        "rules": rules_list or ["Carry valid Student ID card.", "Arrive 15 minutes before start time."],
        "prizes": (request.form.get("prizes") or "Certificates & Recognition").strip(),
    }

    created = create_event_record(payload)
    flash(f"Event '{created['title']}' ({created['id']}) created successfully!", "success")
    return redirect(url_for("admin.dashboard") + "#events-section")


@admin_bp.route("/events/<event_id>/edit", methods=["POST"])
@admin_required
def edit_event(event_id: str):
    """Edit an existing event while preserving accurate seat counts."""
    is_valid, errors = validate_event_form(request.form)
    if not is_valid:
        for err in errors:
            flash(err, "danger")
        return redirect(url_for("admin.dashboard") + "#events-section")

    existing = get_event_by_id(event_id)
    if existing is None:
        flash("Event not found.", "danger")
        return redirect(url_for("admin.dashboard") + "#events-section")

    rules_raw = request.form.get("rules", "")
    rules_list = [line.strip() for line in rules_raw.splitlines() if line.strip()]
    category = request.form.get("category", "").strip()

    updates = {
        "title": request.form.get("title", "").strip(),
        "tagline": (request.form.get("tagline") or existing.get("tagline", "")).strip(),
        "category": category,
        "event_type": (request.form.get("event_type") or existing.get("event_type", "Event")).strip(),
        "date": request.form.get("date", "").strip(),
        "time": request.form.get("time", "").strip(),
        "venue": request.form.get("venue", "").strip(),
        "organizer": (request.form.get("organizer") or existing.get("organizer", "")).strip(),
        "organizer_email": (request.form.get("organizer_email") or existing.get("organizer_email", "events@eventease.edu")).strip(),
        "registration_deadline": request.form.get("registration_deadline", "").strip(),
        "capacity": int(request.form.get("capacity")),
        "registration_open": request.form.get("registration_open") == "on",
        "featured": request.form.get("featured") == "on",
        "image": (request.form.get("image") or existing.get("image") or DEFAULT_IMAGE_BY_CATEGORY.get(category, "/static/images/technova.png")).strip(),
        "description": request.form.get("description", "").strip(),
        "eligibility": (request.form.get("eligibility") or existing.get("eligibility", "")).strip(),
        "rules": rules_list if rules_list else existing.get("rules", []),
        "prizes": (request.form.get("prizes") or existing.get("prizes", "")).strip(),
    }

    success, message, _updated = update_event_record(event_id, updates)
    flash(message, "success" if success else "danger")
    return redirect(url_for("admin.dashboard") + "#events-section")


@admin_bp.route("/events/<event_id>/toggle", methods=["POST"])
@admin_required
def toggle_registration(event_id: str):
    """Open or close registration for a specific event."""
    success, message, _state = toggle_event_registration_status(event_id)
    flash(message, "info" if success else "danger")
    return redirect(url_for("admin.dashboard") + "#events-section")


@admin_bp.route("/events/<event_id>/delete", methods=["POST"])
@admin_required
def delete_event(event_id: str):
    """Delete an event and remove its associated registrations."""
    success, message = delete_event_record(event_id)
    flash(message, "success" if success else "danger")
    return redirect(url_for("admin.dashboard") + "#events-section")


@admin_bp.route("/categories/add", methods=["POST"])
@admin_required
def add_category():
    """Add a new event category to MongoDB categories collection."""
    new_cat = (request.form.get("category_name") or "").strip()
    if len(new_cat) < 2 or len(new_cat) > 40:
        flash("Category name must be between 2 and 40 characters.", "danger")
        return redirect(url_for("admin.dashboard") + "#categories-section")

    success, message = add_category_record(new_cat)
    flash(message, "success" if success else "warning")
    return redirect(url_for("admin.dashboard") + "#categories-section")


@admin_bp.route("/categories/delete", methods=["POST"])
@admin_required
def delete_category():
    """Remove an unused category from MongoDB categories collection."""
    target_cat = (request.form.get("category_name") or "").strip()
    success, message = delete_category_record(target_cat)
    flash(message, "info" if success else "danger")
    return redirect(url_for("admin.dashboard") + "#categories-section")


@admin_bp.route("/events/<event_id>/participants")
@admin_required
def view_participants(event_id: str):
    """Return JSON participant list for a specific event."""
    event = get_event_by_id(event_id)
    if event is None:
        return jsonify({"error": "Event not found"}), 404

    regs = [
        r for r in get_all_registrations()
        if str(r.get("event_id")) == str(event_id)
    ]
    return jsonify({"event": event, "participants": regs})


@admin_bp.route("/events/<event_id>/export")
@admin_required
def export_event_csv(event_id: str):
    """Generate and stream a CSV participant list in memory (Vercel serverless-safe)."""
    event = get_event_by_id(event_id)
    if event is None:
        flash("Event not found for export.", "danger")
        return redirect(url_for("admin.dashboard") + "#events-section")

    regs = [
        r for r in get_all_registrations()
        if str(r.get("event_id")) == str(event_id) and r.get("status") == "Confirmed"
    ]
    csv_bytes, filename = build_participants_csv_bytes(event, regs)
    return send_file(
        csv_bytes,
        mimetype="text/csv",
        as_attachment=True,
        download_name=filename,
    )


@admin_bp.route("/registrations/<registration_id>/cancel", methods=["POST"])
@admin_required
def admin_cancel_registration(registration_id: str):
    """Allow admin to cancel a registration and restore seat availability."""
    success, message = cancel_registration_atomic(registration_id=registration_id, is_admin=True)
    flash(message, "success" if success else "danger")
    return redirect(url_for("admin.dashboard") + "#registrations-section")
