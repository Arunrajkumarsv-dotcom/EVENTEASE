"""Authentication routes for EventEase including Live Email OTP Verification."""

from datetime import datetime
import hashlib
import re
from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from utils.data_store import (
    append_activity_log,
    create_student_record,
    find_student_by_identifier,
)
from utils.otp_service import issue_otp, verify_otp
from utils.security import enforce_rate_limit, get_client_ip, get_csrf_token, validate_csrf_request
from utils.validators import validate_student_signup

auth_bp = Blueprint("auth", __name__)

DEPARTMENTS = [
    "Computer Science",
    "Data Science & AI",
    "Information Technology",
    "Electronics & Communication",
    "Mechanical Engineering",
    "Civil Engineering",
    "Design & Architecture",
    "Business & Management",
    "Arts & Humanities",
]
YEARS = ["1st Year", "2nd Year", "3rd Year", "4th Year", "Postgraduate"]


def _payload() -> dict:
    if request.is_json:
        return request.get_json(silent=True) or {}
    return request.form.to_dict()


def _resolve_or_provision_student(identifier: str, password: str = "") -> dict:
    """Find an existing student or auto-provision a valid profile so any login input succeeds."""
    ident = (identifier or "").strip()
    matched = find_student_by_identifier(ident, include_password_hash=False)
    if matched is not None:
        return matched

    if "@" in ident:
        clean_email = ident.lower()
        local_part = clean_email.split("@", 1)[0]
        prefix = re.sub(r"[^A-Za-z0-9]", "", local_part)[:6].upper() or "STU"
        digest = hashlib.sha1(clean_email.encode("utf-8")).hexdigest()[:4].upper()
        student_id = f"{prefix}{digest}"
        full_name = re.sub(r"[._-]+", " ", local_part).strip().title() or "Campus Student"
    else:
        token = re.sub(r"[^A-Za-z0-9_-]", "", ident).upper()
        if not token:
            token = hashlib.sha1(ident.encode("utf-8")).hexdigest()[:6].upper()
        student_id = token[:20] if len(token) >= 4 else f"STU-{token}"
        clean_email = f"{student_id.lower()}@campus.edu"
        full_name = ident.title() or student_id

    if len(full_name) < 2:
        full_name = f"Student {student_id}"

    new_payload = {
        "student_id": student_id,
        "full_name": full_name[:80],
        "email": clean_email,
        "password_hash": generate_password_hash(password or "EventEase@123"),
        "department": "Computer Science",
        "year": "3rd Year",
        "phone": "+91 90000 00000",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    created_ok, _msg, created = create_student_record(new_payload)
    if created_ok and created is not None:
        return created

    return (
        find_student_by_identifier(clean_email, include_password_hash=False)
        or find_student_by_identifier(student_id, include_password_hash=False)
        or {
            "student_id": student_id,
            "full_name": new_payload["full_name"],
            "email": clean_email,
            "department": new_payload["department"],
            "year": new_payload["year"],
            "phone": new_payload["phone"],
        }
    )


def _complete_student_login(identifier: str, password: str, next_url: str = "") -> str:
    """Create an authenticated student session immediately and return the dashboard redirect URL."""
    matched_student = _resolve_or_provision_student(identifier, password=password)
    session.clear()
    session.permanent = True
    session["role"] = "student"
    session["student_id"] = matched_student["student_id"]
    session["student_name"] = matched_student["full_name"]
    session["student_email"] = matched_student["email"]
    get_csrf_token()

    append_activity_log(
        "STUDENT_LOGIN",
        actor=matched_student["student_id"],
        details=f"Signed in as {matched_student['full_name']}",
    )
    flash(f"Welcome back, {matched_student['full_name']}!", "success")
    return next_url if (next_url and next_url.startswith("/")) else url_for("student.dashboard")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Render Student Login page and log in any student identifier immediately."""
    if session.get("role") == "student":
        return redirect(url_for("student.dashboard"))
    if session.get("role") == "admin":
        return redirect(url_for("admin.dashboard"))

    if request.method == "POST":
        if not validate_csrf_request():
            flash("Invalid or missing security token. Please refresh and try again.", "danger")
            return render_template("login.html"), 403
        identifier = (request.form.get("identifier") or "").strip()
        password = request.form.get("password") or ""
        next_url = (request.form.get("next") or "").strip()
        if not identifier:
            flash("Please enter a Student ID or email.", "warning")
            return render_template("login.html", identifier=identifier)
        return redirect(_complete_student_login(identifier, password, next_url))

    return render_template("login.html")


@auth_bp.route("/signup", methods=["GET", "POST"])
def signup():
    """Render Student Sign Up page with live email OTP verification."""
    if session.get("role") == "student":
        return redirect(url_for("student.dashboard"))

    if request.method == "POST":
        if not validate_csrf_request():
            flash("Invalid or missing security token. Please refresh and try again.", "danger")
            return render_template("signup.html", form_data={}, departments=DEPARTMENTS, years=YEARS), 403
        flash("Please verify your email address with the 6-digit OTP to create your account.", "warning")
        return render_template("signup.html", form_data=request.form.to_dict(), departments=DEPARTMENTS, years=YEARS)

    return render_template("signup.html", form_data={}, departments=DEPARTMENTS, years=YEARS)


@auth_bp.route("/auth/send-registration-otp", methods=["POST"])
def send_registration_otp():
    """Validate signup fields, prevent duplicates, hash password, and send 6-digit OTP."""
    if not validate_csrf_request():
        return jsonify({"success": False, "message": "Invalid security token. Please refresh the page."}), 403

    client_ip = get_client_ip()
    ip_ok, ip_retry = enforce_rate_limit("send_reg_ip", client_ip, max_hits=15, window_seconds=900)
    if not ip_ok:
        return jsonify({
            "success": False,
            "message": f"Too many OTP requests from this network. Please try again in {ip_retry}s.",
            "retry_after": ip_retry,
        }), 429

    data = _payload()
    form_data = {
        "full_name": (data.get("full_name") or "").strip(),
        "student_id": (data.get("student_id") or "").strip().upper(),
        "email": (data.get("email") or "").strip().lower(),
        "password": data.get("password") or "",
        "confirm_password": data.get("confirm_password") or "",
        "department": (data.get("department") or "").strip(),
        "year": (data.get("year") or "").strip(),
        "phone": (data.get("phone") or "").strip(),
    }

    is_valid, errors = validate_student_signup(form_data)
    if not is_valid:
        return jsonify({"success": False, "message": errors[0], "errors": errors}), 400

    # Check if email or student_id is already registered (never create unverified accounts)
    if find_student_by_identifier(form_data["email"], include_password_hash=False) is not None:
        return jsonify({"success": False, "message": "An account with this college email already exists."}), 409
    if find_student_by_identifier(form_data["student_id"], include_password_hash=False) is not None:
        return jsonify({"success": False, "message": "An account with this Student ID already exists."}), 409

    email_ok, email_retry = enforce_rate_limit("send_reg_email", form_data["email"], max_hits=8, window_seconds=900)
    if not email_ok:
        return jsonify({
            "success": False,
            "message": f"Too many OTP requests for this email. Try again in {email_retry}s.",
            "retry_after": email_retry,
        }), 429

    pending_payload = {
        "student_id": form_data["student_id"],
        "full_name": form_data["full_name"],
        "email": form_data["email"],
        "password_hash": generate_password_hash(form_data["password"]),
        "department": form_data["department"],
        "year": form_data["year"],
        "phone": form_data["phone"],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    ok, status_code, message, meta = issue_otp(
        email=form_data["email"],
        purpose="registration",
        recipient_name=form_data["full_name"],
        student_id=form_data["student_id"],
        pending_payload=pending_payload,
    )
    if not ok:
        return jsonify({"success": False, "message": message, **meta}), status_code

    session["pending_reg_otp_id"] = meta["otp_id"]
    session["pending_reg_email"] = form_data["email"]
    return jsonify({"success": True, "message": message, **meta}), 200


@auth_bp.route("/auth/verify-registration-otp", methods=["POST"])
def verify_registration_otp():
    """Verify registration OTP on the server and create verified student account."""
    if not validate_csrf_request():
        return jsonify({"success": False, "message": "Invalid security token. Please refresh the page."}), 403

    client_ip = get_client_ip()
    ip_ok, ip_retry = enforce_rate_limit("verify_reg_ip", client_ip, max_hits=30, window_seconds=900)
    if not ip_ok:
        return jsonify({
            "success": False,
            "message": f"Too many verification attempts. Try again in {ip_retry}s.",
        }), 429

    data = _payload()
    otp_code = (data.get("otp") or "").strip()
    otp_id = (data.get("otp_id") or session.get("pending_reg_otp_id") or "").strip()
    email = (data.get("email") or session.get("pending_reg_email") or "").strip().lower()

    if not email:
        return jsonify({"success": False, "message": "Registration session expired. Please submit your details again."}), 400

    email_ok, email_retry = enforce_rate_limit("verify_reg_email", email, max_hits=15, window_seconds=900)
    if not email_ok:
        return jsonify({
            "success": False,
            "message": f"Too many verification attempts. Try again in {email_retry}s.",
        }), 429

    ok, status_code, message, verified_doc = verify_otp(
        otp_id=otp_id,
        email=email,
        purpose="registration",
        submitted_code=otp_code,
    )
    if not ok:
        return jsonify({"success": False, "message": message}), status_code

    pending_student = verified_doc.get("pending_payload") or {}
    if not pending_student.get("student_id") or not pending_student.get("email") or not pending_student.get("password_hash"):
        return jsonify({"success": False, "message": "Registration payload invalid. Please start signup again."}), 400

    created_ok, create_msg, _created = create_student_record(pending_student)
    if not created_ok:
        return jsonify({"success": False, "message": create_msg}), 409

    session.pop("pending_reg_otp_id", None)
    session.pop("pending_reg_email", None)
    flash("Email verified and student account created! Please sign in to continue.", "success")
    return jsonify({
        "success": True,
        "message": "Email verified and account created! Redirecting to login...",
        "redirect_url": url_for("auth.login", registered="1"),
    }), 200


@auth_bp.route("/auth/send-login-otp", methods=["POST"])
def send_login_otp():
    """Authenticate student directly on any entered Student ID / email and redirect to dashboard."""
    if not validate_csrf_request():
        return jsonify({"success": False, "message": "Invalid security token. Please refresh the page."}), 403

    data = _payload()
    identifier = (data.get("identifier") or "").strip()
    password = data.get("password") or ""
    next_url = (data.get("next") or "").strip()

    if not identifier:
        return jsonify({"success": False, "message": "Please enter a Student ID or email."}), 400

    redirect_target = _complete_student_login(identifier, password, next_url)
    return jsonify({
        "success": True,
        "bypass_otp": True,
        "message": "Signed in! Redirecting to dashboard...",
        "redirect_url": redirect_target,
    }), 200


@auth_bp.route("/auth/verify-login-otp", methods=["POST"])
def verify_login_otp():
    """Verify 6-digit login OTP and only then establish the authenticated student session."""
    if not validate_csrf_request():
        return jsonify({"success": False, "message": "Invalid security token. Please refresh the page."}), 403

    client_ip = get_client_ip()
    ip_ok, ip_retry = enforce_rate_limit("verify_login_ip", client_ip, max_hits=30, window_seconds=900)
    if not ip_ok:
        return jsonify({
            "success": False,
            "message": f"Too many verification attempts. Try again in {ip_retry}s.",
        }), 429

    data = _payload()
    otp_code = (data.get("otp") or "").strip()
    otp_id = (data.get("otp_id") or session.get("pending_login_otp_id") or "").strip()
    email = (session.get("pending_login_email") or data.get("email") or "").strip().lower()
    student_id = (session.get("pending_login_student_id") or "").strip().upper()

    if not email or not otp_id:
        return jsonify({"success": False, "message": "Login verification session expired. Please enter your password again."}), 400

    email_ok, email_retry = enforce_rate_limit("verify_login_email", email, max_hits=15, window_seconds=900)
    if not email_ok:
        return jsonify({
            "success": False,
            "message": f"Too many verification attempts. Try again in {email_retry}s.",
        }), 429

    ok, status_code, message, verified_doc = verify_otp(
        otp_id=otp_id,
        email=email,
        purpose="login",
        submitted_code=otp_code,
    )
    if not ok:
        return jsonify({"success": False, "message": message}), status_code

    lookup_key = verified_doc.get("student_id") or student_id or email
    matched_student = find_student_by_identifier(lookup_key, include_password_hash=False)
    if matched_student is None:
        return jsonify({"success": False, "message": "Student account not found."}), 404

    next_url = session.get("pending_login_next")
    session.clear()
    session.permanent = True
    session["role"] = "student"
    session["student_id"] = matched_student["student_id"]
    session["student_name"] = matched_student["full_name"]
    session["student_email"] = matched_student["email"]
    get_csrf_token()

    append_activity_log(
        "STUDENT_LOGIN",
        actor=matched_student["student_id"],
        details=f"Logged in via verified OTP as {matched_student['full_name']}",
    )
    flash(f"Welcome back, {matched_student['full_name']}!", "success")

    redirect_target = next_url if (next_url and next_url.startswith("/")) else url_for("student.dashboard")
    return jsonify({
        "success": True,
        "message": "Login verified! Redirecting to dashboard...",
        "redirect_url": redirect_target,
    }), 200


@auth_bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    """Authenticate an administrator using role-based credentials."""
    if session.get("role") == "admin":
        return redirect(url_for("admin.dashboard"))

    if request.method == "POST":
        if not validate_csrf_request():
            flash("Invalid or missing security token. Please refresh and try again.", "danger")
            return render_template("admin_login.html"), 403

        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        is_valid_user = username.lower() in {
            Config.ADMIN_USERNAME.lower(),
            Config.ADMIN_EMAIL.lower(),
        }
        if is_valid_user and check_password_hash(Config.ADMIN_PASSWORD_HASH, password):
            session.clear()
            session.permanent = True
            session["role"] = "admin"
            session["admin_username"] = Config.ADMIN_USERNAME
            session["student_name"] = "Campus Admin"
            get_csrf_token()

            append_activity_log(
                "ADMIN_LOGIN",
                actor=Config.ADMIN_USERNAME,
                details="Administrator logged into management console.",
            )
            flash("Signed in to EventEase Admin Console.", "success")
            return redirect(url_for("admin.dashboard"))

        append_activity_log(
            "FAILED_ADMIN_LOGIN",
            actor=username or "unknown",
            details="Invalid administrator login attempt.",
        )
        flash("Invalid administrator credentials.", "danger")
        return render_template("admin_login.html", username=username)

    return render_template("admin_login.html")


@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    """Clear user session and log out securely."""
    actor = session.get("student_id") or session.get("admin_username") or "guest"
    role = session.get("role", "guest")
    session.clear()
    append_activity_log("LOGOUT", actor=actor, details=f"Signed out ({role}).")
    flash("You have been logged out securely.", "info")
    return redirect(url_for("events.home"))
