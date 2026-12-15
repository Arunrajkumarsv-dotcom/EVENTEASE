# EventEase – Campus Event Registration System

## 1. Project Introduction

**EventEase** is a full-stack campus event discovery, registration, and operations platform built with **Python**, **Flask**, and **MongoDB Atlas**. Designed with an Awwwards-inspired editorial dark interface (`#080808` / `#111111` / `#C7FF36`), GSAP ScrollTrigger choreography, and role-based dashboards, EventEase lets students discover events, book verified seats without overbooking, and manage passes while giving campus administrators full event CRUD, Chart.js analytics, and CSV participant exports.

---

## 2. Project Features

- **Editorial Landing & Event Discovery:** Full-screen asymmetric hero, pinned horizontal event gallery, unconventional category index, live search, category/date/type filters, sorting, and Grid/List views (`/`, `/explore`, `/api/events`).
- **Atomic Event Registration & Cancellation:** Prevents duplicate registrations and race-condition overbooking using MongoDB atomic `find_one_and_update` (`$inc`) and partial unique indexes, plus one-click cancellation with instant seat restoration (`/events/<event_id>`).
- **Live Email OTP Authentication (`/login`, `/signup`, `/student/dashboard`):** Two-step verification for both student registration and login using cryptographically random 6-digit OTPs (`secrets`), 5-minute expiry, 5-attempt lockout, 60-second resend cooldown, hashed OTP storage, CSRF protection, database-backed rate limiting, and real HTML email delivery (SMTP, Resend, or SendGrid).
- **Administrator Console (`/admin/login`, `/admin/dashboard`):** Role-based access control, full Event CRUD, open/close registration toggles, category management, participant search & modal viewer, Chart.js visualizations, audit trail viewer, and in-memory CSV exports (`csv.writer` + `csv.DictWriter`).
- **One-Command Data Migration:** Non-destructive backup and idempotent import from legacy local JSON/TXT files into MongoDB Atlas via `migrate_to_mongodb.py`.

---

## 3. Technology Stack

- **Backend:** Python 3, Flask 3.1, Werkzeug Security
- **Database:** MongoDB Atlas via PyMongo (`pymongo`, `dnspython`)
- **Frontend:** HTML5, CSS3, Bootstrap 5.3, JavaScript (ES6+), Lucide Icons, Chart.js
- **Animations:** GSAP 3 + ScrollTrigger + Intersection Observer (`prefers-reduced-motion` compliant)
- **Deployment:** Vercel Python Serverless Runtime (`vercel.json`)

---

## 4. Project Structure

```text
EventEase/
├── app.py                     # Flask application factory & Vercel entry point
├── config.py                  # Environment-driven configuration & secrets
├── migrate_to_mongodb.py      # Backup & idempotent JSON/TXT -> MongoDB migration script
├── requirements.txt           # Pinned Python dependencies
├── vercel.json                # Vercel Python runtime & rewrite configuration
├── .python-version            # Supported Python version (3.12)
├── .env.example               # Safe environment variable template
├── .gitignore                 # Excludes .env, .venv, caches, backups, local data
├── routes/
│   ├── auth.py                # Student & Admin authentication routes
│   ├── events.py              # Home, Explore, Event Details, Search API, Contact
│   ├── student.py             # Protected Student Dashboard, Register & Cancel
│   └── admin.py               # Protected Admin Console, Event CRUD, CSV Export
├── utils/
│   ├── db.py                  # Reusable PyMongo MongoClient singleton & unique indexes
│   ├── db_store.py            # MongoDB CRUD, ObjectId relations, atomic seat ops, CSV builder
│   ├── validators.py          # Form validation helpers
│   ├── helpers.py             # RBAC decorators, live stats, Chart.js builders, seed data
│   └── file_handler.py        # Legacy local file utilities preserved for reference/backups
├── templates/                 # Jinja2 HTML templates
├── static/                    # Editorial CSS, GSAP/Dashboard JS, and event cover images
└── tests/
    └── test_eventease.py      # End-to-end test suite (PyMongo/mongomock + migration)
```

