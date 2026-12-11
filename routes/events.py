"""Public event discovery, landing, event detail, and contact routes."""

from datetime import datetime, timedelta
from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for

from utils.data_store import (
    append_contact_inquiry,
    get_all_events,
    get_all_registrations,
    get_categories,
    get_event_by_id,
)
from utils.helpers import compute_event_status, compute_platform_stats, format_pretty_date
from utils.validators import validate_contact_form

events_bp = Blueprint("events", __name__)


def _student_registered_event_ids() -> set[str]:
    """Return event IDs for which the current logged-in student has a Confirmed registration."""
    if session.get("role") != "student" or not session.get("student_id"):
        return set()
    sid = session["student_id"].upper()
    regs = get_all_registrations()
    return {
        str(r.get("event_id"))
        for r in regs
        if str(r.get("student_id", "")).upper() == sid and r.get("status") == "Confirmed"
    }


def _filter_and_sort_events(
    query: str = "",
    category: str = "all",
    date_filter: str = "all",
    event_type: str = "all",
    sort_by: str = "upcoming",
) -> list[dict]:
    """Filter and sort events from MongoDB with computed status metadata."""
    events = get_all_events()
    registered_ids = _student_registered_event_ids()
    today = datetime.now().strftime("%Y-%m-%d")
    next_30_days = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")

    q = (query or "").strip().lower()
    cat_filter = (category or "all").strip().lower()
    type_filter = (event_type or "all").strip().lower()

    filtered = []
    for raw_event in events:
        ev = compute_event_status(
            raw_event,
            is_registered=str(raw_event.get("id")) in registered_ids,
        )
        ev["pretty_date"] = format_pretty_date(ev.get("date", ""))
        ev["pretty_deadline"] = format_pretty_date(ev.get("registration_deadline", ""))

        if q:
            haystack = " ".join([
                ev.get("title", ""),
                ev.get("tagline", ""),
                ev.get("category", ""),
                ev.get("venue", ""),
                ev.get("organizer", ""),
                ev.get("description", ""),
            ]).lower()
            if q not in haystack:
                continue

        if cat_filter and cat_filter != "all":
            if ev.get("category", "").strip().lower() != cat_filter:
                continue

        if type_filter and type_filter != "all":
            if ev.get("event_type", "").strip().lower() != type_filter:
                continue

        ev_date = ev.get("date", "")
        if date_filter == "upcoming" and ev_date < today:
            continue
        elif date_filter == "this_month" and not (today <= ev_date <= next_30_days):
            continue
        elif date_filter == "past" and ev_date >= today:
            continue

        filtered.append(ev)

    if sort_by == "popular":
        filtered.sort(key=lambda e: (-e.get("registered_count", 0), e.get("date", "")))
    elif sort_by == "seats":
        filtered.sort(key=lambda e: (-e.get("available_seats", 0), e.get("date", "")))
    else:
        filtered.sort(key=lambda e: (1 if e.get("is_past") else 0, e.get("date", "")))

    return filtered


@events_bp.route("/")
def home():
    """Render the cinematic EventEase landing page with live MongoDB data and stats."""
    stats = compute_platform_stats()
    categories = get_categories()
    all_events = _filter_and_sort_events(sort_by="upcoming")

    upcoming = [e for e in all_events if not e["is_past"]]
    featured_events = [e for e in upcoming if e.get("featured")][:6]
    if len(featured_events) < 6:
        featured_events = upcoming[:6]

    showcase_events = upcoming[:8] if upcoming else all_events[:8]
    hero_cards = upcoming[:3] if upcoming else all_events[:3]

    category_counts = {cat: 0 for cat in categories}
    for ev in all_events:
        cat = ev.get("category", "")
        if cat in category_counts:
            category_counts[cat] += 1

    category_meta = {
        "Technical Events": {"icon": "cpu", "desc": "Symposiums, tech talks & innovation showcases"},
        "Coding Competitions": {"icon": "code-2", "desc": "Algorithmic sprints & competitive programming"},
        "Hackathons": {"icon": "rocket", "desc": "24-hour buildathons & live product demos"},
        "Cultural Events": {"icon": "music", "desc": "Concerts, dance nights & campus festivals"},
        "Sports": {"icon": "trophy", "desc": "Esports arenas, intramurals & championships"},
        "Workshops": {"icon": "wrench", "desc": "Hands-on labs, security drills & bootcamps"},
        "Seminars": {"icon": "mic", "desc": "Expert keynotes, panels & research colloquia"},
        "Arts and Photography": {"icon": "camera", "desc": "UI/UX sprints, galleries & visual storytelling"},
    }

    category_cards = [
        {
            "name": cat,
            "count": category_counts.get(cat, 0),
            "icon": category_meta.get(cat, {}).get("icon", "sparkles"),
            "desc": category_meta.get(cat, {}).get("desc", "Curated campus experiences and activities"),
        }
        for cat in categories
    ]

    return render_template(
        "index.html",
        stats=stats,
        featured_events=featured_events,
        showcase_events=showcase_events,
        hero_cards=hero_cards,
        category_cards=category_cards,
    )


