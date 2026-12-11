"""Comprehensive test suite for EventEase MongoDB Atlas backend, migration, and Flask routes."""

import csv
import io
import json
import os
import tempfile
import unittest

import mongomock

from app import create_app
from migrate_to_mongodb import run_migration


class EventEaseMongoTestCase(unittest.TestCase):
    """End-to-end verification using an isolated mongomock client per test."""

    def setUp(self):
        self.mongo_client = mongomock.MongoClient()
        self.test_config = {
            "TESTING": True,
            "MONGO_CLIENT": self.mongo_client,
            "MONGODB_DATABASE": "eventease_test",
            "SECRET_KEY": "test-secret-key",
        }
        self.app = create_app(self.test_config)
        self.client = self.app.test_client()
        self.db = self.mongo_client["eventease_test"]

    def _login_student(self, identifier="STU2026001", password="Student@123"):
        return self.client.post(
            "/login",
            data={"identifier": identifier, "password": password},
            follow_redirects=True,
        )

    def _login_admin(self, username="admin", password="Admin@123"):
        return self.client.post(
            "/admin/login",
            data={"username": username, "password": password},
            follow_redirects=True,
        )

    def test_public_pages_render_from_mongodb(self):
        """All public routes load with HTTP 200 backed by MongoDB collections."""
        for route in ["/", "/explore", "/events/EVT-101", "/login", "/signup", "/admin/login"]:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Route {route} failed")

        res_404 = self.client.get("/nonexistent-route")
        self.assertEqual(res_404.status_code, 404)

    def test_student_signup_duplicate_prevention_and_auth_protection(self):
        """Verify student signup, password hashing, duplicate index protection, and RBAC."""
        res_unauth = self.client.get("/student/dashboard", follow_redirects=False)
        self.assertEqual(res_unauth.status_code, 302)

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
        res_signup = self.client.post("/signup", data=signup_payload, follow_redirects=True)
        self.assertEqual(res_signup.status_code, 200)
        self.assertIn(b"Kavya Menon", res_signup.data)

        kavya = self.db.students.find_one({"student_id": "STU2026999"})
        self.assertIsNotNone(kavya)
        self.assertNotEqual(kavya["password_hash"], "Password123")

        self.client.get("/logout")
        res_dup = self.client.post("/signup", data=signup_payload, follow_redirects=True)
        self.assertIn(b"already exists", res_dup.data)

        res_login = self._login_student("kavya@campus.edu", "Password123")
        self.assertIn(b"Welcome, Kavya Menon", res_login.data)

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

        # Student 1 registers -> succeeds + stores ObjectId references
        self._login_student("STU2026001", "Student@123")
        res_reg1 = self.client.post(f"/student/register/{event_id}", follow_redirects=True)
        self.assertIn(b"Successfully registered!", res_reg1.data)

        reg_doc = self.db.registrations.find_one({"event_id": event_id, "student_id": "STU2026001"})
        self.assertIsNotNone(reg_doc)
        self.assertEqual(reg_doc["event_oid"], micro_event["_id"])
        stu1 = self.db.students.find_one({"student_id": "STU2026001"})
        self.assertEqual(reg_doc["student_oid"], stu1["_id"])

        # Duplicate registration blocked
        res_dup = self.client.post(f"/student/register/{event_id}", follow_redirects=True)
        self.assertIn(b"already registered", res_dup.data)
        self.client.get("/logout")

        # Student 2 blocked because capacity (1) is exhausted
        self._login_student("STU2026002", "Student@123")
        res_full = self.client.post(f"/student/register/{event_id}", follow_redirects=True)
        self.assertIn(b"all seats for this event are currently full", res_full.data)
        self.client.get("/logout")

        # Student 1 cancels -> seat restored to 1
        self._login_student("STU2026001", "Student@123")
        res_cancel = self.client.post(f"/student/cancel/{reg_doc['registration_id']}", follow_redirects=True)
        self.assertIn(b"has been cancelled", res_cancel.data)

        updated_micro = self.db.events.find_one({"id": event_id})
        self.assertEqual(updated_micro["available_seats"], 1)
        self.assertEqual(updated_micro["registered_count"], 0)

    def test_admin_rbac_crud_categories_csv_export_and_restart_persistence(self):
        """Verify admin RBAC, event CRUD, category collection, CSV export, and restart persistence."""
        self._login_student()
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

        # Toggle open/closed
        res_toggle = self.client.post("/admin/events/EVT-101/toggle", follow_redirects=True)
        self.assertIn(b"Closed", res_toggle.data)
        self.client.post("/admin/events/EVT-101/toggle", follow_redirects=True)

        # Category add/delete
        self.client.post("/admin/categories/add", data={"category_name": "Robotics"}, follow_redirects=True)
        self.assertIsNotNone(self.db.categories.find_one({"name": "Robotics"}))
        self.client.post("/admin/categories/delete", data={"category_name": "Robotics"}, follow_redirects=True)
        self.assertIsNone(self.db.categories.find_one({"name": "Robotics"}))

        # In-memory CSV export
        res_csv = self.client.get("/admin/events/EVT-101/export")
        self.assertEqual(res_csv.status_code, 200)
        self.assertIn("text/csv", res_csv.content_type)
        csv_text = res_csv.data.decode("utf-8-sig")
        res_csv.close()
        rows = list(csv.reader(io.StringIO(csv_text)))
        self.assertEqual(rows[0][0], "EventEase Participant Export")

        # Search API
        res_api = self.client.get("/api/events?q=CodeStorm+Pro")
        self.assertEqual(res_api.status_code, 200)
        self.assertEqual(res_api.get_json()["count"], 1)

        # Delete EVT-109
        res_del = self.client.post("/admin/events/EVT-109/delete", follow_redirects=True)
        self.assertIn(b"Deleted event", res_del.data)

        # Restart simulation pointing to same MongoDB client/database
        restarted_app = create_app(self.test_config)
        restarted_client = restarted_app.test_client()
        res_restarted = restarted_client.get("/events/EVT-101")
        self.assertEqual(res_restarted.status_code, 200)
        self.assertIn(b"CodeStorm Pro", res_restarted.data)

        # Contact inquiry persistence in MongoDB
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
            # Originals untouched
            self.assertTrue(os.path.exists(os.path.join(data_dir, "students.json")))

            # Second run must be idempotent (0 duplicate imports)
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