---

## 5. Installation Instructions

```bash
git clone https://github.com/<your-username>/eventease-campus-event-registration.git
cd eventease-campus-event-registration
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 6. Local Setup Instructions

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. Fill in your `MONGODB_URI`, `MONGODB_DATABASE`, `SECRET_KEY`, and admin credentials inside `.env`.
3. Run the automated test suite:
   ```bash
   python -m unittest discover -s tests -v
   ```

---

## 7. MongoDB Atlas Configuration

1. Create a free M0 cluster in [MongoDB Atlas](https://www.mongodb.com/cloud/atlas).
2. Under **Database Access**, create a database user with read/write permissions on the `eventease` database.
3. Under **Network Access**, allow your local IP (and `0.0.0.0/0` for Vercel serverless functions).
4. Copy the `mongodb+srv://...` connection string into `MONGODB_URI`.
5. EventEase automatically creates required collections and unique indexes across:
   - `students` (`student_id`, `email` unique indexes)
   - `events` (`id` unique index, `date`, `category` indexes)
   - `registrations` (`registration_id` unique index, `event_oid` / `student_oid` ObjectId relations, and partial unique index on `(event_id, student_id)` for `Confirmed` bookings)
   - `categories` (`name_lower` unique index)
   - `activity_logs` (`created_at` descending index)
   - `contact_inquiries`

If you have existing local records in `data/`, run the migration script (it creates a timestamped backup in `backups/` without touching originals):
```bash
python migrate_to_mongodb.py
```

---

## 8. Environment Variable Configuration

| Variable | Description | Example |
|---|---|---|
| `MONGODB_URI` | MongoDB Atlas SRV connection string | `mongodb+srv://user:pass@cluster.mongodb.net/?retryWrites=true&w=majority` |
| `MONGODB_DATABASE` | Target MongoDB database name | `eventease` |
| `SECRET_KEY` | Strong random Flask session signing key | `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `ADMIN_USERNAME` | Administrator login username | `admin` |
| `ADMIN_EMAIL` | Administrator login email | `admin@eventease.edu` |
| `ADMIN_PASSWORD` | Administrator password (or `ADMIN_PASSWORD_HASH`) | `YourStrongPassword` |
| `EMAIL_PROVIDER` | Live OTP email transport (`smtp`, `resend`, `sendgrid`) | `smtp` |
| `SMTP_HOST` | SMTP server hostname (when `EMAIL_PROVIDER=smtp`) | `smtp.gmail.com` |
| `SMTP_PORT` | SMTP port (`587` STARTTLS or `465` SSL) | `587` |
| `SMTP_USERNAME` | SMTP authentication username | `your-email@gmail.com` |
| `SMTP_PASSWORD` | SMTP password or Gmail App Password | `app-password` |
| `EMAIL_FROM` | Sender address shown on OTP emails | `EventEase <noreply@domain.com>` |
| `EMAIL_API_KEY` | API key when `EMAIL_PROVIDER` is `resend` or `sendgrid` | `re_xxxxxxxxx` |

---

## 9. Application Execution Instructions

Start the Flask server locally:

```bash
python app.py
```

Visit **http://127.0.0.1:5050** in your browser.

---

## 10. Vercel Deployment Instructions

1. Push this repository to GitHub (`eventease-campus-event-registration`).
2. Log in to [Vercel](https://vercel.com) and click **Add New Project** → import your GitHub repository.
3. Keep the root directory as `./` (Vercel reads `vercel.json`, `requirements.txt`, `.python-version`, and `app.py` automatically).
4. In **Project Settings → Environment Variables**, add:
   - `MONGODB_URI`
   - `MONGODB_DATABASE`
   - `SECRET_KEY`
   - `ADMIN_USERNAME` / `ADMIN_PASSWORD` (optional overrides)
5. Click **Deploy**. Vercel builds the Python serverless function and serves all static assets under `static/` and dynamic Flask routes via `app.py`.
