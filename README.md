# Firefly Import

A local tool that turns bank CSV exports into reviewed, validated transactions in
[Firefly III](https://www.firefly-iii.org/) through its API. Python does the cleaning,
suggesting and validating; you review everything in a browser UI; **nothing is written to
Firefly until you press the Upload button on the Finalize page.**

## Setup

```bash
cd firefly_manager
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then paste your Firefly personal access token into .env
python main.py              # opens http://127.0.0.1:5055/
```

Create the token in Firefly: *Options → Profile → OAuth → Personal Access Tokens*.
Prefer the macOS Keychain? Set `TOKEN_STORAGE = "keychain"` in `settings.py` and run:
`security add-generic-password -s firefly-manager -a firefly-api-token -w`

Then edit **`settings.py`** (the one file for every setting):
`FIREFLY_API_BASE_URL`, and the `firefly_account_name` of each entry in `SOURCES`
(these must match your Firefly account names exactly, or pin `firefly_account_id`).

Run the tests: `python -m unittest discover -s tests -t .`

## The workflow

1. **Home** – checks the connection and loads accounts/categories/budgets/tags/bills.
2. **Import** – add CSVs, pick the source for each. Wrong-file/header mismatches are rejected with the missing columns named.
3. **Review** – table on the left, fast editor on the right. Amount, description and date are shown as text; the flow is Category → Tags → Type → **Mark reviewed & next**. `Enter` commits the current value and jumps to the review button; `Shift+Enter` commits and moves to the next field. The cursor starts in Category. Category and tag suggestions use a light dropdown aligned to the input; Backspace in an empty tag box removes the last tag. "Allow new" checkboxes beside Category and Tags create values in Firefly when you type them, including inside split lines. Splits are behind a **Split transaction** button and use the same category/tag controls as the main editor. Edits autosave; shortcuts are under `Alt+/`.
4. **Finalize** – totals, warnings/errors, final settings. Upload is disabled while blocking errors exist; warnings and unreviewed rows need an explicit tick-box. The batch ID/label defaults to date + exact upload time; type in the field to override it.
5. **Result** – per-transaction status and read-back verification. Retry sends only unsent groups.

## Where things live

| To change… | Edit |
|---|---|
| Any option, rule, threshold, shortcut, colour, column, state name | `settings.py` (defaults) or the **Settings** page in the UI (persistent overrides) |
| Add a bank/account | new entry in `settings.SOURCES` (+ a reader class only if its CSV needs special handling) |
| How a CSV is parsed | `processing/source_readers/` (base class is config-driven) |
| Category / type / tag suggestions | rules in `settings.py`; logic in `processing/categorization.py` |
| Validation rules | `processing/validation.py` |
| Duplicate / transfer matching | `processing/duplicates.py` |
| What is sent to Firefly | `firefly/transactions.py` (only file that knows the payload schema) |
| API calls / pagination | `firefly/api.py`, `firefly/metadata.py` |
| Submission, retries, journal | `firefly/submission.py` |
| Screens | `review/templates/`, `review/static/{css,js}/` |
| Routes | `review/routes.py` |

```
main.py            start the app
settings.py        ALL settings
core/              env/token loading, settings overrides, logging with secret redaction
storage/           SQLite schema + repository (the only SQL)
processing/        readers, normalization, suggestions, duplicates, splits, validation
firefly/           API client, metadata cache, payload builder, journaled submission
services/          orchestration used by the web layer, finalize summary/gate
review/            Flask app, routes, templates, static assets
tests/             unittest suite with synthetic fixtures and a fake Firefly
```

**Adding a new source:** copy a block in `SOURCES`, set `columns`, `required_columns`,
`date_formats`, sign rules and the Firefly account name. If it needs custom logic, subclass
`BaseSourceReader` in `processing/source_readers/` and register it in that package's `READERS`.

## Settings page

Use the **Settings** link in the top bar to browse and edit every uppercase value from `settings.py`, including admin/security options. Settings are grouped into collapsible sections taken from the numbered headings in `settings.py`; search and Expand/Collapse all work across the groups. Values are saved to the local SQLite database (`app_settings`) and applied to the running process immediately; `main.py` reloads them on startup. Some server-startup values (HOST, PORT, DB_PATH, template/static folders) only fully take effect after restarting. "Reset" removes an override and returns to the value in `settings.py`. The Firefly API token is never listed here — it still comes from the environment, `.env`, or the macOS Keychain.

## Safety design

- Loopback only (`main.py` refuses a non-loopback `HOST`); Host checks, CSRF token on every write, strict CSP, no inline scripts, all page text inserted via `textContent`. Embedded previews sending `Origin: null` are accepted; add other preview hostnames to `settings.ALLOWED_ORIGIN_HOSTS` if you front the app with a proxy.
- The API token is read server-side only; it is never sent to the browser or logged (redacted).
- Uploaded files are copied under `data/pending_batches/` with sanitised names; originals are never touched or deleted.
- Upload is a **journal**: every payload is snapshotted to SQLite first; each group is marked `sending` before the request. A timeout or crash leaves it `uncertain`, never silently "failed" or re-sent. Uncertain retries force Firefly's duplicate-hash protection. Submitted groups are locked and never re-sent.
- Duplicates: source IDs and fingerprints are remembered after a successful upload; identical rows within one file get an occurrence counter so real repeat purchases are not mistaken for duplicates. History warnings explicitly say they are **local-only** and that Firefly was not checked. On a batch you can ignore local history entirely (also suppresses the exact-CSV warning), or dismiss an individual warning on the Finalize page. The Settings page can clear history or sync it against Firefly; sync rechecks remembered groups (even rows already marked missing) plus the upload journal, rebuilds history for groups that still exist, and marks groups Firefly no longer has as inactive. A full clear also removes completed imports and their local files; in-progress batches can be deleted from the button next to Resume. Firefly's own `error_if_duplicate_hash` protection is always separate and still applies.
- Money is `Decimal` end to end; the file's sign is only reinterpreted where the source config says so (the credit-card export, by Transaction Type).
- Rows before `TRACKING_START_DATE` are auto-excluded (you can re-include them).

## Things to verify on first real use

These could not be checked without your real data/instance, so each is a setting or one small function:

1. **Real CSV samples were not available to me**, only the spec. Readers follow the spec's column lists; the tests use *synthetic* fixtures. Date formats are tried explicitly in order (`%Y-%m-%d`, `%m/%d/%Y`, `%m/%d/%y`) — adjust `date_formats` if your exports differ. A failed parse leaves the field blank with a blocking error, never a guess.
2. **Firefly payload details** (`firefly/transactions.py`): the posted date is sent as `book_date` (`POSTED_DATE_FIELD`, set `None` to disable); dates are sent as ISO date-times in `TIMEZONE`. Import 2–3 test rows (one expense, one transfer, one split) into a scratch Firefly and check them before a full batch.
3. **Venmo is disabled** (`"enabled": False`) because no real export was available. Headers, the −4h shift, ID-less summary rows (skipped visibly, not blindly dropped) and funding-source transfers are implemented from the old workflow notes; confirm and enable.
4. **The browser UI has not been exercised in a real browser** here. The server side (all routes, validation, uploads) is covered by tests and the JavaScript passes syntax checks, but please click through a small batch first and report anything odd.
5. Category/type rules in `settings.py` are empty examples — your Firefly category names weren't known. Until you add rules, categories are left blank (a warning) rather than guessed.
6. Transfers: Python only *flags* possible transfers (keyword or matching row in another file). Add `known_account_rules` once you know how your bank words them, or set `TRANSFER_KEYWORD_AUTO_APPLY`.
