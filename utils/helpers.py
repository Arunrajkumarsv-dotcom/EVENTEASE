"""Helper functions for statistics, formatting, decorators, and seed data."""

from collections import Counter
from datetime import datetime
from functools import wraps
from flask import flash, redirect, session, url_for
from werkzeug.security import generate_password_hash

from utils.data_store import (
    append_activity_log,
    get_all_events,
    get_all_registrations,
    get_all_students,
    get_categories,
    save_categories,
    using_mongodb,
)
from utils.db import get_db
from utils import sqlite_store
from config import Config


def login_required(view_func):
    """Protect routes accessible only to authenticated students."""
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if session.get("role") != "student" or not session.get("student_id"):
            flash("Please log in with your student account to access that page.", "warning")
            return redirect(url_for("auth.login"))
        return view_func(*args, **kwargs)
    return wrapped


def admin_required(view_func):
    """Protect administrator routes using role-based access control."""
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if session.get("role") != "admin":
            flash("Administrator privileges are required to access that page.", "danger")
            return redirect(url_for("auth.admin_login"))
        return view_func(*args, **kwargs)
    return wrapped


def compute_event_status(event: dict, is_registered: bool = False) -> dict:
    """Compute live UI status badge, seat metrics, and eligibility flags for an event."""
    today = datetime.now().strftime("%Y-%m-%d")
    capacity = int(event.get("capacity", 0))
    registered_count = int(event.get("registered_count", 0))
    available_seats = max(0, capacity - registered_count)
    event_date = event.get("date", "")
    deadline = event.get("registration_deadline", "")
    registration_open = bool(event.get("registration_open", True))

    is_past = bool(event_date and event_date < today)
    deadline_passed = bool(deadline and deadline < today)
    is_full = available_seats <= 0

    if is_past:
        status_label = "Completed"
        status_tone = "muted"
    elif is_registered:
        status_label = "Registered"
        status_tone = "success"
    elif not registration_open:
        status_label = "Closed"
        status_tone = "danger"
    elif deadline_passed:
        status_label = "Deadline Passed"
        status_tone = "warning"
    elif is_full:
        status_label = "Full"
        status_tone = "danger"
    elif available_seats <= max(5, int(capacity * 0.12)):
        status_label = "Filling Fast"
        status_tone = "accent"
    else:
        status_label = "Open"
        status_tone = "info"

    can_register = (
        not is_past
        and not is_registered
        and registration_open
        and not deadline_passed
        and not is_full
    )

    fill_percent = min(100, round((registered_count / capacity) * 100)) if capacity > 0 else 0

    return {
        **event,
        "capacity": capacity,
        "registered_count": registered_count,
        "available_seats": available_seats,
        "fill_percent": fill_percent,
        "is_past": is_past,
        "deadline_passed": deadline_passed,
        "is_full": is_full,
        "is_registered": is_registered,
        "can_register": can_register,
        "status_label": status_label,
        "status_tone": status_tone,
    }


def compute_platform_stats() -> dict:
    """Calculate live platform statistics directly from MongoDB collections."""
    events = get_all_events()
    students = get_all_students()
    registrations = get_all_registrations()
    today = datetime.now().strftime("%Y-%m-%d")

    upcoming_events = [e for e in events if e.get("date", "") >= today]
    confirmed_regs = [r for r in registrations if r.get("status") == "Confirmed"]
    cancelled_regs = [r for r in registrations if r.get("status") == "Cancelled"]

    return {
        "total_events": len(events),
        "total_students": len(students),
        "upcoming_events": len(upcoming_events),
        "successful_registrations": len(confirmed_regs),
        "total_registrations": len(registrations),
        "cancelled_registrations": len(cancelled_regs),
        "categories_count": len(get_categories()),
    }


