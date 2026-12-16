"""Comprehensive test suite for EventEase (MongoDB, SQLite, Migration, and Live OTP Auth)."""

import csv
from datetime import datetime, timedelta, timezone
import io
import json
import os
import re
import tempfile
import unittest

import mongomock

from app import create_app
from migrate_to_mongodb import run_migration
from utils import sqlite_store


def _extract_csrf(html_bytes: bytes) -> str:
    match = re.search(rb'<meta name="csrf-token" content="([^"]+)"', html_bytes)
    return match.group(1).decode("utf-8") if match else ""


class _OTPTestHelpers:
    """Shared OTP + CSRF helper methods for MongoDB and SQLite test suites."""

    def _make_email_capture(self, should_succeed=True):
        sent = []

        def _sender(to_email, subject, otp_code, purpose, text_body, html_body):
            if not should_succeed:
                return False, "SMTP connection refused"
            sent.append({
                "to": to_email,
                "subject": subject,
                "otp": otp_code,
                "purpose": purpose,
                "text": text_body,
                "html": html_body,
            })
            return True, "Verification code sent to your email."

        return sent, _sender

    def _get_csrf(self, path="/login") -> str:
        res = self.client.get(path)
        return _extract_csrf(res.data)

    def _login_student_via_otp(self, identifier="STU2026001", password="Student@123"):
        csrf = self._get_csrf("/login")
        res1 = self.client.post(
            "/auth/send-login-otp",
            json={"identifier": identifier, "password": password},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res1.status_code, 200, res1.data)
        payload1 = res1.get_json()
        self.assertTrue(payload1["success"])
        self.assertNotIn("otp", payload1)

        # Ensure session is NOT authenticated before OTP verification
        dash_before = self.client.get("/student/dashboard", follow_redirects=False)
        self.assertEqual(dash_before.status_code, 302)

        otp_code = self.sent_emails[-1]["otp"]
        res2 = self.client.post(
            "/auth/verify-login-otp",
            json={"otp": otp_code, "otp_id": payload1["otp_id"]},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res2.status_code, 200, res2.data)
        return self.client.get(res2.get_json()["redirect_url"], follow_redirects=True)

    def _login_admin(self, username="admin", password="Admin@123"):
        csrf = self._get_csrf("/admin/login")
        return self.client.post(
            "/admin/login",
            data={"username": username, "password": password, "csrf_token": csrf},
            follow_redirects=True,
        )


