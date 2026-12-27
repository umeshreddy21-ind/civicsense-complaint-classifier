"""CivicSense Flask application.

Public classification is preview-only. Account and complaint storage are
enabled only with an explicit secret and a configured persistent database.
The application contains no email transport or delivery implementation.
"""

from __future__ import annotations

import atexit
import io
import os
import re
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from flask import (
    Flask, abort, current_app, flash, jsonify, redirect, render_template,
    request, send_file, url_for,
)
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from flask_wtf.csrf import CSRFProtect
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash

from database import ALLOWED_STATUSES, STATUS_OPTIONS, Complaint, ComplaintStatusHistory, User, db, utcnow
from email_preview import PREVIEW_NOTICE, PREVIEW_STATUS, build_email_preview
from monitoring import capture_exception, initialize_error_monitoring
from model import ComplaintClassifier
from routing import DEPARTMENT_EMAILS, route_for_category


ROOT = Path(__file__).resolve().parent
MIN_COMPLAINT_LENGTH = 12
MAX_COMPLAINT_LENGTH = 5000
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTO_PIXELS = 12_000_000
ALLOWED_PHOTO_FORMATS = {"JPEG": ("image/jpeg", ".jpg"), "PNG": ("image/png", ".png"), "WEBP": ("image/webp", ".webp")}
EMAIL_RE = re.compile(r"^[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+$")
PHONE_RE = re.compile(r"^[0-9+() .-]{7,32}$")
FIELD_LIMITS = {"full_name": 120, "district": 120, "city": 120, "area": 160, "street_address": 240, "landmark": 180}
CATEGORY_EXAMPLES = {
    "water_supply": ("Water Supply", "No water supply in our locality"),
    "sanitation": ("Sanitation", "Garbage has not been collected"),
    "roads": ("Roads", "Large potholes on the road"),
    "electricity": ("Electricity", "Frequent power cuts"),
    "street_lighting": ("Street Lighting", "Streetlights are not working"),
    "transport": ("Public Transport", "Government buses skip our stop"),
    "drainage": ("Drainage", "Blocked drainage in our street"),
    "certificates": ("Certificates", "Difficulty obtaining a government certificate"),
    "public_health": ("Public Health", "Problems with local public health services"),
    "welfare": ("Welfare", "Issues accessing public welfare benefits"),
}


def _hosted() -> bool:
    return bool(os.environ.get("RENDER") or os.environ.get("RENDER_SERVICE_ID") or os.environ.get("DEPLOYMENT_ENV", "").casefold() == "render")


def _normalize_database_url(value: str | None) -> str | None:
    if not value:
        return None
    if value.startswith("postgres://"):
        return "postgresql+psycopg://" + value[len("postgres://"):]
    if value.startswith("postgresql://"):
        return "postgresql+psycopg://" + value[len("postgresql://"):]
    return value


def _database_diagnostic_snapshot(engine) -> dict:
    """Read database identity and expected table presence in one transaction."""
    with engine.connect() as connection:
        with connection.begin():
            provider = connection.dialect.name
            identity = {
                "current_database": None,
                "current_user": None,
                "current_schema": None,
                "server_version": None,
                "server_address": None,
            }
            if provider == "postgresql":
                connection.exec_driver_sql("SET TRANSACTION READ ONLY")
                identity_row = connection.execute(text("""
                    SELECT current_database() AS current_database,
                           current_user AS database_role,
                           current_schema() AS current_schema,
                           current_setting('server_version') AS server_version,
                           inet_server_addr()::text AS server_address
                """)).mappings().one()
                identity = {
                    "current_database": identity_row["current_database"],
                    "current_user": identity_row["database_role"],
                    "current_schema": identity_row["current_schema"],
                    "server_version": identity_row["server_version"],
                    "server_address": identity_row["server_address"],
                }

            inspector = inspect(connection)
            schema = "public" if provider == "postgresql" else None
            tables = {
                name: inspector.has_table(name, schema=schema)
                for name in ("users", "complaints", "complaint_status_history")
            }

    return {
        "connection_status": "ok",
        "database_provider": provider,
        **identity,
        "tables": tables,
    }


def _valid_next_url(target: str | None) -> bool:
    if not target:
        return False
    base = urlparse(request.host_url)
    candidate = urlparse(urljoin(request.host_url, target))
    return candidate.scheme in {"http", "https"} and candidate.netloc == base.netloc


def _clean_text(value: str, limit: int) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip()[:limit]


def _parse_filter_date(value: str) -> date | None:
    """Parse the strict YYYY-MM-DD format sent by an HTML date input."""
    if not value:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def _admin_dashboard_return_url() -> str:
    """Return to the current admin view without trusting unbounded query values."""
    limits = {
        "q": 120,
        "category": 120,
        "department": 120,
        "urgency": 40,
        "status": 32,
        "date_from": 10,
        "date_to": 10,
    }
    arguments = {
        key: _clean_text(request.args.get(key, ""), limit)
        for key, limit in limits.items()
    }
    try:
        arguments["page"] = max(1, int(request.args.get("page", "1")))
    except (TypeError, ValueError):
        arguments["page"] = 1
    return url_for("admin_dashboard", **arguments)


