"""Main Flask application factory and serverless-compatible entry point for EventEase."""

import logging
import os
from flask import Flask, render_template, session

from config import Config
from routes.admin import admin_bp
from routes.auth import auth_bp
from routes.events import events_bp
from routes.student import student_bp
from utils.data_store import active_backend_name
from utils.helpers import seed_initial_data_if_empty
from utils.security import get_csrf_token

logger = logging.getLogger(__name__)


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the EventEase Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    if not app.config.get("SKIP_SEED"):
        with app.app_context():
            try:
                seed_initial_data_if_empty()
            except Exception as exc:  # pragma: no cover - defensive cold-start guard
                logger.warning("Deferred initial database seeding: %s", exc)

    app.register_blueprint(events_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(admin_bp)

    @app.context_processor
    def inject_global_context():
        return {
            "current_role": session.get("role"),
            "current_student_name": session.get("student_name"),
            "current_student_id": session.get("student_id"),
            "is_admin": session.get("role") == "admin",
            "is_student": session.get("role") == "student",
            "active_db_backend": active_backend_name(),
            "csrf_token": get_csrf_token,
        }

    @app.errorhandler(404)
    def page_not_found(_error):
        return render_template("404.html"), 404

    @app.errorhandler(500)
    def internal_error(error):
        orig = getattr(error, "original_exception", error)
        msg = str(orig)
        if not app.config.get("MONGODB_URI"):
            reason = "MONGODB_URI is not set in .env or environment variables."
        elif "bad auth" in msg.lower() or "authentication failed" in msg.lower():
            reason = "MongoDB Atlas authentication failed. Verify the database username and password in .env."
        elif "serverselectiontimeouterror" in type(orig).__name__.lower() or "nameservers failed" in msg.lower():
            reason = "Unable to reach MongoDB Atlas. Check Atlas Network Access (0.0.0.0/0) and network connectivity."
        else:
            reason = "An unexpected server error occurred while connecting to the database."
        return render_template("500.html", error_reason=reason), 500

    return app


app = create_app()


if __name__ == "__main__":
    app.run(
        debug=os.environ.get("FLASK_DEBUG") == "1",
        host="127.0.0.1",
        port=int(os.environ.get("PORT", 5050)),
    )
