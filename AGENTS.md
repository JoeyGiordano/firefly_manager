# AGENTS.md

## Commands

- Setup: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`; copy `.env.example` to `.env` and set `FIREFLY_TOKEN`. `TOKEN_STORAGE = "keychain"` in `settings.py` switches to macOS Keychain (`security add-generic-password -s firefly-manager -a firefly-api-token -w`).
- Before real use: in `settings.py`, set `FIREFLY_API_BASE_URL`/`FIREFLY_WEB_URL` and every `SOURCES[...].firefly_account_name` to exact Firefly names, or pin `firefly_account_id`.
- Start: `python main.py` → http://127.0.0.1:5055/. `main.py` refuses any non-loopback `HOST` and creates the data directories before starting Flask.
- Tests: `python -m unittest discover -s tests -t .` (`-t .` is required: tests import top-level `settings` and `tests.*`). Single test: `python -m unittest tests.test_web_flow.WebFlowTests.test_full_flow`. Suite is offline (fake Firefly) and fast.
- Verification is stdlib unittest only — no pytest, ruff/mypy, CI, pre-commit, or task-runner config in this repo.

## Tooling

- Use the configured `code-review-graph` MCP (see `opencode.jsonc`) as the first stop for callers, imports, flows, blast radius, and review context; call `get_minimal_context_tool` first.

## Architecture / where to change things

- `settings.py` is the single source of truth for every preference, threshold, state name, colour, shortcut, and magic number: add settings there and read them with `import settings`. The API token is the only exception (env / `.env` / Keychain via `core/env.py`).
- Entry flow: `main.py` → `review.app.create_app` (builds repo/metadata/service/submitter in `app.extensions["fm"]`, enforces loopback Host + CSRF on writes, allows `Origin: null`/`settings.ALLOWED_ORIGIN_HOSTS` for embedded previews, strict CSP) → `review.routes.bp`. API paths return JSON errors; other paths return HTML.
- `services/batch_service.py` orchestrates batches; `storage/repository.py` is the only SQL writer. `storage/db.py` uses `CREATE TABLE IF NOT EXISTS` with no migration framework, so schema changes need an explicit plan for existing `data/import_history.db`.
- UI settings reach the browser only through `/api/config` and the generated `/theme.css`; adding a `settings.UI_*` value usually requires wiring it into those routes. CSP forbids inline scripts/styles, and server data is inserted via `textContent`.
- Review editor: `settings.UI_PRIMARY_EDITOR_FIELDS` is the compact default; every other stored field is editable inside a collapsed `details` section (`review/static/js/review.js`). `settings.UI_EDITOR_JSON_FIELDS` are edited as JSON textareas and coerced in `services/batch_service.py:_apply_one`. `id`/`batch_id` stay non-editable because they are keys for the URL/journal.
- Finalize batch ID: `settings.FINAL_SETTINGS_DEFAULTS.label_overridden` controls whether `firefly/submission.py:approve()` stamps `BATCH_LABEL_UPLOAD_FORMAT` (date + exact time) or keeps the typed label. The stamp happens server-side only after the upload gate passes, and retries keep the same label.
- CSV flow: `settings.SOURCES[...]["reader"]` is a string; `processing/source_registry.py:get_reader()` resolves it via `processing/source_readers/__init__.py:READERS`. New bank = new `SOURCES` block (columns, `required_columns`, `date_formats`, sign rules, `firefly_account_name`); custom parsing = subclass `BaseSourceReader` and register it in `READERS`.
- `firefly/transactions.py` alone owns the Firefly payload schema (posted date is `book_date` by default via `settings.POSTED_DATE_FIELD`); `firefly/submission.py` journals payloads to SQLite before sending. The only HTTP routes that call the submitter are `/api/batches/<bid>/upload` and `/api/batches/<bid>/retry`, both requiring explicit `confirm`. Never blindly retry `submitted`/`duplicate_rejected` groups; `uncertain` retries force `error_if_duplicate_hash`.

## Test and data quirks

- `tests/base.py:AppTestCase` redirects `settings.DATA_DIR` and the three import dirs to a temp dir; `tests/fixtures.py:FakeFirefly` records posts and simulates outages/lost responses. Web tests must call `create_app(repo=..., client_factory=lambda: fake, secret_key=b"k"*32)` and GET `/` first to get a CSRF session.
- All CSV fixtures are synthetic. Venmo is intentionally `enabled: False` / `verified_sample: False`, and category/type rules are empty examples — do not enable or invent real-world values without a real export or known Firefly names.
- The browser UI has not been exercised in a real browser here; verify with a small batch before trusting screen flow.
- `.env` is gitignored; never commit it. Runtime artifacts are also gitignored: `data/import_history.db`, `data/.flask_secret`, `data/app.log`, `data/pending_batches/`, and `imports/{incoming,processed,rejected}/`. Do not edit or commit them; see README "Things to verify on first real use" before changing readers or payload details.