class EventEaseSQLiteTestCase(unittest.TestCase):
    """End-to-end verification of the zero-config SQLite relational backend."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp_dir.name, "test_eventease.db")
        self.test_config = {
            "TESTING": True,
            "USE_SQLITE": True,
            "SQLITE_DB_PATH": self.db_path,
            "SECRET_KEY": "sqlite-test-secret",
        }
        self.app = create_app(self.test_config)
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_sqlite_public_signup_register_cancel_csv_and_restart(self):
        res_home = self.client.get("/")
        self.assertEqual(res_home.status_code, 200)
        self.assertIn(b"SQLite", res_home.data)

        # Sign up student
        res_signup = self.client.post(
            "/signup",
            data={
                "full_name": "SQLite Student",
                "student_id": "STU2026555",
                "email": "sqlite@campus.edu",
                "phone": "+91 90000 11111",
                "department": "Computer Science",
                "year": "2nd Year",
                "password": "Password123",
                "confirm_password": "Password123",
            },
            follow_redirects=True,
        )
        self.assertEqual(res_signup.status_code, 200)
        self.assertIn(b"SQLite Student", res_signup.data)

        # Register for EVT-101 and verify seat decremented & duplicate blocked
        res_reg = self.client.post("/student/register/EVT-101", follow_redirects=True)
        self.assertIn(b"Successfully registered!", res_reg.data)
        res_dup = self.client.post("/student/register/EVT-101", follow_redirects=True)
        self.assertIn(b"already registered", res_dup.data)
        self.client.get("/logout")

        # Admin login & CSV export
        self.client.post("/admin/login", data={"username": "admin", "password": "Admin@123"}, follow_redirects=True)
        res_csv = self.client.get("/admin/events/EVT-101/export")
        self.assertEqual(res_csv.status_code, 200)
        res_csv.close()

        # Restart persistence
        restarted = create_app(self.test_config).test_client()
        self.assertEqual(restarted.get("/explore").status_code, 200)


if __name__ == "__main__":
    unittest.main()
