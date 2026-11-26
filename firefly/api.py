"""
Thin Firefly III REST client. The token is attached here and never leaves Python:
it is not logged, not in exception text, and never sent to the browser.
"""
from __future__ import annotations

import logging
from typing import Any

import requests

import settings
from core.logging_setup import register_secret, redact

log = logging.getLogger(__name__)


class FireflyError(Exception):
    """Base class."""


class FireflyConfigError(FireflyError):
    """No token configured."""


class FireflyUnavailable(FireflyError):
    """Cannot reach Firefly (Docker not running?). `maybe_sent` => request may have arrived."""
    def __init__(self, msg: str, maybe_sent: bool = False):
        super().__init__(msg)
        self.maybe_sent = maybe_sent


class FireflyAuthError(FireflyError):
    pass


class FireflyAPIError(FireflyError):
    def __init__(self, status: int, message: str, errors: dict | None = None):
        super().__init__(f"HTTP {status}: {message}")
        self.status, self.message, self.errors = status, message, errors or {}

    @property
    def is_duplicate(self) -> bool:
        blob = (self.message + " " + str(self.errors)).lower()
        return any(m in blob for m in settings.DUPLICATE_ERROR_MARKERS)


class FireflyClient:
    def __init__(self, token: str, base_url: str | None = None, session: requests.Session | None = None):
        if not token:
            raise FireflyConfigError("No Firefly API token configured.")
        register_secret(token)
        self.base_url = (base_url or settings.FIREFLY_API_BASE_URL).rstrip("/")
        self._token = token
        self.session = session or requests.Session()

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}", "Accept": settings.FIREFLY_ACCEPT_HEADER,
                "Content-Type": settings.FIREFLY_CONTENT_TYPE_HEADER,
                "User-Agent": settings.FIREFLY_USER_AGENT}

    def request(self, method: str, path: str, params: dict | None = None, json: Any = None) -> dict:
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            resp = self.session.request(
                method, url, headers=self._headers(), params=params, json=json,
                timeout=(settings.FIREFLY_CONNECT_TIMEOUT_SECONDS, settings.FIREFLY_REQUEST_TIMEOUT_SECONDS))
        except requests.ConnectTimeout as e:
            raise FireflyUnavailable("Timed out connecting to Firefly. Is Docker Desktop running?") from None
        except requests.ConnectionError:
            raise FireflyUnavailable("Cannot connect to Firefly III. Start Docker Desktop and the "
                                     "firefly-iii containers.", maybe_sent=method != "GET") from None
        except requests.Timeout:
            raise FireflyUnavailable("Firefly did not answer in time.", maybe_sent=True) from None
        except requests.RequestException as e:
            raise FireflyUnavailable(redact(f"Request failed: {type(e).__name__}"), maybe_sent=True) from None
        if resp.status_code in (401, 403):
            raise FireflyAuthError(f"Firefly rejected the API token (HTTP {resp.status_code}).")
        if resp.status_code >= 400:
            msg, errors = f"Request failed ({method} {path})", {}
            try:
                body = resp.json()
                msg = body.get("message", msg)
                errors = body.get("errors", {})
            except ValueError:
                pass
            raise FireflyAPIError(resp.status_code, msg, errors)
        if resp.status_code == 204 or not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            raise FireflyAPIError(resp.status_code, "Firefly returned a non-JSON response.") from None

    def get(self, path: str, params: dict | None = None) -> dict:
        return self.request("GET", path, params=params)

    def post(self, path: str, json: Any) -> dict:
        return self.request("POST", path, json=json)

    def paginate(self, path: str, params: dict | None = None) -> list[dict]:
        """Return the `data` items from every page."""
        items: list[dict] = []
        page = 1
        while page <= settings.FIREFLY_MAX_PAGES:
            body = self.get(path, {**(params or {}), "page": page, "limit": settings.FIREFLY_PAGE_LIMIT})
            items.extend(body.get("data", []))
            total = (body.get("meta", {}).get("pagination", {}) or {}).get("total_pages", 1)
            if page >= total:
                break
            page += 1
        return items

    # convenience
    def about(self) -> dict:
        return self.get("about").get("data", {})