def _rollback_database_error(operation: str, error: SQLAlchemyError) -> None:
    """Rollback a failed write and log only a safe error class."""
    try:
        db.session.rollback()
    except SQLAlchemyError as rollback_error:
        current_app.logger.error(
            "%s rollback failed (%s)", operation, type(rollback_error).__name__
        )
        capture_exception(rollback_error)
    current_app.logger.error("%s failed (%s)", operation, type(error).__name__)
    capture_exception(error)


def _feature_unavailable():
    return render_template("feature_unavailable.html"), 503


def _model_category_labels(model_service, predicted_category: str) -> list[str]:
    labels = getattr(model_service, "category_labels", None)
    if labels:
        return list(labels)
    # Test/demonstration classifiers may expose only their prediction. Real
    # models expose the trained label set through ComplaintClassifier.
    return [predicted_category] if predicted_category else []


def _confidence(prediction: dict, target: str) -> float:
    try:
        value = float(prediction[target]["confidence"])
    except (KeyError, TypeError, ValueError):
        return 0.0
    if not 0 <= value <= 1:
        return 0.0
    return value


def _sanitize_photo(file_storage) -> tuple[bytes | None, str | None, str | None]:
    if not file_storage or not file_storage.filename:
        return None, None, None
    raw = file_storage.stream.read(MAX_PHOTO_BYTES + 1)
    if len(raw) > MAX_PHOTO_BYTES:
        return None, None, "The image must be 5 MB or smaller."
    try:
        with Image.open(io.BytesIO(raw)) as original:
            if original.width * original.height > MAX_PHOTO_PIXELS:
                return None, None, "The image dimensions must be 12 megapixels or smaller."
            original.load()
            image_format = (original.format or "").upper()
            if image_format not in ALLOWED_PHOTO_FORMATS:
                return None, None, "Upload a JPEG, PNG or WebP image."
            image = ImageOps.exif_transpose(original).convert("RGB")
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=88, optimize=True)
        return output.getvalue(), "image/jpeg", None
    except (UnidentifiedImageError, OSError, ValueError):
        return None, None, "The uploaded file is not a valid image."