def compute_admin_analytics() -> dict:
    """Build real Chart.js datasets from MongoDB records."""
    events = get_all_events()
    registrations = get_all_registrations()
    confirmed = [r for r in registrations if r.get("status") == "Confirmed"]

    month_counts = Counter()
    for reg in confirmed:
        reg_date = reg.get("registered_at", "")[:7]
        if len(reg_date) == 7:
            try:
                dt = datetime.strptime(reg_date, "%Y-%m")
                month_counts[dt.strftime("%Y-%m")] += 1
            except ValueError:
                pass

    sorted_months = sorted(month_counts.keys())
    month_labels = [datetime.strptime(m, "%Y-%m").strftime("%b %Y") for m in sorted_months]
    month_values = [month_counts[m] for m in sorted_months]

    cat_counts = Counter()
    for reg in confirmed:
        cat_counts[reg.get("event_category", "Other")] += 1
    cat_labels = list(cat_counts.keys())
    cat_values = list(cat_counts.values())

    sorted_events = sorted(events, key=lambda e: int(e.get("registered_count", 0)), reverse=True)[:8]
    event_labels = [e.get("title", "")[:22] for e in sorted_events]
    event_registered = [int(e.get("registered_count", 0)) for e in sorted_events]
    event_remaining = [max(0, int(e.get("capacity", 0)) - int(e.get("registered_count", 0))) for e in sorted_events]

    return {
        "monthly": {"labels": month_labels, "values": month_values},
        "categories": {"labels": cat_labels, "values": cat_values},
        "participation": {
            "labels": event_labels,
            "registered": event_registered,
            "remaining": event_remaining,
        },
    }


def format_pretty_date(date_str: str) -> str:
    """Format YYYY-MM-DD into a readable date such as Jan 18, 2027."""
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").strftime("%b %d, %Y")
    except (ValueError, TypeError):
        return date_str or ""


