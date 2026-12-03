"""Firefly metadata (accounts, categories, budgets, tags, bills) with caching."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import settings
from firefly.api import FireflyAPIError, FireflyClient


@dataclass
class Metadata:
    accounts: list[dict] = field(default_factory=list)     # {id,name,type,number,currency}
    categories: list[dict] = field(default_factory=list)   # {id,name}
    budgets: list[dict] = field(default_factory=list)
    tags: list[dict] = field(default_factory=list)
    bills: list[dict] = field(default_factory=list)
    version: str = ""
    fetched_at: float = 0.0

    @staticmethod
    def _find(items: list[dict], name: str) -> dict | None:
        key = (name or "").strip().casefold()
        return next((i for i in items if i["name"].casefold() == key), None) if key else None

    def account_by_id(self, aid: str) -> dict | None:
        return next((a for a in self.accounts if a["id"] == str(aid)), None)

    def account_by_name(self, name: str) -> dict | None:
        return self._find(self.accounts, name)

    def category(self, name): return self._find(self.categories, name)
    def budget(self, name): return self._find(self.budgets, name)
    def bill(self, name): return self._find(self.bills, name)
    def tag(self, name): return self._find(self.tags, name)

    def to_public(self) -> dict:
        """Names/ids only — safe to send to the browser."""
        strip = lambda items, keys: [{k: i.get(k, "") for k in keys} for i in items]
        return {"accounts": strip(self.accounts, ("id", "name", "type", "currency")),
                "categories": strip(self.categories, ("id", "name")),
                "budgets": strip(self.budgets, ("id", "name")),
                "tags": strip(self.tags, ("id", "name")),
                "bills": strip(self.bills, ("id", "name")),
                "version": self.version, "reimbursement_tag": settings.REIMBURSEMENT_TAG}


def fetch_metadata(client: FireflyClient) -> Metadata:
    md = Metadata(version=client.about().get("version", ""))
    for acct_type in settings.FIREFLY_ACCOUNT_TYPES:
        for item in client.paginate("accounts", {"type": acct_type}):
            a = item["attributes"]
            if a.get("active", True) is False:
                continue
            md.accounts.append({"id": str(item["id"]), "name": a["name"], "type": a.get("type", acct_type),
                                "number": a.get("account_number") or a.get("iban") or "",
                                "currency": a.get("currency_code", "")})
    for attr, path, name_key in (("categories", "categories", "name"), ("budgets", "budgets", "name"),
                                 ("tags", "tags", "tag"), ("bills", "bills", "name")):
        for item in client.paginate(path):
            a = item["attributes"]
            if a.get("active", True) is False:
                continue
            getattr(md, attr).append({"id": str(item["id"]), "name": a[name_key]})
    md.fetched_at = time.time()
    return md


class MetadataStore:
    """Holds the cached Metadata; `get(refresh=True)` forces a reload."""
    def __init__(self, client_factory):
        self._client_factory = client_factory
        self._cache: Metadata | None = None

    def get(self, refresh: bool = False) -> Metadata:
        stale = (self._cache is None or
                 time.time() - self._cache.fetched_at > settings.METADATA_STALE_AFTER_SECONDS)
        if refresh or stale:
            self._cache = fetch_metadata(self._client_factory())
        return self._cache

    def cached(self) -> Metadata | None:
        return self._cache

    # ── create-on-demand reference values ──────────────────────────────────
    def _ensure(self, kind: str, name: str) -> dict:
        """Create a category/tag in Firefly and add it to the in-memory cache."""
        name = (name or "").strip()
        if not name:
            raise ValueError("A name is required.")
        md = self.get()
        attr = "categories" if kind == "category" else "tags"
        existing = (md.category if kind == "category" else md.tag)(name)
        if existing:
            return existing
        path = "categories" if kind == "category" else "tags"
        payload = {"name": name} if kind == "category" else {"tag": name}
        try:
            body = self._client_factory().post(path, payload)
        except FireflyAPIError as e:
            if e.status != 409:                       # someone else created it first
                raise
            md = self.get(refresh=True)
            return (md.category if kind == "category" else md.tag)(name) or existing
        data = body.get("data", {})
        item = {"id": str(data.get("id", "")),
                "name": (data.get("attributes", {}).get("name") or
                         data.get("attributes", {}).get("tag") or name)}
        if not getattr(md, attr):
            setattr(md, attr, [])
        getattr(md, attr).append(item)
        return item

    def ensure_category(self, name: str) -> dict:
        return self._ensure("category", name)

    def ensure_tag(self, name: str) -> dict:
        return self._ensure("tag", name)