class EventEaseMongoTestCase(unittest.TestCase, _OTPTestHelpers):
    """End-to-end verification using an isolated mongomock client per test."""

    def setUp(self):
        self.mongo_client = mongomock.MongoClient()
        self.sent_emails, email_sender = self._make_email_capture(should_succeed=True)
        self.test_config = {
            "TESTING": True,
            "MONGO_CLIENT": self.mongo_client,
            "MONGODB_DATABASE": "eventease_test",
            "SECRET_KEY": "test-secret-key",
            "EMAIL_SENDER": email_sender,
        }
        self.app = create_app(self.test_config)
        self.client = self.app.test_client()
        self.db = self.mongo_client["eventease_test"]

    def test_public_pages_render_from_mongodb(self):
        """All public routes load with HTTP 200 backed by MongoDB collections."""
        for route in ["/", "/explore", "/events/EVT-101", "/login", "/signup", "/admin/login"]:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Route {route} failed")

        res_404 = self.client.get("/nonexistent-route")
        self.assertEqual(res_404.status_code, 404)

    def test_registration_otp_full_lifecycle_and_security(self):
        """Test signup OTP, plaintext-free DB, duplicates, wrong OTP, max attempts, expiry, resend, cooldown, replay, and email failure."""
        csrf = self._get_csrf("/signup")
        signup_payload = {
            "full_name": "Kavya Menon",
            "student_id": "STU2026999",
            "email": "kavya@campus.edu",
            "phone": "+91 99999 88888",
            "department": "Computer Science",
            "year": "2nd Year",
            "password": "Password123",
            "confirm_password": "Password123",
        }

        # 0. Missing CSRF token rejected
        res_nocsrf = self.client.post("/auth/send-registration-otp", json=signup_payload)
        self.assertEqual(res_nocsrf.status_code, 403)

        # 7 & 8. Duplicate email & duplicate student_id blocked before sending OTP
        dup_email_payload = {**signup_payload, "email": "arun@campus.edu"}
        res_dup_email = self.client.post(
            "/auth/send-registration-otp",
            json=dup_email_payload,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_dup_email.status_code, 409)

        dup_sid_payload = {**signup_payload, "student_id": "STU2026001"}
        res_dup_sid = self.client.post(
            "/auth/send-registration-otp",
            json=dup_sid_payload,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_dup_sid.status_code, 409)

        # 13. Email delivery failure does not pretend OTP was sent or keep active OTP
        _, failing_sender = self._make_email_capture(should_succeed=False)
        self.app.config["EMAIL_SENDER"] = failing_sender
        res_fail_mail = self.client.post(
            "/auth/send-registration-otp",
            json=signup_payload,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_fail_mail.status_code, 502)
        self.assertIsNone(self.db.students.find_one({"student_id": "STU2026999"}))
        _, working_sender = self._make_email_capture(should_succeed=True)
        self.sent_emails = []

        def _capture(to_email, subject, otp_code, purpose, text_body, html_body):
            self.sent_emails.append({"to": to_email, "otp": otp_code, "subject": subject, "html": html_body})
            return True, "Sent"

        self.app.config["EMAIL_SENDER"] = _capture

        # 1. Send registration OTP -> account NOT yet created; OTP NOT stored plaintext
        res_send = self.client.post(
            "/auth/send-registration-otp",
            json=signup_payload,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_send.status_code, 200)
        send_data = res_send.get_json()
        otp_id = send_data["otp_id"]
        first_otp = self.sent_emails[-1]["otp"]
        self.assertEqual(len(first_otp), 6)
        self.assertIn("Your EventEase Verification Code", self.sent_emails[-1]["subject"])
        self.assertIn(first_otp, self.sent_emails[-1]["html"])
        self.assertIsNone(self.db.students.find_one({"student_id": "STU2026999"}))

        stored_otp_doc = self.db.otp_records.find_one({"otp_id": otp_id})
        self.assertNotEqual(stored_otp_doc["otp_hash"], first_otp)
        self.assertNotIn(first_otp, json.dumps(stored_otp_doc, default=str))

        # 5. Resend cooldown enforced within 60 seconds
        res_cooldown = self.client.post(
            "/auth/send-registration-otp",
            json=signup_payload,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_cooldown.status_code, 429)
        self.assertIn("retry_after", res_cooldown.get_json())

        # 4. Resend after cooldown -> invalidates previous OTP and issues new OTP
        self.db.otp_records.update_one(
            {"otp_id": otp_id},
            {"$set": {"last_sent_at": (datetime.now(timezone.utc) - timedelta(seconds=65)).isoformat()}},
        )
        res_resend = self.client.post(
            "/auth/send-registration-otp",
            json=signup_payload,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_resend.status_code, 200)
        new_otp_id = res_resend.get_json()["otp_id"]
        second_otp = self.sent_emails[-1]["otp"]
        self.assertTrue(self.db.otp_records.find_one({"otp_id": otp_id})["invalidated"])

        # Old OTP cannot be used
        res_old = self.client.post(
            "/auth/verify-registration-otp",
            json={"otp": first_otp, "otp_id": otp_id, "email": "kavya@campus.edu"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_old.status_code, 400)

        # 2 & 6. Wrong OTP increments attempts up to max 5, then locks
        wrong_otp = "000000" if second_otp != "000000" else "999999"
        for i in range(4):
            r_bad = self.client.post(
                "/auth/verify-registration-otp",
                json={"otp": wrong_otp, "otp_id": new_otp_id, "email": "kavya@campus.edu"},
                headers={"X-CSRF-Token": csrf},
            )
            self.assertEqual(r_bad.status_code, 400)
        r_max = self.client.post(
            "/auth/verify-registration-otp",
            json={"otp": wrong_otp, "otp_id": new_otp_id, "email": "kavya@campus.edu"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(r_max.status_code, 429)
        self.assertTrue(self.db.otp_records.find_one({"otp_id": new_otp_id})["invalidated"])

        # 3. Expired OTP rejected
        self.db.otp_records.update_one(
            {"otp_id": new_otp_id},
            {"$set": {"last_sent_at": (datetime.now(timezone.utc) - timedelta(seconds=65)).isoformat()}},
        )
        res_resend2 = self.client.post(
            "/auth/send-registration-otp",
            json=signup_payload,
            headers={"X-CSRF-Token": csrf},
        )
        third_id = res_resend2.get_json()["otp_id"]
        third_otp = self.sent_emails[-1]["otp"]
        self.db.otp_records.update_one(
            {"otp_id": third_id},
            {"$set": {"expires_at": (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()}},
        )
        res_expired = self.client.post(
            "/auth/verify-registration-otp",
            json={"otp": third_otp, "otp_id": third_id, "email": "kavya@campus.edu"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_expired.status_code, 400)
        self.assertIn(b"expired", res_expired.data.lower())

        # Re-issue fresh OTP and verify successfully -> creates student & redirects to /login
        res_resend3 = self.client.post(
            "/auth/send-registration-otp",
            json=signup_payload,
            headers={"X-CSRF-Token": csrf},
        )
        fourth_id = res_resend3.get_json()["otp_id"]
        fourth_otp = self.sent_emails[-1]["otp"]
        res_verify = self.client.post(
            "/auth/verify-registration-otp",
            json={"otp": fourth_otp, "otp_id": fourth_id, "email": "kavya@campus.edu"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_verify.status_code, 200)
        self.assertIn("/login", res_verify.get_json()["redirect_url"])

        kavya = self.db.students.find_one({"student_id": "STU2026999"})
        self.assertIsNotNone(kavya)
        self.assertNotEqual(kavya["password_hash"], "Password123")

        # 12. Replay attack after successful verification blocked
        res_replay = self.client.post(
            "/auth/verify-registration-otp",
            json={"otp": fourth_otp, "otp_id": fourth_id, "email": "kavya@campus.edu"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_replay.status_code, 400)

        # 9, 10, 11, 16. Login OTP checks: wrong password, unregistered email, and valid OTP login
        res_bad_pw = self.client.post(
            "/auth/send-login-otp",
            json={"identifier": "kavya@campus.edu", "password": "WrongPassword"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_bad_pw.status_code, 401)

        res_unreg = self.client.post(
            "/auth/send-login-otp",
            json={"identifier": "nobody@campus.edu", "password": "Password123"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_unreg.status_code, 401)

        res_login = self._login_student_via_otp("kavya@campus.edu", "Password123")
        self.assertIn(b"Welcome, Kavya Menon", res_login.data)

    def test_case_insensitive_whitespace_and_legacy_student_login(self):
        """Verify trimmed, case-insensitive email/student_id login including legacy records."""
        from werkzeug.security import generate_password_hash

        # Seed a legacy-style student document with mixed-case email, lowercase ID, and stray spaces
        self.db.students.insert_one({
            "student_id": " stu2026888 ",
            "full_name": "Legacy Mixed Student",
            "email": " Legacy.Student@Campus.EDU ",
            "password_hash": generate_password_hash("LegacyPass@99"),
            "department": "Computer Science",
            "year": "4th Year",
            "phone": "+91 99999 88888",
            "created_at": "2026-10-01 10:00:00",
        })
        # Seed a legacy-schema document with alternate field names (studentId, college_email, passwordHash, name)
        self.db.students.insert_one({
            "studentId": "stu2026886",
            "name": "Compat Schema Student",
            "college_email": "Compat.User@Campus.EDU",
            "passwordHash": generate_password_hash("CompatPass@88"),
            "department": "Information Technology",
            "year": "3rd Year",
            "phone": "+91 98888 66666",
            "created_at": "2026-09-15 10:00:00",
        })
        # Also test null password_hash defensive handling
        self.db.students.insert_one({
            "student_id": "STU2026887",
            "full_name": "Broken Hash Student",
            "email": "broken@campus.edu",
            "password_hash": None,
            "department": "Computer Science",
            "year": "1st Year",
            "phone": "+91 99999 77777",
            "created_at": "2026-10-01 10:00:00",
        })

        csrf = self._get_csrf("/login")
        res_broken = self.client.post(
            "/auth/send-login-otp",
            json={"identifier": "broken@campus.edu", "password": "AnyPassword1"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_broken.status_code, 401)

        # Unregistered Student ID returns 401
        res_missing_sid = self.client.post(
            "/auth/send-login-otp",
            json={"identifier": "STU9999999", "password": "Password123"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_missing_sid.status_code, 401)

        # Legacy alternate-schema record login via Student ID + dashboard refresh + logout protection
        dash_compat = self._login_student_via_otp("  STU2026886  ", "CompatPass@88")
        self.assertIn(b"Welcome, Compat Schema Student", dash_compat.data)
        self.assertNotIn(b"passwordHash", dash_compat.data)
        self.assertNotIn(b"scrypt:", dash_compat.data)

        # Refresh after successful login keeps student authenticated
        refreshed = self.client.get("/student/dashboard", follow_redirects=False)
        self.assertEqual(refreshed.status_code, 200)

        # Logout clears session & protected route redirects to /login
        self.client.get("/logout")
        after_logout = self.client.get("/student/dashboard", follow_redirects=False)
        self.assertEqual(after_logout.status_code, 302)
        self.assertIn("/login", after_logout.location)

        # Case-insensitive & whitespace email login -> OTP -> dashboard
        dash_email = self._login_student_via_otp("  legacy.student@campus.edu  ", "LegacyPass@99")
        self.assertIn(b"Welcome, Legacy Mixed Student", dash_email.data)
        self.client.get("/logout")

        # Bypass resend cooldown in OTP record to also test uppercase Student ID immediately
        self.db.otp_records.delete_many({})
        dash_sid = self._login_student_via_otp("  STU2026888 ", "LegacyPass@99")
        self.assertIn(b"Welcome, Legacy Mixed Student", dash_sid.data)
        self.client.get("/logout")

    def test_atomic_registration_objectid_relations_capacity_and_cancellation(self):
        """Verify ObjectId relationships, duplicate prevention, 1-seat capacity limit, and cancellation."""
        self._login_admin()
        self.client.post(
            "/admin/events/create",
            data={
                "title": "MicroLab OneSeat",
                "tagline": "Exclusive 1-seat robotics lab",
                "category": "Workshops",
                "event_type": "Workshop",
                "date": "2027-03-10",
                "time": "10:00 AM - 12:00 PM",
                "registration_deadline": "2027-03-08",
                "venue": "Lab 1",
                "capacity": "1",
                "description": "A single-seat capacity verification test event for EventEase.",
                "registration_open": "on",
            },
            follow_redirects=True,
        )

        micro_event = self.db.events.find_one({"title": "MicroLab OneSeat"})
        self.assertIsNotNone(micro_event)
        event_id = micro_event["id"]
        self.client.get("/logout")

        self._login_student_via_otp("STU2026001", "Student@123")
        res_reg1 = self.client.post(f"/student/register/{event_id}", follow_redirects=True)
        self.assertIn(b"Successfully registered!", res_reg1.data)

        reg_doc = self.db.registrations.find_one({"event_id": event_id, "student_id": "STU2026001"})
        self.assertIsNotNone(reg_doc)
        self.assertEqual(reg_doc["event_oid"], micro_event["_id"])
        stu1 = self.db.students.find_one({"student_id": "STU2026001"})
        self.assertEqual(reg_doc["student_oid"], stu1["_id"])

        res_dup = self.client.post(f"/student/register/{event_id}", follow_redirects=True)
        self.assertIn(b"already registered", res_dup.data)
        self.client.get("/logout")

        self._login_student_via_otp("STU2026002", "Student@123")
        res_full = self.client.post(f"/student/register/{event_id}", follow_redirects=True)
        self.assertIn(b"all seats for this event are currently full", res_full.data)
        self.client.get("/logout")

        self._login_student_via_otp("STU2026001", "Student@123")
        res_cancel = self.client.post(f"/student/cancel/{reg_doc['registration_id']}", follow_redirects=True)
        self.assertIn(b"has been cancelled", res_cancel.data)

        updated_micro = self.db.events.find_one({"id": event_id})
        self.assertEqual(updated_micro["available_seats"], 1)
        self.assertEqual(updated_micro["registered_count"], 0)

    def test_admin_rbac_crud_categories_csv_export_and_restart_persistence(self):
        """Verify admin RBAC, event CRUD, category collection, CSV export, and restart persistence."""
        self._login_student_via_otp()
        res_forbidden = self.client.get("/admin/dashboard", follow_redirects=False)
        self.assertEqual(res_forbidden.status_code, 302)
        self.assertIn("/admin/login", res_forbidden.headers["Location"])
        self.client.get("/logout")

        self._login_admin()
        res_edit = self.client.post(
            "/admin/events/EVT-101/edit",
            data={
                "title": "CodeStorm Pro",
                "tagline": "Updated Algorithmic Arena",
                "category": "Coding Competitions",
                "event_type": "Competition",
                "date": "2027-01-19",
                "time": "09:30 AM - 05:00 PM",
                "registration_deadline": "2027-01-16",
                "venue": "Main Auditorium",
                "capacity": "150",
                "description": "Updated comprehensive algorithmic programming challenge across campus.",
                "registration_open": "on",
                "featured": "on",
            },
            follow_redirects=True,
        )
        self.assertIn(b"updated successfully", res_edit.data)

        res_toggle = self.client.post("/admin/events/EVT-101/toggle", follow_redirects=True)
        self.assertIn(b"Closed", res_toggle.data)
        self.client.post("/admin/events/EVT-101/toggle", follow_redirects=True)

        self.client.post("/admin/categories/add", data={"category_name": "Robotics"}, follow_redirects=True)
        self.assertIsNotNone(self.db.categories.find_one({"name": "Robotics"}))
        self.client.post("/admin/categories/delete", data={"category_name": "Robotics"}, follow_redirects=True)
        self.assertIsNone(self.db.categories.find_one({"name": "Robotics"}))

        res_csv = self.client.get("/admin/events/EVT-101/export")
        self.assertEqual(res_csv.status_code, 200)
        self.assertIn("text/csv", res_csv.content_type)
        csv_text = res_csv.data.decode("utf-8-sig")
        res_csv.close()
        rows = list(csv.reader(io.StringIO(csv_text)))
        self.assertEqual(rows[0][0], "EventEase Participant Export")

        res_api = self.client.get("/api/events?q=CodeStorm+Pro")
        self.assertEqual(res_api.status_code, 200)
        self.assertEqual(res_api.get_json()["count"], 1)

        res_del = self.client.post("/admin/events/EVT-109/delete", follow_redirects=True)
        self.assertIn(b"Deleted event", res_del.data)

        restarted_app = create_app(self.test_config)
        restarted_client = restarted_app.test_client()
        res_restarted = restarted_client.get("/events/EVT-101")
        self.assertEqual(res_restarted.status_code, 200)
        self.assertIn(b"CodeStorm Pro", res_restarted.data)

        res_contact = restarted_client.post(
            "/contact",
            data={
                "name": "Test Student",
                "email": "test@campus.edu",
                "subject": "Room Change",
                "message": "Can we book Block B auditorium for next week?",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Your message has been saved", res_contact.data)
        self.assertIsNotNone(self.db.contact_inquiries.find_one({"subject": "Room Change"}))

    def test_migration_script_backup_and_idempotency(self):
        """Verify migrate_to_mongodb.py backs up files non-destructively and prevents duplicates."""
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "data")
            backup_dir = os.path.join(tmp, "backups")
            os.makedirs(data_dir, exist_ok=True)

            with open(os.path.join(data_dir, "students.json"), "w", encoding="utf-8") as f:
                json.dump([
                    {
                        "student_id": "STU2026777",
                        "full_name": "Test Mig",
                        "email": "mig@campus.edu",
                        "password_hash": "hash",
                        "department": "CS",
                        "year": "1st Year",
                        "phone": "1234567890",
                    }
                ], f)
            with open(os.path.join(data_dir, "events.json"), "w", encoding="utf-8") as f:
                json.dump([
                    {
                        "id": "EVT-777",
                        "title": "MigEvent",
                        "category": "Workshops",
                        "date": "2027-04-01",
                        "capacity": 20,
                        "registered_count": 1,
                        "available_seats": 19,
                    }
                ], f)
            with open(os.path.join(data_dir, "registrations.json"), "w", encoding="utf-8") as f:
                json.dump([
                    {
                        "registration_id": "REG-777",
                        "event_id": "EVT-777",
                        "student_id": "STU2026777",
                        "status": "Confirmed",
                    }
                ], f)
            with open(os.path.join(data_dir, "categories.txt"), "w", encoding="utf-8") as f:
                f.write("Workshops\n")
            with open(os.path.join(data_dir, "activity_log.txt"), "w", encoding="utf-8") as f:
                f.write("[2026-12-11 09:00:00] [system] [INIT] Test log\n")

            mig_client = mongomock.MongoClient()
            first = run_migration(
                client=mig_client,
                db_name="eventease_mig",
                data_dir=data_dir,
                backup_root=backup_dir,
            )
            self.assertEqual(first["students_imported"], 1)
            self.assertEqual(first["events_imported"], 1)
            self.assertEqual(first["registrations_imported"], 1)
            self.assertTrue(os.path.isdir(first["backup_dir"]))
            self.assertTrue(os.path.exists(os.path.join(first["backup_dir"], "students.json")))
            self.assertTrue(os.path.exists(os.path.join(data_dir, "students.json")))

            second = run_migration(
                client=mig_client,
                db_name="eventease_mig",
                data_dir=data_dir,
                backup_root=backup_dir,
            )
            self.assertEqual(second["students_imported"], 0)
            self.assertEqual(second["events_imported"], 0)
            self.assertEqual(second["registrations_imported"], 0)

            mig_db = mig_client["eventease_mig"]
            reg = mig_db.registrations.find_one({"registration_id": "REG-777"})
            stu = mig_db.students.find_one({"student_id": "STU2026777"})
            evt = mig_db.events.find_one({"id": "EVT-777"})
            self.assertEqual(reg["student_oid"], stu["_id"])
            self.assertEqual(reg["event_oid"], evt["_id"])


class EventEaseSQLiteTestCase(unittest.TestCase, _OTPTestHelpers):
    """End-to-end verification of SQLite OTP persistence, registration, and CSV export."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_eventease.db")
        self.sent_emails, email_sender = self._make_email_capture(should_succeed=True)
        self.test_config = {
            "TESTING": True,
            "USE_SQLITE": True,
            "SQLITE_DB_PATH": self.db_path,
            "SECRET_KEY": "sqlite-test-secret",
            "EMAIL_SENDER": email_sender,
        }
        self.app = create_app(self.test_config)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_sqlite_otp_signup_login_register_cancel_csv_and_restart(self):
        res_home = self.client.get("/")
        self.assertEqual(res_home.status_code, 200)
        self.assertIn(b"SQLite", res_home.data)

        # OTP Signup in SQLite
        csrf = self._get_csrf("/signup")
        res_send = self.client.post(
            "/auth/send-registration-otp",
            json={
                "full_name": "SQLite Student",
                "student_id": "STU2026555",
                "email": "sqlite@campus.edu",
                "phone": "+91 90000 11111",
                "department": "Computer Science",
                "year": "2nd Year",
                "password": "Password123",
                "confirm_password": "Password123",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_send.status_code, 200)
        otp_id = res_send.get_json()["otp_id"]
        otp_code = self.sent_emails[-1]["otp"]

        # Account does NOT exist before verification
        with self.app.app_context():
            self.assertIsNone(sqlite_store.find_student_by_identifier("sqlite@campus.edu"))

        res_verify = self.client.post(
            "/auth/verify-registration-otp",
            json={"otp": otp_code, "otp_id": otp_id, "email": "sqlite@campus.edu"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(res_verify.status_code, 200)

        # OTP Login in SQLite (case-insensitive email with whitespace)
        dash_res = self._login_student_via_otp("  SQLITE@CAMPUS.EDU  ", "Password123")
        self.assertIn(b"Welcome, SQLite Student", dash_res.data)
        self.client.get("/logout")

        # Incorrect password and unknown email checks in SQLite
        csrf_login = self._get_csrf("/login")
        res_bad_pw = self.client.post(
            "/auth/send-login-otp",
            json={"identifier": "STU2026555", "password": "WrongPassword!"},
            headers={"X-CSRF-Token": csrf_login},
        )
        self.assertEqual(res_bad_pw.status_code, 401)

        res_unknown = self.client.post(
            "/auth/send-login-otp",
            json={"identifier": "missing@campus.edu", "password": "Password123"},
            headers={"X-CSRF-Token": csrf_login},
        )
        self.assertEqual(res_unknown.status_code, 401)

        # Reset cooldown row to immediately verify Student ID login in SQLite too
        with self.app.app_context():
            with sqlite_store.get_conn() as conn:
                conn.execute("DELETE FROM otp_records")

        dash_sid = self._login_student_via_otp("  stu2026555  ", "Password123")
        self.assertIn(b"Welcome, SQLite Student", dash_sid.data)

        # Register for EVT-101 and verify duplicate blocked
        res_reg = self.client.post("/student/register/EVT-101", follow_redirects=True)
        self.assertIn(b"Successfully registered!", res_reg.data)
        res_dup = self.client.post("/student/register/EVT-101", follow_redirects=True)
        self.assertIn(b"already registered", res_dup.data)
        self.client.get("/logout")

        # Admin login & CSV export
        self._login_admin()
        res_csv = self.client.get("/admin/events/EVT-101/export")
        self.assertEqual(res_csv.status_code, 200)
        res_csv.close()

        # Restart persistence
        restarted = create_app(self.test_config).test_client()
        self.assertEqual(restarted.get("/explore").status_code, 200)


if __name__ == "__main__":
    unittest.main()
