"""Authentication routes for Student Login, Sign Up, Admin Login, and Logout."""

from datetime import datetime
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from utils.data_store import (
    append_activity_log,
    create_student_record,
    find_student_by_identifier,
)
from utils.validators import validate_student_signup

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate a student using Student ID or college email and password."""
    if session.get("role") == "student":
        return redirect(url_for("student.dashboard"))
    if session.get("role") == "admin":
        return redirect(url_for("admin.dashboard"))

    if request.method == "POST":
        identifier = (request.form.get("identifier") or "").strip()
        password = request.form.get("password") or ""

        if not identifier or not password:
            flash("Please enter your Student ID / email and password.", "danger")
            return render_template("login.html", identifier=identifier)

        matched_student = find_student_by_identifier(identifier, include_password_hash=True)

        if matched_student and check_password_hash(matched_student.get("password_hash", ""), password):
            session.clear()
            session.permanent = True
            session["role"] = "student"
            session["student_id"] = matched_student["student_id"]
            session["student_name"] = matched_student["full_name"]
            session["student_email"] = matched_student["email"]

            append_activity_log(
                "STUDENT_LOGIN",
                actor=matched_student["student_id"],
                details=f"Logged in as {matched_student['full_name']}",
            )
            flash(f"Welcome back, {matched_student['full_name']}!", "success")
            next_url = request.args.get("next")
            if next_url and next_url.startswith("/"):
                return redirect(next_url)
            return redirect(url_for("student.dashboard"))

        append_activity_log(
            "FAILED_LOGIN",
            actor=identifier,
            details="Invalid student login credentials.",
        )
        flash("Invalid Student ID/email or password. Please try again.", "danger")
        return render_template("login.html", identifier=identifier)

    return render_template("login.html")


@auth_bp.route("/signup", methods=["GET", "POST"])
def signup():
    """Register a new student account and store it in MongoDB students collection."""
    if session.get("role") == "student":
        return redirect(url_for("student.dashboard"))

    departments = [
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
    years = ["1st Year", "2nd Year", "3rd Year", "4th Year", "Postgraduate"]

    if request.method == "POST":
        form_data = {
            "full_name": (request.form.get("full_name") or "").strip(),
            "student_id": (request.form.get("student_id") or "").strip().upper(),
            "email": (request.form.get("email") or "").strip().lower(),
            "password": request.form.get("password") or "",
            "confirm_password": request.form.get("confirm_password") or "",
            "department": (request.form.get("department") or "").strip(),
            "year": (request.form.get("year") or "").strip(),
            "phone": (request.form.get("phone") or "").strip(),
        }

        is_valid, errors = validate_student_signup(form_data)
        if not is_valid:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "signup.html",
                form_data=form_data,
                departments=departments,
                years=years,
            )

        new_student = {
            "student_id": form_data["student_id"],
            "full_name": form_data["full_name"],
            "email": form_data["email"],
            "password_hash": generate_password_hash(form_data["password"]),
            "department": form_data["department"],
            "year": form_data["year"],
            "phone": form_data["phone"],
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        success, message, created = create_student_record(new_student)
        if not success:
            flash(message, "danger")
            return render_template(
                "signup.html",
                form_data=form_data,
                departments=departments,
                years=years,
            )

        session.clear()
        session.permanent = True
        session["role"] = "student"
        session["student_id"] = created["student_id"]
        session["student_name"] = created["full_name"]
        session["student_email"] = created["email"]

        flash("Your EventEase student account is ready! Welcome aboard.", "success")
        return redirect(url_for("student.dashboard"))

    return render_template("signup.html", form_data={}, departments=departments, years=years)


@auth_bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    """Authenticate an administrator using role-based credentials."""
    if session.get("role") == "admin":
        return redirect(url_for("admin.dashboard"))

    if request.method == "POST":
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
