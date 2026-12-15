"""Configuration settings for EventEase Campus Event Registration System."""

from datetime import timedelta
import os
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

# Load local .env variables when running locally (no-op on Vercel if env vars are already injected)
load_dotenv()


class Config:
    """Application configuration driven by environment variables."""

    BASE_DIR = os.path.abspath(os.path.dirname(__file__))
    DATA_DIR = os.path.join(BASE_DIR, "data")
    EXPORTS_DIR = os.path.join(BASE_DIR, "exports")
    PARTICIPANT_EXPORTS_DIR = os.path.join(EXPORTS_DIR, "participant_lists")

    # Legacy JSON/TXT paths (retained for offline backup & data migration script)
    STUDENTS_FILE = os.path.join(DATA_DIR, "students.json")
    EVENTS_FILE = os.path.join(DATA_DIR, "events.json")
    REGISTRATIONS_FILE = os.path.join(DATA_DIR, "registrations.json")
    CATEGORIES_FILE = os.path.join(DATA_DIR, "categories.txt")
    ACTIVITY_LOG_FILE = os.path.join(DATA_DIR, "activity_log.txt")
    CONTACT_LOG_FILE = os.path.join(DATA_DIR, "contact_messages.txt")

    # MongoDB Atlas configuration
    MONGODB_URI = os.environ.get("MONGODB_URI", "").strip()
    MONGODB_DATABASE = os.environ.get("MONGODB_DATABASE", "eventease").strip() or "eventease"

    # Flask session & security
    SECRET_KEY = (
        os.environ.get("SECRET_KEY")
        or os.environ.get("EVENTEASE_SECRET_KEY")
        or "eventease-dev-secret-key-change-in-production"
    )
    PERMANENT_SESSION_LIFETIME = timedelta(hours=6)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = bool(os.environ.get("VERCEL") or os.environ.get("SESSION_COOKIE_SECURE") == "true")

    # Admin credentials (role-based access control via environment variables)
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME") or os.environ.get("EVENTEASE_ADMIN_USER", "admin")
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL") or os.environ.get("EVENTEASE_ADMIN_EMAIL", "admin@eventease.edu")
    _ADMIN_PASS_HASH = os.environ.get("ADMIN_PASSWORD_HASH") or os.environ.get("EVENTEASE_ADMIN_PASS_HASH")
    _ADMIN_PASS_PLAIN = os.environ.get("ADMIN_PASSWORD", "Admin@123")
    ADMIN_PASSWORD_HASH = _ADMIN_PASS_HASH or generate_password_hash(_ADMIN_PASS_PLAIN)

    # Live Email & OTP Configuration (never hardcode credentials)
    EMAIL_PROVIDER = os.environ.get("EMAIL_PROVIDER", "").strip().lower()
    SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587") or 587)
    SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "").strip()
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    EMAIL_FROM = os.environ.get("EMAIL_FROM", "").strip()
    EMAIL_API_KEY = os.environ.get("EMAIL_API_KEY", "").strip()

    OTP_EXPIRY_SECONDS = int(os.environ.get("OTP_EXPIRY_SECONDS", "300") or 300)
    OTP_RESEND_COOLDOWN_SECONDS = int(os.environ.get("OTP_RESEND_COOLDOWN_SECONDS", "60") or 60)
    OTP_MAX_ATTEMPTS = int(os.environ.get("OTP_MAX_ATTEMPTS", "5") or 5)

    DEFAULT_CATEGORIES = [
        "Technical Events",
        "Coding Competitions",
        "Hackathons",
        "Cultural Events",
        "Sports",
        "Workshops",
        "Seminars",
        "Arts and Photography",
    ]