@events_bp.route("/explore")
def explore():
    """Dedicated event discovery page with search, filters, sorting, and view toggles."""
    query = request.args.get("q", "")
    category = request.args.get("category", "all")
    date_filter = request.args.get("date", "all")
    event_type = request.args.get("type", "all")
    sort_by = request.args.get("sort", "upcoming")

    all_raw = get_all_events()
    event_types = sorted({e.get("event_type", "Event") for e in all_raw if e.get("event_type")})
    categories = get_categories()
    events = _filter_and_sort_events(
        query=query,
        category=category,
        date_filter=date_filter,
        event_type=event_type,
        sort_by=sort_by,
    )

    return render_template(
        "explore.html",
        events=events,
        categories=categories,
        event_types=event_types,
        filters={
            "q": query,
            "category": category,
            "date": date_filter,
            "type": event_type,
            "sort": sort_by,
        },
    )


@events_bp.route("/api/events")
def api_events():
    """JSON endpoint for smooth live filtering on the Explore Events page."""
    query = request.args.get("q", "")
    category = request.args.get("category", "all")
    date_filter = request.args.get("date", "all")
    event_type = request.args.get("type", "all")
    sort_by = request.args.get("sort", "upcoming")

    events = _filter_and_sort_events(
        query=query,
        category=category,
        date_filter=date_filter,
        event_type=event_type,
        sort_by=sort_by,
    )
    return jsonify({"count": len(events), "events": events})


@events_bp.route("/events/<event_id>")
def event_details(event_id: str):
    """Render detailed information and live registration eligibility for a single event."""
    raw_event = get_event_by_id(event_id)
    if raw_event is None:
        flash("The event you are looking for does not exist or has been removed.", "warning")
        return redirect(url_for("events.explore"))

    registered_ids = _student_registered_event_ids()
    is_registered = str(raw_event.get("id")) in registered_ids
    event = compute_event_status(raw_event, is_registered=is_registered)
    event["pretty_date"] = format_pretty_date(event.get("date", ""))
    event["pretty_deadline"] = format_pretty_date(event.get("registration_deadline", ""))

    student_registration = None
    if is_registered and session.get("student_id"):
        sid = session["student_id"].upper()
        for reg in get_all_registrations():
            if (
                str(reg.get("event_id")) == str(event_id)
                and str(reg.get("student_id", "")).upper() == sid
                and reg.get("status") == "Confirmed"
            ):
                student_registration = reg
                break

    related_events = [
        e for e in _filter_and_sort_events(category=event.get("category", ""), sort_by="upcoming")
        if str(e.get("id")) != str(event_id)
    ][:3]

    return render_template(
        "event_details.html",
        event=event,
        student_registration=student_registration,
        related_events=related_events,
    )


@events_bp.route("/contact", methods=["POST"])
def contact():
    """Persist contact form inquiries to MongoDB contact_inquiries collection."""
    form_data = {
        "name": (request.form.get("name") or "").strip(),
        "email": (request.form.get("email") or "").strip(),
        "subject": (request.form.get("subject") or "").strip(),
        "message": (request.form.get("message") or "").strip(),
    }

    is_valid, errors = validate_contact_form(form_data)
    if not is_valid:
        for err in errors:
            flash(err, "danger")
        return redirect(url_for("events.home") + "#contact")

    append_contact_inquiry(
        form_data["name"],
        form_data["email"],
        form_data["subject"],
        form_data["message"],
    )
    flash("Thank you! Your message has been saved and our campus team will reach out shortly.", "success")
    return redirect(url_for("events.home") + "#contact")
