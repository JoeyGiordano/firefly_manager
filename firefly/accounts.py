"""Map an import source to its Firefly account id."""
from __future__ import annotations

from firefly.metadata import Metadata


def resolve_source_account(cfg: dict, meta: Metadata) -> tuple[str, str]:
    """Return (account_id, how). account_id is '' when nothing matched."""
    if cfg.get("firefly_account_id"):
        a = meta.account_by_id(str(cfg["firefly_account_id"]))
        return (a["id"], "pinned id") if a else ("", "pinned id not found")
    if cfg.get("firefly_account_name"):
        a = meta.account_by_name(cfg["firefly_account_name"])
        if a:
            return a["id"], "name"
    suffix = (cfg.get("account_suffix") or "").strip()
    if suffix:
        hits = [a for a in meta.accounts if a["number"].endswith(suffix) or a["name"].endswith(suffix)]
        if len(hits) == 1:
            return hits[0]["id"], "account number suffix"
    return "", "no match"