def seed_initial_data_if_empty() -> None:
    """Populate initial demo data in the active database backend if empty."""
    if using_mongodb():
        db = get_db()
        if (
            db.events.count_documents({}) > 0
            or db.students.count_documents({}) > 0
            or db.registrations.count_documents({}) > 0
        ):
            if db.categories.count_documents({}) == 0:
                save_categories(Config.DEFAULT_CATEGORIES)
            return
    else:
        sqlite_store.ensure_schema()
        imported = sqlite_store.import_legacy_files_if_empty()
        if imported.get("imported"):
            append_activity_log(
                "SQLITE_IMPORT",
                actor="system",
                details=f"Imported {imported['events']} events, {imported['students']} students, {imported['registrations']} registrations into SQLite.",
            )
            return
        if get_all_events() or get_all_students() or get_all_registrations():
            return

    save_categories(Config.DEFAULT_CATEGORIES)

    sample_events = [
        {
            "id": "EVT-101",
            "title": "CodeStorm",
            "tagline": "Flagship Algorithmic & Competitive Programming Arena",
            "category": "Coding Competitions",
            "event_type": "Competition",
            "date": "2027-01-18",
            "time": "09:30 AM - 04:30 PM",
            "venue": "Turing Innovation Center, Block A",
            "organizer": "ACM Student Chapter & Dept. of CSE",
            "organizer_email": "acm@eventease.edu",
            "registration_deadline": "2027-01-15",
            "capacity": 120,
            "registered_count": 3,
            "available_seats": 117,
            "registration_open": True,
            "featured": True,
            "image": "/static/images/codestorm.png",
            "description": (
                "CodeStorm brings together the sharpest algorithmic problem solvers across campus for "
                "six intense hours of data structures, graph optimization, and dynamic programming challenges. "
                "Compete solo or in pairs across two progressive rounds judged on speed, accuracy, and memory efficiency."
            ),
            "eligibility": "Open to all undergraduate and postgraduate students with a valid campus ID.",
            "rules": [
                "Participants must carry their physical or digital Student ID card.",
                "Supported languages: Python 3, C++, Java, and Rust.",
                "External AI code assistants or unauthorized internet access are strictly prohibited.",
                "Tie-breakers are decided by cumulative penalty time.",
            ],
            "prizes": "₹50,000 Prize Pool + Fast-Track Tech Internship Interviews",
        },
        {
            "id": "EVT-102",
            "title": "TechNova",
            "tagline": "Annual Inter-Collegiate Technical Symposium & Keynote Summit",
            "category": "Technical Events",
            "event_type": "Symposium",
            "date": "2027-01-25",
            "time": "10:00 AM - 06:00 PM",
            "venue": "Grand Main Auditorium",
            "organizer": "IEEE Campus Society",
            "organizer_email": "ieee@eventease.edu",
            "registration_deadline": "2027-01-22",
            "capacity": 200,
            "registered_count": 3,
            "available_seats": 197,
            "registration_open": True,
            "featured": True,
            "image": "/static/images/technova.png",
            "description": (
                "TechNova is the flagship annual technical symposium featuring research paper presentations, "
                "robotics demonstrations, embedded systems showcases, and fireside panels with engineering leaders "
                "from leading cloud and AI organizations."
            ),
            "eligibility": "Open to students across all engineering, science, and design departments.",
            "rules": [
                "Check-in opens at 09:00 AM at the Auditorium Atrium.",
                "Paper presenters must submit final slide decks 48 hours prior.",
                "E-certificates will be issued to all verified attendees.",
            ],
            "prizes": "Best Paper Awards + Industry Mentorship Grants",
        },
        {
            "id": "EVT-103",
            "title": "InnovateX",
            "tagline": "24-Hour Campus Buildathon & Live Product Expo",
            "category": "Hackathons",
            "event_type": "Hackathon",
            "date": "2027-02-04",
            "time": "08:30 AM - Next Day 09:00 AM",
            "venue": "Atal Makerspace & Incubation Hub",
            "organizer": "Campus Entrepreneurship Cell",
            "organizer_email": "ecell@eventease.edu",
            "registration_deadline": "2027-01-31",
            "capacity": 90,
            "registered_count": 2,
            "available_seats": 88,
            "registration_open": True,
            "featured": True,
            "image": "/static/images/innovatex.png",
            "description": (
                "Build working prototypes solving real campus, sustainability, and fintech challenges in 24 hours. "
                "Teams get access to hardware kits, cloud credits, midnight mentor office hours, and pitch directly "
                "to seed investors and faculty innovators at the live expo."
            ),
            "eligibility": "Open to all departments; teams of 2–4 or solo builders welcome.",
            "rules": [
                "All code and hardware assembly must happen during the 24-hour window.",
                "Open-source libraries and public datasets are permitted with proper attribution.",
                "Each team gets a 4-minute live demo + 2-minute jury Q&A.",
            ],
            "prizes": "₹1,00,000 Seed Grant + Incubation Desk Space",
        },
        {
            "id": "EVT-104",
            "title": "CyberShield",
            "tagline": "Hands-On Penetration Testing & Cloud Defense Lab",
            "category": "Workshops",
            "event_type": "Workshop",
            "date": "2027-01-12",
            "time": "01:30 PM - 05:30 PM",
            "venue": "Security Operations Lab, Block C",
            "organizer": "ZeroDay Cyber Club",
            "organizer_email": "cyber@eventease.edu",
            "registration_deadline": "2027-01-10",
            "capacity": 40,
            "registered_count": 2,
            "available_seats": 38,
            "registration_open": True,
            "featured": True,
            "image": "/static/images/cybershield.png",
            "description": (
                "An intensive practical workshop covering OWASP Top 10 exploitation, packet forensics, "
                "Python security scripting, and container hardening. Participants work inside isolated sandbox "
                "labs to capture flags and patch live vulnerabilities."
            ),
            "eligibility": "Basic familiarity with Linux terminal and Python recommended.",
            "rules": [
                "Bring your own laptop with at least 8 GB RAM.",
                "All offensive security techniques must stay strictly within the provided lab subnet.",
                "Workshop workbook and CTF environment access included.",
            ],
            "prizes": "Verified Security Practitioner Badge & CTF Merchandise",
        },
        {
            "id": "EVT-105",
            "title": "Campus Beats",
            "tagline": "Twilight Music, Dance & Performing Arts Festival",
            "category": "Cultural Events",
            "event_type": "Festival",
            "date": "2027-02-14",
            "time": "05:00 PM - 10:30 PM",
            "venue": "Central Open-Air Amphitheater",
            "organizer": "Student Cultural Council",
            "organizer_email": "culture@eventease.edu",
            "registration_deadline": "2027-02-11",
            "capacity": 350,
            "registered_count": 2,
            "available_seats": 348,
            "registration_open": True,
            "featured": True,
            "image": "/static/images/campus_beats.png",
            "description": (
                "Experience the campus amphitheater come alive with indie bands, battle of the DJs, "
                "contemporary choreography showcases, acoustic jam lounges, and interactive light installations "
                "under the stars."
            ),
            "eligibility": "Open to all currently enrolled students across every discipline.",
            "rules": [
                "Performers must complete soundcheck between 02:00 PM and 04:00 PM.",
                "Entry requires valid Registration ID QR/pass verification at Gate 1.",
                "Zero tolerance for prohibited substances inside the venue.",
            ],
            "prizes": "Best Band & Best Choreography Trophies + Studio Recording Session",
        },
        {
            "id": "EVT-106",
            "title": "AI Future",
            "tagline": "Keynote Seminar on Agentic Systems & Multimodal AI",
            "category": "Seminars",
            "event_type": "Seminar",
            "date": "2027-01-30",
            "time": "11:00 AM - 01:30 PM",
            "venue": "Ramanujan Seminar Hall",
            "organizer": "Center for AI Research",
            "organizer_email": "ai-center@eventease.edu",
            "registration_deadline": "2027-01-28",
            "capacity": 150,
            "registered_count": 2,
            "available_seats": 148,
            "registration_open": True,
            "featured": True,
            "image": "/static/images/ai_future.png",
            "description": (
                "Join principal AI researchers and alumni founders for an in-depth seminar exploring "
                "reasoning models, tool-using agents, evaluation benchmarks, and career pathways in "
                "applied machine learning."
            ),
            "eligibility": "Open to all students, researchers, and faculty members.",
            "rules": [
                "Doors close 10 minutes after the keynote begins.",
                "Interactive Q&A cards will be collected digitally via EventEase.",
            ],
            "prizes": "Certificate of Participation & Research Reading Kit",
        },
        {
            "id": "EVT-107",
            "title": "GameVerse",
            "tagline": "Campus Esports & Intramural Arena Championship",
            "category": "Sports",
            "event_type": "Tournament",
            "date": "2027-02-20",
            "time": "10:00 AM - 08:00 PM",
            "venue": "Student Activity Arena & Sports Complex",
            "organizer": "Athletics & Esports Federation",
            "organizer_email": "sports@eventease.edu",
            "registration_deadline": "2027-02-17",
            "capacity": 80,
            "registered_count": 2,
            "available_seats": 78,
            "registration_open": True,
            "featured": False,
            "image": "/static/images/gameverse.png",
            "description": (
                "A high-energy tournament combining competitive Valorant and FIFA brackets alongside "
                "fast-paced futsal and table-tennis knockouts. Live shoutcasting, leaderboard displays, "
                "and grand finals on the main stage."
            ),
            "eligibility": "Open to all registered full-time students.",
            "rules": [
                "Players must report 20 minutes before their scheduled bracket match.",
                "Standard tournament fair-play and anti-cheat rules apply.",
            ],
            "prizes": "Championship Cup + Pro Gaming Peripherals",
        },
        {
            "id": "EVT-108",
            "title": "Designathon",
            "tagline": "UI/UX Product Design & Visual Storytelling Sprint",
            "category": "Arts and Photography",
            "event_type": "Competition",
            "date": "2027-02-27",
            "time": "09:30 AM - 05:00 PM",
            "venue": "Design Studio Loft, Block D",
            "organizer": "PixelCraft Design & Photography Collective",
            "organizer_email": "design@eventease.edu",
            "registration_deadline": "2027-02-24",
            "capacity": 60,
            "registered_count": 2,
            "available_seats": 58,
            "registration_open": True,
            "featured": False,
            "image": "/static/images/designathon.png",
            "description": (
                "Craft delightful user experiences, brand systems, and visual narratives from a surprise "
                "design prompt revealed at kickoff. Includes live portfolio critiques from senior product "
                "designers and an evening photography showcase."
            ),
            "eligibility": "Open to designers, developers, photographers, and creative thinkers.",
            "rules": [
                "All wireframes, illustrations, and prototypes must be original work created during the sprint.",
                "Submission requires a shareable prototype link and 3-slide case study.",
            ],
            "prizes": "Design Tablet + Featured Campus Exhibition Spot",
        },
        {
            "id": "EVT-109",
            "title": "Autumn Code Jam",
            "tagline": "Freshers & Sophomore Python Problem-Solving Sprint",
            "category": "Coding Competitions",
            "event_type": "Competition",
            "date": "2026-11-15",
            "time": "10:00 AM - 02:00 PM",
            "venue": "CS Lab 204, Block B",
            "organizer": "Python Users Group Campus",
            "organizer_email": "pyclub@eventease.edu",
            "registration_deadline": "2026-11-12",
            "capacity": 60,
            "registered_count": 2,
            "available_seats": 58,
            "registration_open": False,
            "featured": False,
            "image": "/static/images/codestorm.png",
            "description": (
                "An introductory algorithmic and Python problem-solving challenge designed to help students "
                "master clean functions, data structures, and rapid debugging under friendly time pressure."
            ),
            "eligibility": "First and second year students across all branches.",
            "rules": [
                "Standard Python 3 library only.",
                "Completed event archived for student dashboard history.",
            ],
            "prizes": "Certificate of Excellence & Python Swag Kit",
        },
    ]

    sample_students = [
        {
            "student_id": "STU2026001",
            "full_name": "Arun Rajkumar",
            "email": "arun@campus.edu",
            "password_hash": generate_password_hash("Student@123"),
            "department": "Computer Science",
            "year": "3rd Year",
            "phone": "+91 98765 43210",
            "created_at": "2026-10-05 10:15:00",
        },
        {
            "student_id": "STU2026002",
            "full_name": "Ananya Sharma",
            "email": "ananya@campus.edu",
            "password_hash": generate_password_hash("Student@123"),
            "department": "Data Science & AI",
            "year": "2nd Year",
            "phone": "+91 98765 11223",
            "created_at": "2026-10-12 14:30:00",
        },
        {
            "student_id": "STU2026003",
            "full_name": "Rohan Verma",
            "email": "rohan@campus.edu",
            "password_hash": generate_password_hash("Student@123"),
            "department": "Electronics & Communication",
            "year": "4th Year",
            "phone": "+91 98111 22334",
            "created_at": "2026-11-02 09:45:00",
        },
        {
            "student_id": "STU2026004",
            "full_name": "Meera Nair",
            "email": "meera@campus.edu",
            "password_hash": generate_password_hash("Student@123"),
            "department": "Design & Architecture",
            "year": "2nd Year",
            "phone": "+91 98222 33445",
            "created_at": "2026-11-18 16:20:00",
        },
    ]

    sample_registrations = [
        {
            "registration_id": "REG-20261015-A1B2",
            "event_id": "EVT-109",
            "event_title": "Autumn Code Jam",
            "event_category": "Coding Competitions",
            "event_date": "2026-11-15",
            "event_time": "10:00 AM - 02:00 PM",
            "event_venue": "CS Lab 204, Block B",
            "event_image": "/static/images/codestorm.png",
            "student_id": "STU2026001",
            "student_name": "Arun Rajkumar",
            "student_email": "arun@campus.edu",
            "department": "Computer Science",
            "year": "3rd Year",
            "phone": "+91 98765 43210",
            "registered_at": "2026-10-15 11:20:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261018-C3D4",
            "event_id": "EVT-109",
            "event_title": "Autumn Code Jam",
            "event_category": "Coding Competitions",
            "event_date": "2026-11-15",
            "event_time": "10:00 AM - 02:00 PM",
            "event_venue": "CS Lab 204, Block B",
            "event_image": "/static/images/codestorm.png",
            "student_id": "STU2026002",
            "student_name": "Ananya Sharma",
            "student_email": "ananya@campus.edu",
            "department": "Data Science & AI",
            "year": "2nd Year",
            "phone": "+91 98765 11223",
            "registered_at": "2026-10-18 15:10:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261104-E5F6",
            "event_id": "EVT-101",
            "event_title": "CodeStorm",
            "event_category": "Coding Competitions",
            "event_date": "2027-01-18",
            "event_time": "09:30 AM - 04:30 PM",
            "event_venue": "Turing Innovation Center, Block A",
            "event_image": "/static/images/codestorm.png",
            "student_id": "STU2026001",
            "student_name": "Arun Rajkumar",
            "student_email": "arun@campus.edu",
            "department": "Computer Science",
            "year": "3rd Year",
            "phone": "+91 98765 43210",
            "registered_at": "2026-11-04 10:05:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261108-G7H8",
            "event_id": "EVT-101",
            "event_title": "CodeStorm",
            "event_category": "Coding Competitions",
            "event_date": "2027-01-18",
            "event_time": "09:30 AM - 04:30 PM",
            "event_venue": "Turing Innovation Center, Block A",
            "event_image": "/static/images/codestorm.png",
            "student_id": "STU2026002",
            "student_name": "Ananya Sharma",
            "student_email": "ananya@campus.edu",
            "department": "Data Science & AI",
            "year": "2nd Year",
            "phone": "+91 98765 11223",
            "registered_at": "2026-11-08 13:45:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261112-J9K1",
            "event_id": "EVT-101",
            "event_title": "CodeStorm",
            "event_category": "Coding Competitions",
            "event_date": "2027-01-18",
            "event_time": "09:30 AM - 04:30 PM",
            "event_venue": "Turing Innovation Center, Block A",
            "event_image": "/static/images/codestorm.png",
            "student_id": "STU2026003",
            "student_name": "Rohan Verma",
            "student_email": "rohan@campus.edu",
            "department": "Electronics & Communication",
            "year": "4th Year",
            "phone": "+91 98111 22334",
            "registered_at": "2026-11-12 09:30:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261119-L2M3",
            "event_id": "EVT-102",
            "event_title": "TechNova",
            "event_category": "Technical Events",
            "event_date": "2027-01-25",
            "event_time": "10:00 AM - 06:00 PM",
            "event_venue": "Grand Main Auditorium",
            "event_image": "/static/images/technova.png",
            "student_id": "STU2026002",
            "student_name": "Ananya Sharma",
            "student_email": "ananya@campus.edu",
            "department": "Data Science & AI",
            "year": "2nd Year",
            "phone": "+91 98765 11223",
            "registered_at": "2026-11-19 17:00:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261124-N4P5",
            "event_id": "EVT-102",
            "event_title": "TechNova",
            "event_category": "Technical Events",
            "event_date": "2027-01-25",
            "event_time": "10:00 AM - 06:00 PM",
            "event_venue": "Grand Main Auditorium",
            "event_image": "/static/images/technova.png",
            "student_id": "STU2026003",
            "student_name": "Rohan Verma",
            "student_email": "rohan@campus.edu",
            "department": "Electronics & Communication",
            "year": "4th Year",
            "phone": "+91 98111 22334",
            "registered_at": "2026-11-24 11:25:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261127-Q6R7",
            "event_id": "EVT-102",
            "event_title": "TechNova",
            "event_category": "Technical Events",
            "event_date": "2027-01-25",
            "event_time": "10:00 AM - 06:00 PM",
            "event_venue": "Grand Main Auditorium",
            "event_image": "/static/images/technova.png",
            "student_id": "STU2026004",
            "student_name": "Meera Nair",
            "student_email": "meera@campus.edu",
            "department": "Design & Architecture",
            "year": "2nd Year",
            "phone": "+91 98222 33445",
            "registered_at": "2026-11-27 14:40:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261201-S8T9",
            "event_id": "EVT-103",
            "event_title": "InnovateX",
            "event_category": "Hackathons",
            "event_date": "2027-02-04",
            "event_time": "08:30 AM - Next Day 09:00 AM",
            "event_venue": "Atal Makerspace & Incubation Hub",
            "event_image": "/static/images/innovatex.png",
            "student_id": "STU2026001",
            "student_name": "Arun Rajkumar",
            "student_email": "arun@campus.edu",
            "department": "Computer Science",
            "year": "3rd Year",
            "phone": "+91 98765 43210",
            "registered_at": "2026-12-01 09:10:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261202-U1V2",
            "event_id": "EVT-103",
            "event_title": "InnovateX",
            "event_category": "Hackathons",
            "event_date": "2027-02-04",
            "event_time": "08:30 AM - Next Day 09:00 AM",
            "event_venue": "Atal Makerspace & Incubation Hub",
            "event_image": "/static/images/innovatex.png",
            "student_id": "STU2026004",
            "student_name": "Meera Nair",
            "student_email": "meera@campus.edu",
            "department": "Design & Architecture",
            "year": "2nd Year",
            "phone": "+91 98222 33445",
            "registered_at": "2026-12-02 12:00:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261203-W3X4",
            "event_id": "EVT-104",
            "event_title": "CyberShield",
            "event_category": "Workshops",
            "event_date": "2027-01-12",
            "event_time": "01:30 PM - 05:30 PM",
            "event_venue": "Security Operations Lab, Block C",
            "event_image": "/static/images/cybershield.png",
            "student_id": "STU2026002",
            "student_name": "Ananya Sharma",
            "student_email": "ananya@campus.edu",
            "department": "Data Science & AI",
            "year": "2nd Year",
            "phone": "+91 98765 11223",
            "registered_at": "2026-12-03 16:45:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261204-Y5Z6",
            "event_id": "EVT-104",
            "event_title": "CyberShield",
            "event_category": "Workshops",
            "event_date": "2027-01-12",
            "event_time": "01:30 PM - 05:30 PM",
            "event_venue": "Security Operations Lab, Block C",
            "event_image": "/static/images/cybershield.png",
            "student_id": "STU2026003",
            "student_name": "Rohan Verma",
            "student_email": "rohan@campus.edu",
            "department": "Electronics & Communication",
            "year": "4th Year",
            "phone": "+91 98111 22334",
            "registered_at": "2026-12-04 10:15:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261205-A7B8",
            "event_id": "EVT-104",
            "event_title": "CyberShield",
            "event_category": "Workshops",
            "event_date": "2027-01-12",
            "event_time": "01:30 PM - 05:30 PM",
            "event_venue": "Security Operations Lab, Block C",
            "event_image": "/static/images/cybershield.png",
            "student_id": "STU2026001",
            "student_name": "Arun Rajkumar",
            "student_email": "arun@campus.edu",
            "department": "Computer Science",
            "year": "3rd Year",
            "phone": "+91 98765 43210",
            "registered_at": "2026-12-05 11:30:00",
            "status": "Cancelled",
            "cancelled_at": "2026-12-06 09:00:00",
        },
        {
            "registration_id": "REG-20261206-C9D1",
            "event_id": "EVT-105",
            "event_title": "Campus Beats",
            "event_category": "Cultural Events",
            "event_date": "2027-02-14",
            "event_time": "05:00 PM - 10:30 PM",
            "event_venue": "Central Open-Air Amphitheater",
            "event_image": "/static/images/campus_beats.png",
            "student_id": "STU2026001",
            "student_name": "Arun Rajkumar",
            "student_email": "arun@campus.edu",
            "department": "Computer Science",
            "year": "3rd Year",
            "phone": "+91 98765 43210",
            "registered_at": "2026-12-06 18:10:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261207-E2F3",
            "event_id": "EVT-105",
            "event_title": "Campus Beats",
            "event_category": "Cultural Events",
            "event_date": "2027-02-14",
            "event_time": "05:00 PM - 10:30 PM",
            "event_venue": "Central Open-Air Amphitheater",
            "event_image": "/static/images/campus_beats.png",
            "student_id": "STU2026004",
            "student_name": "Meera Nair",
            "student_email": "meera@campus.edu",
            "department": "Design & Architecture",
            "year": "2nd Year",
            "phone": "+91 98222 33445",
            "registered_at": "2026-12-07 15:25:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261208-G4H5",
            "event_id": "EVT-106",
            "event_title": "AI Future",
            "event_category": "Seminars",
            "event_date": "2027-01-30",
            "event_time": "11:00 AM - 01:30 PM",
            "event_venue": "Ramanujan Seminar Hall",
            "event_image": "/static/images/ai_future.png",
            "student_id": "STU2026002",
            "student_name": "Ananya Sharma",
            "student_email": "ananya@campus.edu",
            "department": "Data Science & AI",
            "year": "2nd Year",
            "phone": "+91 98765 11223",
            "registered_at": "2026-12-08 10:50:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261209-J6K7",
            "event_id": "EVT-106",
            "event_title": "AI Future",
            "event_category": "Seminars",
            "event_date": "2027-01-30",
            "event_time": "11:00 AM - 01:30 PM",
            "event_venue": "Ramanujan Seminar Hall",
            "event_image": "/static/images/ai_future.png",
            "student_id": "STU2026003",
            "student_name": "Rohan Verma",
            "student_email": "rohan@campus.edu",
            "department": "Electronics & Communication",
            "year": "4th Year",
            "phone": "+91 98111 22334",
            "registered_at": "2026-12-09 13:15:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261209-L8M9",
            "event_id": "EVT-107",
            "event_title": "GameVerse",
            "event_category": "Sports",
            "event_date": "2027-02-20",
            "event_time": "10:00 AM - 08:00 PM",
            "event_venue": "Student Activity Arena & Sports Complex",
            "event_image": "/static/images/gameverse.png",
            "student_id": "STU2026001",
            "student_name": "Arun Rajkumar",
            "student_email": "arun@campus.edu",
            "department": "Computer Science",
            "year": "3rd Year",
            "phone": "+91 98765 43210",
            "registered_at": "2026-12-09 19:00:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261210-N1P2",
            "event_id": "EVT-107",
            "event_title": "GameVerse",
            "event_category": "Sports",
            "event_date": "2027-02-20",
            "event_time": "10:00 AM - 08:00 PM",
            "event_venue": "Student Activity Arena & Sports Complex",
            "event_image": "/static/images/gameverse.png",
            "student_id": "STU2026003",
            "student_name": "Rohan Verma",
            "student_email": "rohan@campus.edu",
            "department": "Electronics & Communication",
            "year": "4th Year",
            "phone": "+91 98111 22334",
            "registered_at": "2026-12-10 11:05:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261210-Q3R4",
            "event_id": "EVT-108",
            "event_title": "Designathon",
            "event_category": "Arts and Photography",
            "event_date": "2027-02-27",
            "event_time": "09:30 AM - 05:00 PM",
            "event_venue": "Design Studio Loft, Block D",
            "event_image": "/static/images/designathon.png",
            "student_id": "STU2026004",
            "student_name": "Meera Nair",
            "student_email": "meera@campus.edu",
            "department": "Design & Architecture",
            "year": "2nd Year",
            "phone": "+91 98222 33445",
            "registered_at": "2026-12-10 15:40:00",
            "status": "Confirmed",
        },
        {
            "registration_id": "REG-20261210-S5T6",
            "event_id": "EVT-108",
            "event_title": "Designathon",
            "event_category": "Arts and Photography",
            "event_date": "2027-02-27",
            "event_time": "09:30 AM - 05:00 PM",
            "event_venue": "Design Studio Loft, Block D",
            "event_image": "/static/images/designathon.png",
            "student_id": "STU2026002",
            "student_name": "Ananya Sharma",
            "student_email": "ananya@campus.edu",
            "department": "Data Science & AI",
            "year": "2nd Year",
            "phone": "+91 98765 11223",
            "registered_at": "2026-12-10 17:12:00",
            "status": "Confirmed",
        },
    ]

    for ev in sample_events:
        confirmed_cnt = sum(
            1 for r in sample_registrations if r["event_id"] == ev["id"] and r["status"] == "Confirmed"
        )
        ev["registered_count"] = confirmed_cnt
        ev["available_seats"] = max(0, ev["capacity"] - confirmed_cnt)

    if using_mongodb():
        ev_res = db.events.insert_many(sample_events)
        stu_res = db.students.insert_many(sample_students)

        ev_oids = {ev["id"]: oid for ev, oid in zip(sample_events, ev_res.inserted_ids)}
        stu_oids = {stu["student_id"]: oid for stu, oid in zip(sample_students, stu_res.inserted_ids)}

        for reg in sample_registrations:
            reg["event_oid"] = ev_oids.get(reg["event_id"])
            reg["student_oid"] = stu_oids.get(reg["student_id"])

        db.registrations.insert_many(sample_registrations)
    else:
        with sqlite_store.get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for stu in sample_students:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO students (student_id, full_name, email, password_hash, department, year, phone, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        stu["student_id"],
                        stu["full_name"],
                        stu["email"],
                        stu["password_hash"],
                        stu["department"],
                        stu["year"],
                        stu["phone"],
                        stu["created_at"],
                    ),
                )
            import json as _json
            for ev in sample_events:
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
                        ev["id"],
                        ev["title"],
                        ev["tagline"],
                        ev["category"],
                        ev["event_type"],
                        ev["date"],
                        ev["time"],
                        ev["venue"],
                        ev["organizer"],
                        ev["organizer_email"],
                        ev["registration_deadline"],
                        ev["capacity"],
                        ev["registered_count"],
                        ev["available_seats"],
                        1 if ev["registration_open"] else 0,
                        1 if ev["featured"] else 0,
                        ev["image"],
                        ev["description"],
                        ev["eligibility"],
                        _json.dumps(ev["rules"]),
                        ev["prizes"],
                    ),
                )
            for reg in sample_registrations:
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
                        reg["event_id"],
                        reg["student_id"],
                        reg["event_title"],
                        reg["event_category"],
                        reg["event_date"],
                        reg["event_time"],
                        reg["event_venue"],
                        reg["event_image"],
                        reg["student_name"],
                        reg["student_email"],
                        reg["department"],
                        reg["year"],
                        reg["phone"],
                        reg["registered_at"],
                        reg["status"],
                        reg.get("cancelled_at"),
                    ),
                )
            conn.execute("COMMIT")

    append_activity_log(
        "SEED_DATA",
        actor="system",
        details=f"Seeded {len(sample_events)} events, {len(sample_students)} students, {len(sample_registrations)} registrations.",
    )
