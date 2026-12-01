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
3. **Review** – table on the left, editor on the right. Only the fields you edit most are open by default; every other field (Firefly, bank/import, splits, original CSV columns, importer JSON) sits in a labelled section and is editable. Suggested values are purple until you mark the row reviewed or edit them. Edits autosave; keyboard shortcuts are under `Alt+/`.
4. **Finalize** – totals, warnings/errors, final settings. Upload is disabled while blocking errors exist; warnings and unreviewed rows need an explicit tick-box. The batch ID/label defaults to date + exact upload time; type in the field to override it.
5. **Result** – per-transaction status and read-back verification. Retry sends only unsent groups.

## Where things live

| To change… | Edit |
|---|---|
| Any option, rule, threshold, shortcut, colour, column, state name | `settings.py` |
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
core/              env/token loading, logging with secret redaction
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

## Safety design

- Loopback only (`main.py` refuses a non-loopback `HOST`); Host checks, CSRF token on every write, strict CSP, no inline scripts, all page text inserted via `textContent`. Embedded previews sending `Origin: null` are accepted; add other preview hostnames to `settings.ALLOWED_ORIGIN_HOSTS` if you front the app with a proxy.
- The API token is read server-side only; it is never sent to the browser or logged (redacted).
- Uploaded files are copied under `data/pending_batches/` with sanitised names; originals are never touched or deleted.
- Upload is a **journal**: every payload is snapshotted to SQLite first; each group is marked `sending` before the request. A timeout or crash leaves it `uncertain`, never silently "failed" or re-sent. Uncertain retries force Firefly's duplicate-hash protection. Submitted groups are locked and never re-sent.
- Duplicates: source IDs and fingerprints are remembered after a successful upload; identical rows within one file get an occurrence counter so real repeat purchases are not mistaken for duplicates.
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
