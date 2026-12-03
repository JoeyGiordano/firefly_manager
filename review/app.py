"""Flask app factory: loopback-only, CSRF-protected, no token ever reaches the browser."""
from __future__ import annotations

import hmac
import logging
import secrets
from types import SimpleNamespace
from urllib.parse import urlparse

from flask import Flask, abort, jsonify, request, session

import settings
from core import settings_store
from core.env import get_firefly_token
from firefly.api import FireflyClient, FireflyConfigError
from firefly.metadata import MetadataStore
from firefly.submission import Submitter
from services.batch_service import BatchService
from services.history_service import HistoryService
from storage.repository import Repository

log = logging.getLogger(__name__)
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def load_secret_key() -> bytes:
    path = settings.FLASK_SECRET_KEY_FILE
    if path.exists():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(settings.SECRET_KEY_BYTES)
    path.write_bytes(key)
    path.chmod(0o600)
    return key


def default_client_factory():
    token = get_firefly_token()
    if not token:
        raise FireflyConfigError(
            f"No Firefly API token found. Put {settings.TOKEN_ENV_VAR}=... in .env (see README).")
    return FireflyClient(token)


def create_app(repo: Repository | None = None, client_factory=None, secret_key: bytes | None = None) -> Flask:
    settings_store.apply_all(repo)                 # UI overrides become effective settings
    app = Flask(__name__, template_folder=str(settings.TEMPLATE_DIR), static_folder=str(settings.STATIC_DIR))
    app.config.update(SECRET_KEY=secret_key or load_secret_key(),
                      MAX_CONTENT_LENGTH=settings.MAX_UPLOAD_MB * 1024 * 1024,
                      SESSION_COOKIE_NAME=settings.SESSION_COOKIE_NAME,
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")
    factory = client_factory or default_client_factory
    repo = repo or Repository()
    metadata = MetadataStore(factory)
    service = BatchService(repo, metadata)
    recovered = repo.recover_interrupted()
    if recovered:
        log.warning("Recovered %d interrupted upload group(s); marked uncertain.", recovered)
    app.extensions["fm"] = SimpleNamespace(
        repo=repo, metadata=metadata, service=service, client_factory=factory,
        submitter=Submitter(repo, service, metadata, factory),
        history=HistoryService(repo, factory))

    @app.before_request
    def _guard():
        host = urlparse("//" + request.host).hostname
        if host not in settings.LOOPBACK_HOSTS:
            abort(400, "Only loopback access is allowed.")
        if request.method not in _SAFE_METHODS:
            origin = request.headers.get("Origin", "").strip()
            # Embedded local previews and some browsers send `Origin: null`. The CSRF
            # token is still required, so treat that as same-origin here.
            if origin and origin.lower() != "null":
                allowed_hosts = {h.rstrip(".") for h in
                                 (*settings.LOOPBACK_HOSTS, *settings.ALLOWED_ORIGIN_HOSTS)}
                if (urlparse(origin).hostname or "").rstrip(".") not in allowed_hosts:
                    abort(403, "Cross-origin request refused.")
            sent = request.headers.get(settings.CSRF_HEADER_NAME) or request.form.get("csrf_token", "")
            want = session.get(settings.CSRF_SESSION_KEY, "")
            if not want or not hmac.compare_digest(sent, want):
                abort(403, "Missing or invalid CSRF token.")

    @app.context_processor
    def _inject():
        if settings.CSRF_SESSION_KEY not in session:
            session[settings.CSRF_SESSION_KEY] = secrets.token_urlsafe(settings.CSRF_TOKEN_BYTES)
        return {"csrf_token": session[settings.CSRF_SESSION_KEY], "app_name": settings.UI_APP_NAME,
                "firefly_web_url": settings.FIREFLY_WEB_URL}

    @app.after_request
    def _headers(resp):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        return resp

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def _http_error(e):
        if request.path.startswith("/api/"):
            return jsonify(error=getattr(e, "description", str(e))), e.code
        return (f"<h1>{e.code}</h1><p>{e.description}</p>", e.code)

    @app.errorhandler(Exception)
    def _unexpected(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return e
        log.exception("Unhandled error")          # stack trace only; no transaction data is logged
        if request.path.startswith("/api/"):
            return jsonify(error="Unexpected error. See the log file in data/ for details."), 500
        return "<h1>Unexpected error</h1><p>See data/app.log.</p>", 500

    from review.routes import bp
    app.register_blueprint(bp)
    return app