def create_app(config: dict | None = None, classifier=None) -> Flask:
    app = Flask(__name__)
    hosted = _hosted()
    configured_secret = os.environ.get("SECRET_KEY")
    database_url = _normalize_database_url(os.environ.get("DATABASE_URL"))
    if hosted:
        default_db_uri = database_url or "sqlite:///:memory:"
        default_secret = configured_secret or ""
    else:
        local_path = Path(os.environ.get("CIVICSENSE_DATABASE_PATH", ROOT / "data" / "civicsense_accounts.sqlite"))
        local_path.parent.mkdir(parents=True, exist_ok=True)
        default_db_uri = database_url or f"sqlite:///{local_path.as_posix()}"
        default_secret = configured_secret or secrets.token_hex(32)
    app.config.update(
        SECRET_KEY=default_secret,
        SQLALCHEMY_DATABASE_URI=default_db_uri,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        MAX_CONTENT_LENGTH=MAX_PHOTO_BYTES + 256 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=hosted,
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SECURE=hosted,
        WTF_CSRF_TIME_LIMIT=3600,
        TESTING=False,
    )
    if config:
        app.config.update(config)

    secret_ok = isinstance(app.config.get("SECRET_KEY"), str) and len(app.config["SECRET_KEY"]) >= 32
    db_uri = str(app.config.get("SQLALCHEMY_DATABASE_URI") or "")
    persistent_db_ok = db_uri.startswith(("postgresql+psycopg://", "postgresql://", "sqlite://"))
    # Render must use configured PostgreSQL plus a strong secret. No SQLite
    # fallback can accidentally enable hosted complaint storage.
    if hosted:
        persistent_db_ok = db_uri.startswith(("postgresql+psycopg://", "postgresql://")) and bool(database_url)
        secret_ok = secret_ok and bool(configured_secret)
    app.extensions["accounts_enabled"] = bool(secret_ok and persistent_db_ok)
    app.extensions["persistent_storage_ready"] = bool(app.extensions["accounts_enabled"])
    app.extensions["hosted_mode"] = hosted
    app.extensions["complaint_status_history_ready"] = False

    initialize_error_monitoring(
        os.environ.get("BETTERSTACK_DSN"),
        os.environ.get("SENTRY_ENVIRONMENT", "production" if hosted else "development"),
    )

    db.init_app(app)
    csrf = CSRFProtect(app)
    login_manager = LoginManager(app)
    login_manager.login_view = "login"
    login_manager.login_message = "Please sign in to continue."
    login_manager.login_message_category = "info"

    try:
        model_service = classifier or ComplaintClassifier()
    except Exception:
        capture_exception()
        raise
    app.extensions["complaint_classifier"] = model_service

    with app.app_context():
        if app.extensions["accounts_enabled"]:
            # create_all may create the established core account tables, but it
            # never installs the new history table. That table is migration-only.
            db.metadata.create_all(bind=db.engine, tables=[User.__table__, Complaint.__table__])
            if not (hosted and app.config.get("TESTING")):
                try:
                    app.extensions["complaint_status_history_ready"] = inspect(db.engine).has_table(
                        ComplaintStatusHistory.__tablename__
                    )
                except SQLAlchemyError as exc:
                    _rollback_database_error("Status history availability check", exc)

    @login_manager.user_loader
    def load_user(user_id: str):
        if not app.extensions["accounts_enabled"]:
            return None
        return db.session.get(User, user_id)

    @app.context_processor
    def inject_site_state():
        labels = _model_category_labels(model_service, "")
        category_order = (
            "water_supply", "sanitation", "roads", "electricity", "street_lighting",
            "transport", "drainage", "certificates", "public_health", "welfare",
        )
        ordered_labels = [label for label in category_order if label in labels]
        ordered_labels.extend(label for label in labels if label not in ordered_labels)
        categories = [
            {
                "label": label,
                "name": CATEGORY_EXAMPLES.get(label, (label.replace("_", " ").title(), "Describe the public-service issue"))[0],
                "example": CATEGORY_EXAMPLES.get(label, ("", "Describe the public-service issue"))[1],
            }
            for label in ordered_labels
        ]
        return {
            "accounts_enabled": app.extensions["accounts_enabled"],
            "preview_notice": PREVIEW_NOTICE,
            "preview_status": PREVIEW_STATUS,
            "department_emails": DEPARTMENT_EMAILS,
            "supported_categories": categories,
        }

    def status_history_available() -> bool:
        if not app.extensions["accounts_enabled"]:
            return False
        if app.extensions.get("complaint_status_history_ready"):
            return True
        if app.extensions["hosted_mode"] and app.config.get("TESTING"):
            return False
        try:
            ready = inspect(db.engine).has_table(ComplaintStatusHistory.__tablename__)
        except SQLAlchemyError as exc:
            _rollback_database_error("Status history availability check", exc)
            return False
        app.extensions["complaint_status_history_ready"] = ready
        return ready

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; font-src 'self'; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'; object-src 'none'",
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if hosted:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

    def account_feature_required(view):
        from functools import wraps

        @wraps(view)
        def wrapped(*args, **kwargs):
            if not app.extensions["accounts_enabled"]:
                return _feature_unavailable()
            return view(*args, **kwargs)
        return wrapped

    def admin_required(view):
        from functools import wraps

        @wraps(view)
        @account_feature_required
        @login_required
        def wrapped(*args, **kwargs):
            if not current_user.is_admin:
                abort(403)
            return view(*args, **kwargs)
        return wrapped

    def owner_complaint(complaint_id: str) -> Complaint:
        statement = select(Complaint).where(Complaint.complaint_id == complaint_id)
        if not current_user.is_admin:
            statement = statement.where(Complaint.user_id == current_user.user_id)
        complaint = db.session.scalar(statement)
        if complaint is None:
            abort(404)
        return complaint

    @app.errorhandler(413)
    def request_too_large(_error):
        return render_template("error.html", message="The upload is too large. Images must be 5 MB or smaller."), 413

    @app.get("/")
    def index():
        return render_template("index.html", model_ready=model_service.ready, result=None, error=None)

    @app.get("/health")
    def health():
        database_ok = False
        if app.extensions["accounts_enabled"]:
            try:
                db.session.execute(text("SELECT 1"))
                database_ok = True
            except Exception:
                db.session.rollback()
                capture_exception()
        ready = bool(model_service.ready)
        status_code = 200 if ready and (not app.extensions["accounts_enabled"] or database_ok) else 503
        return jsonify({
            "status": "ok" if status_code == 200 else "degraded",
            "model_ready": ready,
            "accounts_enabled": app.extensions["accounts_enabled"],
            "persistent_storage_ready": database_ok,
        }), status_code

    @app.get("/internal/db-diagnostic")
    def internal_database_diagnostic():
        expected_token = os.environ.get("DB_DIAGNOSTIC_TOKEN", "")
        # A 256-bit URL-safe token is 43 characters or longer. Keep the
        # endpoint undiscoverable when no sufficiently strong token is set.
        if len(expected_token) < 43:
            abort(404)
        supplied_token = request.headers.get("X-DB-Diagnostic-Token", "")
        if not supplied_token or not secrets.compare_digest(
            supplied_token.encode("utf-8"), expected_token.encode("utf-8")
        ):
            abort(403)

        provider = db.engine.dialect.name
        try:
            result = _database_diagnostic_snapshot(db.engine)
        except SQLAlchemyError as exc:
            # Do not log driver messages: they can contain connection details.
            current_app.logger.warning(
                "Database identity diagnostic failed (%s)", type(exc).__name__
            )
            result = {
                "connection_status": "unavailable",
                "database_provider": provider,
            }
            status_code = 503
        else:
            status_code = 200

        response = jsonify(result)
        response.status_code = status_code
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/submit")
    def submit_complaint():
        text_value = _clean_text(request.form.get("complaint_text", ""), MAX_COMPLAINT_LENGTH)
        if len(text_value) < MIN_COMPLAINT_LENGTH:
            return render_template("index.html", model_ready=model_service.ready, result=None, error=f"Please enter at least {MIN_COMPLAINT_LENGTH} characters so the classifier has enough context."), 400
        if any(char.isalpha() and not char.isascii() for char in text_value):
            return render_template("index.html", model_ready=model_service.ready, result=None, error="Please describe the issue in English so the classifier can assess it reliably."), 400
        if not model_service.ready:
            return render_template("index.html", model_ready=False, result=None, error="The trained CivicSense models are not available."), 503
        try:
            prediction = model_service.predict(text_value)
        except (RuntimeError, ValueError) as exc:
            capture_exception(exc)
            return render_template("index.html", model_ready=False, result=None, error="The classifier could not process this description. Please try again."), 503
        result = {"saved": False, "text": text_value, **prediction}
        return render_template("index.html", model_ready=True, result=result, error=None)

    @app.route("/register", methods=["GET", "POST"])
    @account_feature_required
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        values = {"full_name": "", "email": "", "phone_number": ""}
        field_errors = {}
        if request.method == "POST":
            raw_name = request.form.get("full_name", "")
            raw_email = request.form.get("email", "")
            raw_phone = request.form.get("phone_number", "")
            values = {
                "full_name": _clean_text(raw_name, FIELD_LIMITS["full_name"]),
                "email": _clean_text(raw_email, 254).casefold(),
                "phone_number": _clean_text(raw_phone, 32),
            }
            name = values["full_name"]
            email = values["email"]
            phone = values["phone_number"] or None
            password = request.form.get("password", "")
            if not name or len(raw_name) > FIELD_LIMITS["full_name"]:
                field_errors["full_name"] = "Enter your name using up to 120 characters."
            if not EMAIL_RE.fullmatch(email):
                field_errors["email"] = "Enter a valid email address."
            if len(raw_phone) > 32 or (phone and not PHONE_RE.fullmatch(phone)):
                field_errors["phone_number"] = "Enter a valid phone number or leave it blank."
            if len(password) < 12 or len(password) > 256:
                field_errors["password"] = "Use a password between 12 and 256 characters."
            if request.form.get("profile_consent") != "yes":
                field_errors["profile_consent"] = "Consent is required to create and maintain your profile."
            if not field_errors:
                existing_user = db.session.scalar(
                    select(User.user_id).where(func.lower(User.email) == email)
                )
                if existing_user:
                    field_errors["email"] = "An account already uses that email address."
            if not field_errors:
                user = User(full_name=name, email=email, phone_number=phone, password_hash=generate_password_hash(password), profile_consent_at=datetime.now(timezone.utc))
                db.session.add(user)
                try:
                    db.session.commit()
                    login_user(user, remember=False, fresh=True)
                    flash("Your account is ready. Complaint submission is still a demonstration workflow.", "success")
                    return redirect(url_for("dashboard"))
                except IntegrityError as exc:
                    _rollback_database_error("Account registration", exc)
                    field_errors["email"] = "An account already uses that email address."
                except SQLAlchemyError as exc:
                    _rollback_database_error("Account registration", exc)
                    flash("Your account could not be saved. Please try again.", "error")
        return render_template("register.html", values=values, field_errors=field_errors)

    @app.route("/login", methods=["GET", "POST"])
    @account_feature_required
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            email = _clean_text(request.form.get("email", ""), 254).casefold()
            password = request.form.get("password", "")
            user = db.session.scalar(select(User).where(func.lower(User.email) == email))
            if not user or not check_password_hash(user.password_hash, password):
                flash("Email or password is incorrect.", "error")
            elif user.account_status != "active":
                flash("This account is not active. Contact the CivicSense administrator.", "error")
            else:
                login_user(user, remember=False, fresh=True)
                target = request.args.get("next")
                return redirect(target if _valid_next_url(target) else url_for("dashboard"))
        return render_template("login.html")

    @app.post("/logout")
    @account_feature_required
    @login_required
    def logout():
        logout_user()
        flash("You have signed out.", "info")
        return redirect(url_for("index"))

    @app.route("/profile", methods=["GET", "POST"])
    @account_feature_required
    @login_required
    def profile():
        values = {"full_name": current_user.full_name, "phone_number": current_user.phone_number or ""}
        field_errors = {}
        if request.method == "POST":
            raw_name = request.form.get("full_name", "")
            raw_phone = request.form.get("phone_number", "")
            values = {
                "full_name": _clean_text(raw_name, FIELD_LIMITS["full_name"]),
                "phone_number": _clean_text(raw_phone, 32),
            }
            name = values["full_name"]
            phone = values["phone_number"] or None
            if not name or len(raw_name) > FIELD_LIMITS["full_name"]:
                field_errors["full_name"] = "Enter your name using up to 120 characters."
            if len(raw_phone) > 32 or (phone and not PHONE_RE.fullmatch(phone)):
                field_errors["phone_number"] = "Enter a valid phone number or leave it blank."
            if not field_errors:
                current_user.full_name = name
                current_user.phone_number = phone
                try:
                    db.session.commit()
                    flash("Profile updated.", "success")
                    return redirect(url_for("profile"))
                except SQLAlchemyError as exc:
                    _rollback_database_error("Profile update", exc)
                    flash("Your profile could not be saved. Please try again.", "error")
        return render_template("profile.html", user=current_user, values=values, field_errors=field_errors)

    @app.route("/complaints/new", methods=["GET", "POST"])
    @account_feature_required
    @login_required
    def new_complaint():
        if current_user.account_status != "active":
            abort(403)
        values = {}
        field_errors = {}
        consent_given = False
        if request.method == "POST":
            raw_description = request.form.get("complaint_description", "")
            description = _clean_text(raw_description, MAX_COMPLAINT_LENGTH)
            values = {key: _clean_text(request.form.get(key, ""), limit) for key, limit in FIELD_LIMITS.items() if key != "full_name"}
            values["complaint_description"] = description
            consent_given = request.form.get("complaint_consent") == "yes"
            if len(description) < MIN_COMPLAINT_LENGTH:
                field_errors["complaint_description"] = f"Describe the issue in at least {MIN_COMPLAINT_LENGTH} characters."
            elif len(raw_description) > MAX_COMPLAINT_LENGTH:
                field_errors["complaint_description"] = f"Keep the description under {MAX_COMPLAINT_LENGTH} characters."
            elif any(char.isalpha() and not char.isascii() for char in description):
                field_errors["complaint_description"] = "Please describe the issue in English."
            for field_name in ("district", "city", "area", "street_address"):
                raw_value = request.form.get(field_name, "")
                if not values.get(field_name):
                    field_errors[field_name] = "This field is required."
                elif len(raw_value) > FIELD_LIMITS[field_name]:
                    field_errors[field_name] = f"Keep this field under {FIELD_LIMITS[field_name]} characters."
            if len(request.form.get("landmark", "")) > FIELD_LIMITS["landmark"]:
                field_errors["landmark"] = f"Keep this field under {FIELD_LIMITS['landmark']} characters."
            if not consent_given:
                field_errors["complaint_consent"] = "Consent is required before saving this complaint."

            photo = None
            photo_mime = None
            if not field_errors:
                photo, photo_mime, photo_error = _sanitize_photo(request.files.get("photo"))
                if photo_error:
                    field_errors["photo"] = photo_error

            if not field_errors:
                if not model_service.ready:
                    flash("The classifier is unavailable. Please try again later.", "error")
                else:
                    try:
                        prediction = model_service.predict(description)
                    except (RuntimeError, ValueError) as exc:
                        capture_exception(exc)
                        prediction = None
                        flash("The classifier could not process this description. Please try again.", "error")
                if model_service.ready and prediction is not None:
                    if not prediction.get("accepted"):
                        flash(prediction.get("message", "This complaint is outside the supported civic service categories."), "error")
                    else:
                        category = str(prediction["category"]["value"])
                        route = route_for_category(category, _model_category_labels(model_service, category))
                        if route is None:
                            flash("This complaint does not match a supported department route. No complaint was stored.", "error")
                        else:
                            public_id = f"CS-{uuid.uuid4().hex[:10].upper()}"
                            created = datetime.now(timezone.utc)
                            confidence = {name: _confidence(prediction, name) for name in ("category", "department", "urgency")}
                            predicted_department = str(prediction["department"]["value"])
                            urgency = str(prediction["urgency"]["value"])
                            email_subject, preview = build_email_preview(
                                complaint_id=public_id, recipient=route["recipient"], routing_department=route["department"],
                                category=category, predicted_department=predicted_department, urgency=urgency,
                                complaint_description=description, user_name=current_user.full_name,
                                user_email=current_user.email, user_phone=current_user.phone_number,
                                district=values["district"], city=values["city"], area=values["area"],
                                street_address=values["street_address"], landmark=values.get("landmark") or None,
                                category_confidence=confidence["category"], department_confidence=confidence["department"],
                                urgency_confidence=confidence["urgency"], submitted_at=created,
                            )
                            complaint = Complaint(
                                complaint_id=public_id, owner=current_user,
                                submitted_name=current_user.full_name, submitted_email=current_user.email,
                                submitted_phone=current_user.phone_number, complaint_description=description,
                                district=values["district"], city=values["city"], area=values["area"],
                                street_address=values["street_address"], landmark=values.get("landmark") or None,
                                category=category, department=predicted_department, urgency=urgency,
                                category_confidence=confidence["category"], department_confidence=confidence["department"],
                                urgency_confidence=confidence["urgency"], complaint_status="Pending",
                                email_routing_status=PREVIEW_STATUS, email_recipient=route["recipient"],
                                email_subject=email_subject, email_preview=preview, photo_data=photo,
                                photo_mime_type=photo_mime, consent_complaint_at=created, created_at=created,
                            )
                            if status_history_available():
                                complaint.status_history.append(ComplaintStatusHistory(
                                    previous_status=None,
                                    new_status="Pending",
                                    admin_user_id=None,
                                    actor_name="Complaint submitted",
                                    event_type="submitted",
                                    changed_at=created,
                                ))
                            db.session.add(complaint)
                            try:
                                db.session.commit()
                                return redirect(url_for("complaint_detail", complaint_id=complaint.complaint_id))
                            except IntegrityError as exc:
                                _rollback_database_error("Complaint creation", exc)
                                flash("The complaint could not be saved. Please refresh and try again.", "error")
                            except SQLAlchemyError as exc:
                                _rollback_database_error("Complaint creation", exc)
                                flash("The complaint could not be saved. Please try again.", "error")
        return render_template(
            "complaint_form.html",
            values=values,
            field_errors=field_errors,
            consent_given=consent_given,
        )

    @app.get("/dashboard")
    @account_feature_required
    @login_required
    def dashboard():
        if current_user.is_admin:
            return redirect(url_for("admin_dashboard"))
        total = db.session.scalar(select(func.count(Complaint.id)).where(Complaint.user_id == current_user.user_id)) or 0
        statuses = {status: db.session.scalar(select(func.count(Complaint.id)).where(Complaint.user_id == current_user.user_id, Complaint.complaint_status == status)) or 0 for status in STATUS_OPTIONS}
        recent = db.session.scalars(select(Complaint).where(Complaint.user_id == current_user.user_id).order_by(Complaint.created_at.desc()).limit(5)).all()
        return render_template("dashboard.html", total=total, statuses=statuses, recent=recent)

    @app.get("/history")
    @account_feature_required
    @login_required
    def history():
        rows = db.session.scalars(select(Complaint).where(Complaint.user_id == current_user.user_id).order_by(Complaint.created_at.desc())).all()
        return render_template("history.html", complaints=rows, statuses=STATUS_OPTIONS)

    @app.get("/complaint/<complaint_id>")
    @account_feature_required
    @login_required
    def complaint_detail(complaint_id: str):
        complaint = owner_complaint(complaint_id)
        history_available = status_history_available()
        status_history = []
        if history_available:
            try:
                status_history = db.session.scalars(
                    select(ComplaintStatusHistory)
                    .where(ComplaintStatusHistory.complaint_id == complaint.complaint_id)
                    .order_by(ComplaintStatusHistory.changed_at, ComplaintStatusHistory.history_id)
                ).all()
            except SQLAlchemyError as exc:
                _rollback_database_error("Complaint status history read", exc)
                history_available = False
        return render_template(
            "complaint_detail.html",
            complaint=complaint,
            status_history=status_history,
            status_history_available=history_available,
        )

    @app.get("/complaint/<complaint_id>/email-preview")
    @account_feature_required
    @login_required
    def complaint_email_preview(complaint_id: str):
        return render_template("email_preview.html", complaint=owner_complaint(complaint_id))

    @app.get("/complaint/<complaint_id>/photo")
    @account_feature_required
    @login_required
    def complaint_photo(complaint_id: str):
        complaint = owner_complaint(complaint_id)
        if not complaint.photo_data:
            abort(404)
        return send_file(io.BytesIO(complaint.photo_data), mimetype=complaint.photo_mime_type or "image/jpeg", as_attachment=False, download_name=f"{complaint.complaint_id}.jpg", max_age=0)

    @app.post("/account/delete-request")
    @account_feature_required
    @login_required
    def account_deletion_request():
        if current_user.is_admin:
            flash("Admin accounts must be removed by another administrator.", "error")
            return redirect(url_for("profile"))
        current_user.account_status = "deletion_requested"
        current_user.deletion_requested_at = datetime.now(timezone.utc)
        db.session.commit()
        logout_user()
        flash("Your account deletion request has been recorded for administrator review.", "info")
        return redirect(url_for("index"))

    @app.get("/admin")
    @admin_required
    def admin_dashboard():
        total = db.session.scalar(select(func.count(Complaint.id))) or 0
        statuses = {status: db.session.scalar(select(func.count(Complaint.id)).where(Complaint.complaint_status == status)) or 0 for status in STATUS_OPTIONS}
        query = _clean_text(request.args.get("q", ""), 120)
        category_filter = _clean_text(request.args.get("category", ""), 120)
        department_filter = _clean_text(request.args.get("department", ""), 120)
        urgency_filter = _clean_text(request.args.get("urgency", ""), 40)
        status_filter = _clean_text(request.args.get("status", ""), 32)
        if status_filter and status_filter not in ALLOWED_STATUSES:
            flash("Choose a listed complaint status filter.", "error")
            status_filter = ""
        date_from_value = _clean_text(request.args.get("date_from", ""), 10)
        date_to_value = _clean_text(request.args.get("date_to", ""), 10)
        date_from = _parse_filter_date(date_from_value)
        date_to = _parse_filter_date(date_to_value)
        if (date_from_value and date_from is None) or (date_to_value and date_to is None):
            flash("Enter valid dates using YYYY-MM-DD.", "error")
            date_from = None
            date_to = None
        if date_from and date_to and date_from > date_to:
            flash("The start date must be on or before the end date.", "error")
            date_from = None
            date_to = None

        conditions = []
        if query:
            escaped = query.replace("%", "\\%").replace("_", "\\_")
            conditions.append(
                Complaint.complaint_id.ilike(f"%{escaped}%", escape="\\") |
                Complaint.category.ilike(f"%{escaped}%", escape="\\") |
                Complaint.department.ilike(f"%{escaped}%", escape="\\") |
                Complaint.urgency.ilike(f"%{escaped}%", escape="\\") |
                Complaint.complaint_description.ilike(f"%{escaped}%", escape="\\")
            )
        if category_filter:
            conditions.append(Complaint.category == category_filter)
        if department_filter:
            conditions.append(Complaint.department == department_filter)
        if urgency_filter:
            conditions.append(Complaint.urgency == urgency_filter)
        if status_filter:
            conditions.append(Complaint.complaint_status == status_filter)
        if date_from:
            date_from_start = datetime.combine(date_from, datetime.min.time(), tzinfo=timezone.utc)
            conditions.append(Complaint.created_at >= date_from_start)
        if date_to:
            date_to_exclusive = datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
            conditions.append(Complaint.created_at < date_to_exclusive)

        filtered_count = db.session.scalar(
            select(func.count()).select_from(select(Complaint.id).where(*conditions).subquery())
        ) or 0
        per_page = 25
        try:
            requested_page = max(1, int(request.args.get("page", "1")))
        except (TypeError, ValueError):
            requested_page = 1
        page_count = max(1, (filtered_count + per_page - 1) // per_page)
        page = min(requested_page, page_count)
        complaints = db.session.scalars(
            select(Complaint)
            .where(*conditions)
            .order_by(Complaint.created_at.desc(), Complaint.id.desc())
            .limit(per_page)
            .offset((page - 1) * per_page)
        ).all()
        category_options = db.session.scalars(select(Complaint.category).distinct().order_by(Complaint.category)).all()
        department_options = db.session.scalars(select(Complaint.department).distinct().order_by(Complaint.department)).all()
        urgency_options = db.session.scalars(select(Complaint.urgency).distinct().order_by(Complaint.urgency)).all()
        department_summary = db.session.execute(
            select(Complaint.department, func.count(Complaint.id))
            .group_by(Complaint.department)
            .order_by(func.count(Complaint.id).desc(), Complaint.department)
        ).all()
        for options, selected in (
            (category_options, category_filter),
            (department_options, department_filter),
            (urgency_options, urgency_filter),
        ):
            if selected and selected not in options:
                options.append(selected)
        return render_template(
            "admin_dashboard.html",
            total=total,
            statuses=statuses,
            complaints=complaints,
            query=query,
            category_options=category_options,
            department_options=department_options,
            urgency_options=urgency_options,
            status_options=STATUS_OPTIONS,
            category_filter=category_filter,
            department_filter=department_filter,
            urgency_filter=urgency_filter,
            status_filter=status_filter,
            date_from=date_from_value,
            date_to=date_to_value,
            page=page,
            page_count=page_count,
            per_page=per_page,
            filtered_count=filtered_count,
            showing_start=(page - 1) * per_page + 1 if filtered_count else 0,
            showing_end=min(page * per_page, filtered_count),
            department_summary=department_summary,
            pending_deletions=db.session.scalar(select(func.count(User.user_id)).where(User.account_status == "deletion_requested")) or 0,
        )

    @app.post("/admin/complaint/<complaint_id>/status")
    @admin_required
    def admin_update_status(complaint_id: str):
        status = request.form.get("status", "")
        if status not in ALLOWED_STATUSES:
            abort(400, description="Choose one of the listed complaint statuses.")
        complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
        if complaint is None:
            abort(404)
        if not status_history_available():
            flash("Status updates are paused until the complaint status history migration is installed. No change was made.", "error")
            return redirect(_admin_dashboard_return_url())
        previous_status = complaint.complaint_status
        if previous_status == status:
            flash(f"{complaint_id} is already marked {status}; no new history entry was added.", "info")
            return redirect(_admin_dashboard_return_url())
        history_entry = ComplaintStatusHistory(
            complaint_id=complaint.complaint_id,
            previous_status=previous_status,
            new_status=status,
            admin_user_id=current_user.user_id,
            actor_name=current_user.full_name,
            event_type="admin_update",
            changed_at=utcnow(),
        )
        db.session.add(history_entry)
        complaint.complaint_status = status
        try:
            db.session.commit()
        except SQLAlchemyError as exc:
            _rollback_database_error("Complaint status update", exc)
            flash("The status change could not be confirmed. Refresh the dashboard and check the current status before retrying.", "error")
            return redirect(_admin_dashboard_return_url())
        flash(f"Status updated for {complaint_id}; the change was recorded in its history.", "success")
        return redirect(_admin_dashboard_return_url())

    @app.post("/admin/complaint/<complaint_id>/delete")
    @admin_required
    def admin_delete_complaint(complaint_id: str):
        if request.form.get("confirm_delete") != "yes":
            abort(400, description="Confirm deletion of this complaint before continuing.")
        complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
        if complaint is None:
            abort(404)
        db.session.delete(complaint)
        try:
            db.session.commit()
        except SQLAlchemyError as exc:
            _rollback_database_error("Complaint deletion", exc)
            flash("The complaint deletion could not be confirmed. Refresh the dashboard to check the record.", "error")
            return redirect(_admin_dashboard_return_url())
        flash(f"Complaint {complaint_id} was deleted.", "success")
        return redirect(_admin_dashboard_return_url())

    @app.get("/admin/deletion-requests")
    @admin_required
    def admin_deletion_requests():
        users = db.session.scalars(select(User).where(User.account_status == "deletion_requested").order_by(User.deletion_requested_at)).all()
        return render_template("admin_deletion_requests.html", users=users)

    @app.post("/admin/user/<user_id>/delete")
    @admin_required
    def admin_delete_user(user_id: str):
        user = db.session.get(User, user_id)
        if user is None or user.account_status != "deletion_requested":
            abort(404)
        if request.form.get("confirm_delete") != "yes":
            abort(400, description="Explicit deletion confirmation is required.")
        if user.user_id == current_user.user_id:
            abort(400, description="An administrator cannot delete their own account.")
        db.session.delete(user)
        db.session.commit()
        flash("The account and its stored complaints were deleted.", "success")
        return redirect(url_for("admin_deletion_requests"))

    @app.get("/api/dashboard-stats")
    @admin_required
    def dashboard_stats_api():
        stats = {status: db.session.scalar(select(func.count(Complaint.id)).where(Complaint.complaint_status == status)) or 0 for status in STATUS_OPTIONS}
        return jsonify({"total": sum(stats.values()), "status": stats})

    @app.cli.command("upgrade-complaint-status-history")
    def upgrade_complaint_status_history_command():
        """Install and backfill the explicit complaint status history table."""
        import click
        from migrations.complaint_status_history import upgrade

        if not app.extensions["accounts_enabled"]:
            raise click.ClickException("Configure the persistent database and application secret before migrating.")
        try:
            with db.engine.begin() as connection:
                upgrade(connection)
        except (SQLAlchemyError, RuntimeError) as exc:
            current_app.logger.error("Complaint status history migration failed (%s)", type(exc).__name__)
            capture_exception(exc)
            raise click.ClickException("The status history migration failed; review safe server logs before retrying.") from None
        app.extensions["complaint_status_history_ready"] = True
        click.echo("Complaint status history is installed. Existing records have a baseline entry.")

    @app.cli.command("create-admin")
    def create_admin_command():
        """Create the first admin interactively; never accepts a password argument."""
        import click

        if not app.extensions["accounts_enabled"]:
            raise click.ClickException("Configure SECRET_KEY and a persistent database before creating an admin.")
        email = click.prompt("Admin email").strip().casefold()
        name = click.prompt("Admin full name").strip()
        password = click.prompt("Admin password (minimum 16 characters)", hide_input=True, confirmation_prompt=True)
        if not EMAIL_RE.fullmatch(email) or len(password) < 16:
            raise click.ClickException("A valid email and password of at least 16 characters are required.")
        if db.session.scalar(select(User.user_id).where(func.lower(User.email) == email)):
            raise click.ClickException("An account already uses that email.")
        db.session.add(User(full_name=name[:120], email=email, password_hash=generate_password_hash(password), is_admin=True))
        db.session.commit()
        click.echo("Administrator created.")

    return app


app = create_app()


def _dispose_default_database() -> None:
    """Release the module-level engine cleanly during process shutdown."""
    try:
        with app.app_context():
            db.session.remove()
            for engine in db.engines.values():
                engine.dispose()
    except Exception:
        pass


atexit.register(_dispose_default_database)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
