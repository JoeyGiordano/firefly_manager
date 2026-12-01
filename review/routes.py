"""HTTP routes. Thin: validate input, call services, return HTML/JSON."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from flask import (Blueprint, current_app, jsonify, redirect, render_template, request, Response,
                   url_for)

import settings
from firefly.api import FireflyAPIError, FireflyAuthError, FireflyConfigError, FireflyError, FireflyUnavailable
from processing import source_registry
from services import summary as summary_mod
from services.batch_service import ServiceError
from storage.repository import InvalidTransition

log = logging.getLogger(__name__)
bp = Blueprint("main", __name__)


def fm():
    return current_app.extensions["fm"]


# ── error mapping ──────────────────────────────────────────────────────────
@bp.errorhandler(ServiceError)
def _service_error(e: ServiceError):
    return jsonify(error=str(e)), e.status


@bp.errorhandler(InvalidTransition)
def _transition_error(e):
    return jsonify(error=str(e)), 409


@bp.errorhandler(FireflyError)
def _firefly_error(e: FireflyError):
    code = 503 if isinstance(e, (FireflyUnavailable, FireflyConfigError)) else 502
    if isinstance(e, FireflyAuthError):
        code = 401
    return jsonify(error=str(e)), code


def resume_url(batch: dict) -> str:
    bid, st = batch["id"], batch["state"]
    page = {"created": "upload", "files_selected": "upload", "parsed": "review", "reviewing": "review",
            "review_complete": "review", "validated": "finalize", "approved": "finalize",
            "uploading": "result", "partially_uploaded": "result", "failed": "result",
            "uploaded": "result"}.get(st)
    return url_for("main.batch_page", bid=bid, page=page) if page else url_for("main.home")


def _batch_or_404(bid: str) -> dict:
    return fm().service.require_batch(bid)


def firefly_status() -> dict:
    """Connection status for the home page (never raises)."""
    try:
        meta = fm().metadata.get(refresh=True)
        return {"ok": True, "version": meta.version, "accounts": len(meta.accounts),
                "categories": len(meta.categories), "budgets": len(meta.budgets),
                "tags": len(meta.tags), "bills": len(meta.bills), "error": ""}
    except FireflyError as e:
        return {"ok": False, "error": str(e)}


# ── pages ──────────────────────────────────────────────────────────────────
@bp.get("/")
def home():
    status = firefly_status()
    batches = fm().repo.list_batches()
    for b in batches:
        b["resume_url"] = resume_url(b)
        b["resumable"] = b["state"] in settings.RESUMABLE_BATCH_STATES or b["state"] == "uploaded"
    meta = fm().metadata.cached()
    return render_template("status.html", status=status, batches=batches, meta=meta,
                           token_help=settings.TOKEN_ENV_VAR, api_url=settings.FIREFLY_API_BASE_URL)


@bp.post("/batches")
def new_batch():
    bid = fm().service.create_batch()
    return redirect(url_for("main.batch_page", bid=bid, page="upload"))


@bp.get("/batches/<bid>/<page>")
def batch_page(bid: str, page: str):
    if page not in ("upload", "review", "finalize", "result"):
        return ("Not found", 404)
    b = fm().repo.get_batch(bid)
    if not b:
        return ("Batch not found", 404)
    wanted = resume_url(b)
    if page == "upload" and b["state"] not in ("created", "files_selected"):
        return redirect(wanted)
    if page == "review" and b["state"] in ("created", "files_selected"):
        return redirect(wanted)
    if page == "finalize":
        return _finalize_page(b)
    if page == "result":
        return _result_page(b)
    return render_template(f"{page}.html", batch=b)


def _finalize_page(b: dict):
    bid, svc = b["id"], fm().service
    if b["state"] == "uploaded":
        return redirect(url_for("main.batch_page", bid=bid, page="result"))
    if b["state"] in ("created", "files_selected", "uploading", "cancelled"):
        return redirect(resume_url(b))
    firefly_ok, firefly_error = True, ""
    try:
        txns = svc.to_validated(bid, refresh_meta=True)
    except FireflyError as e:
        firefly_ok, firefly_error = False, str(e)
        txns = svc.load(bid)
    b = fm().repo.get_batch(bid)
    files = fm().repo.list_files(bid)
    summ = summary_mod.build_summary(txns, files)
    gate = summary_mod.evaluate_gate(summ, b["settings"], firefly_ok=firefly_ok, batch_state=b["state"])
    locked = svc.locked_ids(bid)
    problems, excluded = [], []
    for t in txns:
        if t.id in locked:
            continue
        item = {"id": t.id, "date": t.date, "description": t.description, "amount": str(t.amount or ""),
                "unreviewed": not t.reviewed, "messages": [m for m in t.all_messages if m["level"] != "info"]}
        if t.excluded:
            excluded.append(item)
        elif item["messages"] or item["unreviewed"]:
            problems.append(item)
    problems.sort(key=lambda i: (not any(m["level"] == "error" for m in i["messages"]), i["date"]))
    return render_template("finalize.html", batch=b, summary=summ, gate=gate, firefly_ok=firefly_ok,
                           firefly_error=firefly_error, problems=problems[:settings.FINALIZE_PREVIEW_MAX_ROWS],
                           problem_total=len(problems), excluded=excluded[:settings.FINALIZE_PREVIEW_MAX_ROWS],
                           notes=b["settings"].get("prepare_notes", []))


def _result_page(b: dict):
    if b["state"] in ("created", "files_selected", "parsed", "reviewing", "review_complete", "validated", "approved"):
        return redirect(resume_url(b))
    rows = fm().submitter.result_rows(b["id"])
    counts: dict = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return render_template("result.html", batch=b, rows=rows, counts=counts,
                           retryable=any(r["status"] in settings.UPLOAD_RETRYABLE_STATUSES for r in rows),
                           firefly_web_url=settings.FIREFLY_WEB_URL)


# ── generated assets (so CSP can stay strict: no inline style/script) ───────
@bp.get("/theme.css")
def theme_css():
    t = settings.UI_THEME
    lines = [":root{"]
    for k, v in t.items():
        if k in ("font_size_px", "radius_px"):
            lines.append(f"--{k.replace('_', '-')}:{v}px;")
        else:
            lines.append(f"--{k.replace('_', '-')}:{v};")
    lines.append(f"--divider-width:{settings.UI_DIVIDER_WIDTH_PX}px;--row-height:{settings.UI_TABLE_ROW_HEIGHT_PX}px;")
    lines.append(f"--left-pane:{settings.UI_DEFAULT_LEFT_PANE_PERCENT}%;}}")
    return Response("\n".join(lines), mimetype="text/css")


@bp.get("/api/config")
def api_config():
    return jsonify(
        shortcuts={k: {"combo": v[0], "label": v[1]} for k, v in settings.UI_SHORTCUTS.items()},
        columns=settings.REVIEW_TABLE_COLUMNS, filters=settings.REVIEW_FILTERS, icons=settings.UI_STATUS_ICONS,
        debounce_ms=settings.UI_AUTOSAVE_DEBOUNCE_MS, toast_ms=settings.UI_TOAST_DURATION_MS,
        default_left_percent=settings.UI_DEFAULT_LEFT_PANE_PERCENT, min_pane_px=settings.UI_MIN_PANE_PX,
        remember_pane=settings.UI_REMEMBER_PANE_WIDTH, focus_field=settings.UI_FOCUS_FIELD_ON_SELECT,
        types=settings.TRANSACTION_TYPES, reimbursement_tag=settings.REIMBURSEMENT_TAG,
        min_split_lines=settings.MIN_SPLIT_LINES, max_split_lines=settings.MAX_SPLIT_LINES,
        split_step=settings.UI_SPLIT_AMOUNT_STEP, tracking_start=settings.TRACKING_START_DATE.isoformat(),
        editor_fields=settings.UI_PRIMARY_EDITOR_FIELDS, editor_labels=settings.UI_EDITOR_LABELS,
        editor_json_fields=settings.UI_EDITOR_JSON_FIELDS,
        label_upload_format=settings.BATCH_LABEL_UPLOAD_FORMAT)


# ── JSON API ───────────────────────────────────────────────────────────────
@bp.get("/api/sources")
def api_sources():
    return jsonify(sources=source_registry.list_sources())


@bp.post("/api/metadata/refresh")
def api_refresh_metadata():
    return jsonify(fm().metadata.get(refresh=True).to_public())


@bp.get("/api/batches/<bid>/files")
def api_files(bid):
    _batch_or_404(bid)
    return jsonify(files=fm().service.list_files(bid), sources=source_registry.list_sources())


@bp.post("/api/batches/<bid>/files")
def api_add_files(bid):
    results = []
    for f in request.files.getlist("files"):
        try:
            info = fm().service.add_file(bid, f.filename or "", f.read())
            results.append({"name": f.filename, "ok": True, **info})
        except ServiceError as e:
            results.append({"name": f.filename, "ok": False, "error": str(e)})
    return jsonify(results=results, files=fm().service.list_files(bid))


@bp.delete("/api/batches/<bid>/files/<fid>")
def api_remove_file(bid, fid):
    fm().service.remove_file(bid, fid)
    return jsonify(ok=True)


@bp.put("/api/batches/<bid>/files/<fid>/source")
def api_set_source(bid, fid):
    fm().service.set_file_source(bid, fid, (request.get_json(silent=True) or {}).get("source_key", ""))
    return jsonify(ok=True)


@bp.post("/api/batches/<bid>/prepare")
def api_prepare(bid):
    info = fm().service.prepare(bid)
    return jsonify({**info, "redirect": url_for("main.batch_page", bid=bid, page="review")})


@bp.get("/api/batches/<bid>/transactions")
def api_transactions(bid):
    b = _batch_or_404(bid)
    svc = fm().service
    meta = fm().metadata.get()
    txns = svc.load(bid)
    locked = svc.locked_ids(bid)
    return jsonify(state=b["state"], label=b["label"], notes=b["settings"].get("prepare_notes", []),
                   transactions=[svc.public_transaction(t, meta, locked) for t in txns],
                   progress=svc.progress(txns), meta=meta.to_public(),
                   files=[{"name": f["original_name"], "source_key": f["source_key"]} for f in fm().repo.list_files(bid)])


@bp.patch("/api/batches/<bid>/transactions/<tid>")
def api_edit(bid, tid):
    changes = (request.get_json(silent=True) or {}).get("changes")
    if not isinstance(changes, dict) or not changes:
        raise ServiceError("No changes supplied.")
    svc = fm().service
    t = svc.edit_transaction(bid, tid, changes)
    meta = fm().metadata.get()
    return jsonify(transaction=svc.public_transaction(t, meta, svc.locked_ids(bid)),
                   progress=svc.progress(svc.load(bid)))


@bp.post("/api/batches/<bid>/complete")
def api_complete(bid):
    fm().service.complete_review(bid)
    return jsonify(redirect=url_for("main.batch_page", bid=bid, page="finalize"))


@bp.post("/api/batches/<bid>/reopen")
def api_reopen(bid):
    b = _batch_or_404(bid)
    if b["state"] in ("review_complete", "validated", "approved"):
        fm().repo.set_state(bid, "reviewing")
    return jsonify(redirect=url_for("main.batch_page", bid=bid, page="review"))


@bp.put("/api/batches/<bid>/final-settings")
def api_final_settings(bid):
    _batch_or_404(bid)
    data = request.get_json(silent=True) or {}
    allowed = {k: data[k] for k in settings.FINAL_SETTINGS_DEFAULTS if k in data}
    for k, default in settings.FINAL_SETTINGS_DEFAULTS.items():
        if k in allowed and isinstance(default, bool):
            allowed[k] = bool(allowed[k])
    if "label" in allowed:
        allowed["label"] = str(allowed["label"])[:120]
        fm().repo.set_label(bid, allowed["label"])
    fm().repo.update_batch_settings(bid, **allowed)
    return jsonify(ok=True)


@bp.post("/api/batches/<bid>/upload")
def api_upload(bid):
    """The ONLY route that writes to Firefly. Requires an explicit confirmation flag."""
    if not (request.get_json(silent=True) or {}).get("confirm"):
        raise ServiceError("Upload was not confirmed.")
    fm().submitter.approve(bid)
    out = fm().submitter.run(bid)
    return jsonify({**out, "redirect": url_for("main.batch_page", bid=bid, page="result")})


@bp.post("/api/batches/<bid>/retry")
def api_retry(bid):
    """Re-send only unsubmitted groups (after re-validating)."""
    if not (request.get_json(silent=True) or {}).get("confirm"):
        raise ServiceError("Retry was not confirmed.")
    fm().service.to_validated(bid, refresh_meta=True)
    fm().submitter.approve(bid)
    out = fm().submitter.run(bid)
    return jsonify({**out, "redirect": url_for("main.batch_page", bid=bid, page="result")})


@bp.post("/api/batches/<bid>/cancel")
def api_cancel(bid):
    fm().repo.set_state(bid, "cancelled")
    return jsonify(ok=True)
