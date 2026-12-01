"""
settings.py — THE ONE PLACE FOR EVERY SETTING.
================================================================================
Every preference, option list, threshold, template string, colour, shortcut,
state name and "magic number" used anywhere in this application lives in this
file.  If you add a new setting in the future, add it HERE and read it from
code with `import settings` — never hard-code a value in another module.

Only one thing is deliberately NOT here: the Firefly API token (a secret).
It is read from the environment / .env file / macOS Keychain (see section 2).

Sections
    1. Paths
    2. Local web server & security
    3. Firefly III connection
    4. Finance defaults (dates, currency, timezone)
    5. Firefly payload options
    6. Reimbursements, tags, counterparties
    7. Batch lifecycle & status vocabularies
    8. File reading & text cleaning
    9. Duplicate / transfer-match detection
   10. Suggestions (transaction type, categories, tags)
   11. Validation thresholds
   12. Import sources (one entry per bank/account)
   13. Review UI (columns, shortcuts, layout, theme)
   14. Logging
================================================================================
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

# ──────────────────────────────────────────────────────────────────────────────
# 1. PATHS
# ──────────────────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "import_history.db"
PENDING_BATCHES_DIR = DATA_DIR / "pending_batches"   # uploaded CSV copies live here
INCOMING_DIR = BASE_DIR / "imports" / "incoming"
PROCESSED_DIR = BASE_DIR / "imports" / "processed"
REJECTED_DIR = BASE_DIR / "imports" / "rejected"
FLASK_SECRET_KEY_FILE = DATA_DIR / ".flask_secret"    # generated on first run
LOG_FILE = DATA_DIR / "app.log"
ENV_FILE = BASE_DIR / ".env"
TEMPLATE_DIR = BASE_DIR / "review" / "templates"
STATIC_DIR = BASE_DIR / "review" / "static"

# After a fully successful upload, move the app's *copy* of each CSV to PROCESSED_DIR.
# (The original download in your Downloads folder is never touched.)
MOVE_PROCESSED_FILES = True
# When a file fails header/format validation, move the app's copy to REJECTED_DIR.
MOVE_REJECTED_FILES = True

# ──────────────────────────────────────────────────────────────────────────────
# 2. LOCAL WEB SERVER & SECURITY
# ──────────────────────────────────────────────────────────────────────────────
HOST = "127.0.0.1"                 # MUST be loopback. main.py refuses anything else.
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# Extra Origin hostnames allowed for writes when a local preview/proxy fronts the app.
# Loopback hosts are always allowed; the CSRF token is still required on every write.
ALLOWED_ORIGIN_HOSTS = ()
PORT = 5055
OPEN_BROWSER_ON_START = True
BROWSER_OPEN_DELAY_SECONDS = 1.0
MAX_UPLOAD_MB = 25
ALLOWED_UPLOAD_EXTENSIONS = (".csv",)
SECRET_KEY_BYTES = 32
CSRF_HEADER_NAME = "X-CSRF-Token"
CSRF_SESSION_KEY = "csrf_token"
CSRF_TOKEN_BYTES = 24
SESSION_COOKIE_NAME = "firefly_manager_session"
STORED_FILENAME_MAX_LENGTH = 120

# ──────────────────────────────────────────────────────────────────────────────
# 3. FIREFLY III CONNECTION
# ──────────────────────────────────────────────────────────────────────────────
FIREFLY_API_BASE_URL = "http://localhost/api/v1"
FIREFLY_WEB_URL = "http://localhost"            # used for "open in Firefly" links
FIREFLY_REQUEST_TIMEOUT_SECONDS = 30
FIREFLY_CONNECT_TIMEOUT_SECONDS = 5
FIREFLY_PAGE_LIMIT = 100                         # rows per page when paginating
FIREFLY_MAX_PAGES = 200                          # safety stop for pagination loops
FIREFLY_USER_AGENT = "firefly-manager/0.1 (local)"
FIREFLY_ACCEPT_HEADER = "application/vnd.api+json"
FIREFLY_CONTENT_TYPE_HEADER = "application/json"

# Token location: "env" (FIREFLY_TOKEN in the environment or .env) or "keychain".
TOKEN_STORAGE = "env"
TOKEN_ENV_VAR = "FIREFLY_TOKEN"
KEYCHAIN_SERVICE = "firefly-manager"
KEYCHAIN_ACCOUNT = "firefly-api-token"

# Which Firefly account types to load into the account dropdowns.
# Add "liabilities" if you model any account (e.g. the credit card) as a liability.
FIREFLY_ACCOUNT_TYPES = ["asset"]
METADATA_STALE_AFTER_SECONDS = 600               # reuse cached metadata this long
REQUIRE_FRESH_METADATA_FOR_UPLOAD = True         # always refresh right before upload
VERIFY_AFTER_UPLOAD = True                       # read each group back from Firefly

# ──────────────────────────────────────────────────────────────────────────────
# 4. FINANCE DEFAULTS
# ──────────────────────────────────────────────────────────────────────────────
TRACKING_START_DATE = date(2026, 8, 10)          # opening balances = end of Aug 9, 2026
OPENING_BALANCE_DATE = date(2026, 8, 9)
PRIMARY_CURRENCY = "USD"
TIMEZONE = "America/New_York"                    # used when building API date-times
# Rows dated before TRACKING_START_DATE are auto-excluded (you can re-include them).
AUTO_EXCLUDE_BEFORE_TRACKING_START = True
MONEY_QUANTUM = "0.01"                           # Decimal quantum for amounts
MAX_AMOUNT_DECIMAL_PLACES_ACCEPTED = 4           # reject nonsense like 1.23456
DATE_DISPLAY_FORMAT = "%Y-%m-%d"                 # internal ISO storage format
# Time-of-day sent to Firefly when the source gives no time (API needs a time part).
PAYLOAD_DEFAULT_TIME = "00:00:00"

# ──────────────────────────────────────────────────────────────────────────────
# 5. FIREFLY PAYLOAD OPTIONS
# ──────────────────────────────────────────────────────────────────────────────
TRANSACTION_TYPES = ["expense", "income", "transfer"]
FIREFLY_TYPE_MAP = {"expense": "withdrawal", "income": "deposit", "transfer": "transfer"}
FIREFLY_TYPE_MAP_REVERSE = {v: k for k, v in FIREFLY_TYPE_MAP.items()}
APPLY_RULES_DEFAULT = False                      # Firefly rules during upload
FIRE_WEBHOOKS = False
ERROR_IF_DUPLICATE_HASH = True                   # Firefly-side duplicate protection
# Firefly field used to store the bank "Posted Date". Set to None to not send it.
# Options Firefly supports: book_date, process_date, interest_date, due_date,
# payment_date, invoice_date.
POSTED_DATE_FIELD = "book_date"
# Template for Firefly's `internal_reference`. Tokens: {source_key} {external_id}
# {fingerprint} {batch_id}
INTERNAL_REFERENCE_TEMPLATE = "{source_key}:{external_id_or_fingerprint}"
INTERNAL_REFERENCE_FINGERPRINT_CHARS = 12
SEND_EXTERNAL_ID = True
# Title used for the Firefly group when a transaction is split. Tokens: {description}
GROUP_TITLE_TEMPLATE = "{description}"
FIREFLY_DESCRIPTION_MAX_LENGTH = 1000
FIREFLY_NOTES_MAX_LENGTH = 32000
MAX_SPLIT_LINES = 30
MIN_SPLIT_LINES = 2
DUPLICATE_ERROR_MARKERS = ("duplicate",)         # substrings in API error => dup
# HTTP statuses on which the submitter stops the whole run (auth/unavailable).
SUBMIT_ABORT_STATUSES = (401, 403, 502, 503, 504)

# ──────────────────────────────────────────────────────────────────────────────
# 6. REIMBURSEMENTS, TAGS, COUNTERPARTIES
# ──────────────────────────────────────────────────────────────────────────────
REIMBURSEMENT_TAG = "Reimbursement"
REIMBURSEMENT_NOTE = ""                          # optional text appended to notes
ALLOW_NEW_TAGS = False                           # False => unknown tags are blocking errors
ALWAYS_ALLOWED_TAGS = [REIMBURSEMENT_TAG]        # exempt from the unknown-tag check
# Default Firefly counterparty name for expenses/income:
#   "merchant"              -> bank merchant name only (blank if none)
#   "merchant_or_description" -> merchant, else cleaned description
#   "blank"                 -> leave empty
COUNTERPARTY_DEFAULT = "merchant"
COUNTERPARTY_MAX_LENGTH = 255

# ──────────────────────────────────────────────────────────────────────────────
# 7. BATCH LIFECYCLE & STATUS VOCABULARIES
# ──────────────────────────────────────────────────────────────────────────────
BATCH_STATES = [
    "created", "files_selected", "parsed", "reviewing", "review_complete",
    "validated", "approved", "uploading", "partially_uploaded", "uploaded",
    "failed", "cancelled",
]
# state -> states it may move to. Anything else raises InvalidTransition.
BATCH_TRANSITIONS = {
    "created": ["files_selected", "cancelled"],
    "files_selected": ["files_selected", "parsed", "cancelled"],
    "parsed": ["reviewing", "cancelled"],
    "reviewing": ["reviewing", "review_complete", "cancelled"],
    "review_complete": ["reviewing", "validated", "cancelled"],
    "validated": ["reviewing", "validated", "approved", "cancelled"],
    "approved": ["uploading", "reviewing", "validated"],
    "uploading": ["uploaded", "partially_uploaded", "failed"],
    "partially_uploaded": ["reviewing", "validated", "approved", "uploaded"],
    "failed": ["reviewing", "validated", "approved"],
    "uploaded": [],
    "cancelled": [],
}
EDITABLE_BATCH_STATES = ["parsed", "reviewing", "review_complete", "validated",
                         "partially_uploaded", "failed"]
RESUMABLE_BATCH_STATES = ["created", "files_selected", "parsed", "reviewing",
                          "review_complete", "validated", "partially_uploaded", "failed"]

MESSAGE_LEVELS = ["error", "warning", "info"]
UPLOAD_GROUP_STATUSES = ["pending", "sending", "submitted", "failed", "uncertain",
                         "duplicate_rejected", "cancelled"]
UPLOAD_DONE_STATUSES = ["submitted", "duplicate_rejected"]       # never resend these
UPLOAD_LOCKED_STATUSES = ["submitted", "duplicate_rejected", "sending", "uncertain"]
UPLOAD_RETRYABLE_STATUSES = ["pending", "failed", "uncertain"]

# Defaults for the "Final settings" section of the finalize page.
FINAL_SETTINGS_DEFAULTS = {
    "apply_rules": APPLY_RULES_DEFAULT,
    "allow_warnings": False,
    "include_unreviewed": False,
    "label": "",
    "label_overridden": False,                   # True => keep the typed label; False => stamp at upload
}
BATCH_LABEL_TEMPLATE = "Import {date}"           # placeholder until upload stamps the final label
BATCH_LABEL_DATE_FORMAT = "%Y-%m-%d"
BATCH_LABEL_UPLOAD_FORMAT = "%Y-%m-%d %H:%M:%S"  # exact local time stamped when upload starts
BATCH_LIST_LIMIT = 15                            # recent batches shown on home page

# ──────────────────────────────────────────────────────────────────────────────
# 8. FILE READING & TEXT CLEANING
# ──────────────────────────────────────────────────────────────────────────────
CSV_ENCODINGS = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]   # tried in order
CSV_HEADER_SCAN_ROWS = 15                        # how far down to look for headers
CSV_MAX_ROWS = 20000                             # sanity limit per file
CSV_MAX_FILE_MB = 25
CLEAN_REMOVE_REPLACEMENT_CHARS = True            # drop U+FFFD (broken emoji bytes)
CLEAN_STRIP_CONTROL_CHARS = True
CLEAN_COLLAPSE_WHITESPACE = True
FILE_HASH_ALGORITHM = "sha256"

# ──────────────────────────────────────────────────────────────────────────────
# 9. DUPLICATE / TRANSFER-MATCH DETECTION
# ──────────────────────────────────────────────────────────────────────────────
FINGERPRINT_HASH_LENGTH = 32
# Fields used in the fingerprint (identical rows get an occurrence counter, so
# genuinely repeated purchases are NOT treated as duplicates of each other).
FINGERPRINT_FIELDS = ["source_key", "date", "posted_date", "amount", "description"]
TRANSFER_MATCH_DAY_TOLERANCE = 3                 # days apart for cross-file matches
TRANSFER_MATCH_ENABLED = True
# Possible transfers found by keyword or by a matching row in another file are only
# FLAGGED for you. Set True to pre-select "transfer" (you must still pick the account).
TRANSFER_KEYWORD_AUTO_APPLY = False
TRANSFER_CROSS_FILE_AUTO_APPLY = False

# ──────────────────────────────────────────────────────────────────────────────
# 10. SUGGESTIONS
# ──────────────────────────────────────────────────────────────────────────────
SUGGESTION_CONFIDENCE = {
    "merchant_exact": 0.95,
    "keyword": 0.75,
    "bank_category": 0.60,
    "type_from_sign": 0.80,
    "type_from_hint": 0.90,
    "transfer_keyword": 0.50,
    "transfer_known_account": 0.85,
    "transfer_cross_file": 0.70,
    "venmo_funding": 0.95,
}
LOW_CONFIDENCE_THRESHOLD = 0.65                  # below this => review warning

# Transaction-type suggestion rules.
TYPE_SUGGESTION = {
    # Bank "Transaction Type" values (case-insensitive) that force a suggestion.
    "by_source_type_hint": {"interest": "income"},
    # Otherwise: negative amount => expense, positive => income.
    "by_amount_sign": {"negative": "expense", "positive": "income"},
    # Description patterns that suggest a transfer (regex, case-insensitive).
    "transfer_keyword_rules": [
        {"pattern": r"\b(TRANSFER|XFER)\b", "sources": None,
         "reason": "Description mentions a transfer"},
    ],
    # Descriptions that name one of your own accounts (regex -> Firefly account NAME).
    # Fill these in once you know how your bank words transfers, e.g.:
    #   {"pattern": r"6946", "sources": ["truist_checking"],
    #    "other_account_name": "Truist Money Market"},
    "known_account_rules": [],
}

# Category / tag suggestion rules, in priority order:
#   1. merchant_exact   2. description_keywords   3. bank_category
# A mapped category that does not exist in Firefly is NOT applied (and you are told).
CATEGORIZATION = {
    # Bank merchant name (case-insensitive exact) -> Firefly category name
    #   e.g. "Starbucks": "Coffee",
    "merchant_exact": {},
    # Bank "Category name" or "Category name/Sub-category name" -> Firefly category
    #   e.g. "Food and Drink/Restaurants": "Dining",
    "bank_category": {},
    # [{"keywords": ["KROGER", "SAFEWAY"], "category": "Groceries", "tags": []}]
    "description_keywords": [],
    "skip_for_types": ["transfer"],
}

# ──────────────────────────────────────────────────────────────────────────────
# 11. VALIDATION THRESHOLDS
# ──────────────────────────────────────────────────────────────────────────────
UNUSUAL_AMOUNT_THRESHOLD = "10000.00"            # warn on |amount| >= this
WARN_ON_EXPENSE_POSITIVE_AMOUNT = True
WARN_ON_INCOME_NEGATIVE_AMOUNT = True
WARN_ON_MISSING_POSTED_DATE = True
WARN_ON_MISSING_CATEGORY = True
WARN_ON_MISSING_COUNTERPARTY = False
FINALIZE_PREVIEW_MAX_ROWS = 500                  # rows listed on the finalize page

# ──────────────────────────────────────────────────────────────────────────────
# 12. IMPORT SOURCES
# ──────────────────────────────────────────────────────────────────────────────
# One entry per bank/account.  The upload dropdown, the readers, the account
# mapping and the sign rules all come from here.
#
#   reader                class name registered in processing/source_readers
#   enabled               False hides the source from the dropdown
#   verified_sample       False => reader is built from documentation only
#   columns               normalized field -> CSV header (exact, case-insensitive)
#   required_columns      headers that MUST exist or the file is rejected
#   date_formats          strptime formats tried IN ORDER (no locale guessing)
#   sign_mode             "as_is" (file sign is right) | "by_type" (use sign_by_type)
#   sign_by_type          bank type -> +1/-1 applied to abs(amount)
#   firefly_account_name  exact Firefly account name for this source
#   firefly_account_id    set to pin the account by id (overrides name matching)
#   account_suffix        last digits; fallback match against account number/name
_TRUIST_BANK_COLUMNS = {
    "date": "Transaction Date",
    "posted_date": "Posted Date",
    "type_hint": "Transaction Type",
    "external_id": "Check/Serial #",
    "description": "Full description",
    "merchant": "Merchant name",
    "source_category": "Category name",
    "source_subcategory": "Sub-category name",
    "amount": "Amount",
    "balance": "Daily Posted Balance",
}
_TRUIST_DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"]

SOURCES = {
    "truist_checking": {
        "label": "Truist Checking — 6814",
        "institution": "Truist",
        "reader": "TruistCheckingReader",
        "enabled": True,
        "verified_sample": True,
        "delimiter": ",",
        "columns": _TRUIST_BANK_COLUMNS,
        "required_columns": ["Transaction Date", "Posted Date", "Transaction Type",
                             "Full description", "Amount"],
        "date_formats": _TRUIST_DATE_FORMATS,
        "sign_mode": "as_is",
        "sign_by_type": {},
        "firefly_account_name": "Truist Checking",
        "firefly_account_id": None,
        "account_suffix": "6814",
        "can_represent": ["expense", "income", "transfer"],
    },
    "truist_mma": {
        "label": "Truist Money Market (MMA) — 6946",
        "institution": "Truist",
        "reader": "TruistMMAReader",
        "enabled": True,
        "verified_sample": True,
        "delimiter": ",",
        "columns": _TRUIST_BANK_COLUMNS,
        "required_columns": ["Transaction Date", "Posted Date", "Transaction Type",
                             "Full description", "Amount"],
        "date_formats": _TRUIST_DATE_FORMATS,
        "sign_mode": "as_is",
        "sign_by_type": {},
        "firefly_account_name": "Truist Money Market",
        "firefly_account_id": None,
        "account_suffix": "6946",
        "can_represent": ["expense", "income", "transfer"],
    },
    "truist_credit_card": {
        "label": "Truist Credit Card — 9551",
        "institution": "Truist",
        "reader": "TruistCreditCardReader",
        "enabled": True,
        "verified_sample": True,
        "delimiter": ",",
        "columns": {
            "date": "Transaction Date",
            "posted_date": "Posted Date",
            "type_hint": "Transaction Type",
            "external_id": "Check/Serial #",
            "description": "Description",
            "amount": "Amount",
        },
        "required_columns": ["Transaction Date", "Posted Date", "Transaction Type",
                             "Description", "Amount"],
        "date_formats": _TRUIST_DATE_FORMATS,
        # The card export shows positive amounts for BOTH Debit and Credit rows,
        # so the sign is derived from the Transaction Type, never blindly flipped.
        "sign_mode": "by_type",
        "sign_by_type": {"debit": -1, "credit": +1},
        "firefly_account_name": "Truist Credit Card",
        "firefly_account_id": None,
        "account_suffix": "9551",
        "can_represent": ["expense", "income", "transfer"],
    },
    # ── Venmo ────────────────────────────────────────────────────────────────
    # DISABLED by default: no real Venmo export was available when this reader
    # was written.  Check the headers against a real export, then set
    # "enabled": True and "verified_sample": True.
    "venmo": {
        "label": "Venmo (unverified)",
        "institution": "Venmo",
        "reader": "VenmoReader",
        "enabled": False,
        "verified_sample": False,
        "delimiter": ",",
        "columns": {
            "date": "Datetime",
            "external_id": "ID",
            "note": "Note",
            "from": "From",
            "to": "To",
            "amount": "Amount (total)",
            "funding_source": "Funding Source",
        },
        "required_columns": ["Datetime", "ID", "Amount (total)"],
        "date_formats": ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"],
        "datetime_offset_hours": -4,             # earlier workflow: Datetime minus 4h
        "sign_mode": "as_is",
        "sign_by_type": {},
        "description_template": "{note} - {from} --> {to}",
        "clear_notes": True,
        "firefly_account_name": "Venmo",
        "firefly_account_id": None,
        "account_suffix": "",
        # Funding Source values that mean "paid from Venmo balance" (no transfer made).
        "funding_ignore_values": ["", "venmo balance", "venmo"],
        # Funding Source text (case-insensitive substring) -> Firefly account NAME.
        #   e.g. "truist checking": "Truist Checking",
        "funding_source_accounts": {},
        "funding_payment_method": "ACH Transfer",
        "funding_external_id_suffix": " Transfer",
        "can_represent": ["expense", "income", "transfer"],
    },
}

# ──────────────────────────────────────────────────────────────────────────────
# 13. REVIEW UI
# ──────────────────────────────────────────────────────────────────────────────
UI_APP_NAME = "Firefly Import"
UI_DEFAULT_LEFT_PANE_PERCENT = 58
UI_MIN_PANE_PX = 320
UI_DIVIDER_WIDTH_PX = 7
UI_AUTOSAVE_DEBOUNCE_MS = 450
UI_REMEMBER_PANE_WIDTH = True                    # stores width in browser localStorage
UI_FOCUS_FIELD_ON_SELECT = "txn_type"            # editor field id to focus on select
UI_TOAST_DURATION_MS = 3500
UI_TABLE_ROW_HEIGHT_PX = 30
UI_SPLIT_AMOUNT_STEP = "0.01"

# Only these editor fields are visible by default; the rest are grouped into
# collapsible sections. Every field we display is editable.
UI_PRIMARY_EDITOR_FIELDS = ["category", "txn_type", "description", "amount", "date", "reviewed"]
UI_EDITOR_LABELS = {
    "txn_type": "Transaction type", "category": "Category", "description": "Description",
    "amount": "Amount", "date": "Transaction date", "posted_date": "Posted date",
    "time": "Transaction time", "account_id": "Source account", "counterparty": "Counterparty",
    "other_account_id": "Other account", "external_id": "External ID", "currency": "Currency",
    "merchant": "Merchant", "source_type": "Bank transaction type", "source_category": "Bank category",
    "source_subcategory": "Bank subcategory", "budget": "Budget", "bill": "Bill", "tags": "Tags",
    "notes": "Notes", "reimbursement": "Reimbursement", "excluded": "Exclude from upload",
    "reviewed": "Reviewed", "splits": "Split lines", "generated": "Generated transfer",
    "hints": "Reader hints", "suggestions": "Suggestions", "normalized": "Original normalized values",
    "flags": "Static flags", "field_origin": "Field origins",
}
# These importer-owned mappings are exposed as editable JSON in a collapsed section.
UI_EDITOR_JSON_FIELDS = ["hints", "suggestions", "normalized", "flags", "field_origin"]

# Left-pane columns. type: text | money | date | status | flags | category
REVIEW_TABLE_COLUMNS = [
    {"key": "status", "label": "", "type": "status", "width": 34},
    {"key": "date", "label": "Date", "type": "date", "width": 92},
    {"key": "posted_date", "label": "Posted", "type": "date", "width": 92},
    {"key": "description", "label": "Description", "type": "text", "width": 300},
    {"key": "amount", "label": "Amount", "type": "money", "width": 96},
    {"key": "account", "label": "Account", "type": "text", "width": 150},
    {"key": "txn_type", "label": "Type", "type": "text", "width": 78},
    {"key": "category", "label": "Category", "type": "text", "width": 150},
    {"key": "merchant", "label": "Merchant", "type": "text", "width": 160},
    {"key": "flags", "label": "Flags", "type": "flags", "width": 82},
]
REVIEW_FILTERS = [
    ("all", "All"), ("unreviewed", "Unreviewed"), ("warnings", "Warnings"),
    ("errors", "Errors"), ("duplicates", "Possible duplicates"),
    ("splits", "Splits"), ("reimbursement", "Reimbursements"),
    ("excluded", "Excluded"),
]
UI_STATUS_ICONS = {
    "reviewed": "✓", "warning": "!", "error": "✕", "duplicate": "D",
    "split": "S", "reimbursement": "R", "excluded": "–", "locked": "🔒",
    "transfer_match": "⇄",
}

# Keyboard shortcuts.  Syntax: "Mod+Enter", "Alt+ArrowDown", "Alt+KeyJ" …
#   Mod = Cmd on macOS / Ctrl elsewhere.  Letters use event.code ("KeyJ") so
#   macOS Option-key characters don't interfere.
UI_SHORTCUTS = {
    "next": ("Alt+ArrowDown", "Next transaction"),
    "previous": ("Alt+ArrowUp", "Previous transaction"),
    "reviewed_next": ("Mod+Enter", "Mark reviewed and go to next"),
    "toggle_reviewed": ("Alt+KeyV", "Toggle reviewed"),
    "toggle_reimbursement": ("Alt+KeyR", "Toggle reimbursement"),
    "toggle_exclude": ("Alt+KeyX", "Toggle exclude from upload"),
    "add_split": ("Alt+KeyS", "Add split line"),
    "save": ("Mod+KeyS", "Save current edits now"),
    "focus_table": ("Alt+KeyT", "Focus transaction table"),
    "focus_editor": ("Alt+KeyE", "Focus editor"),
    "toggle_source": ("Alt+KeyD", "Show/hide original source data"),
    "focus_search": ("Alt+KeyF", "Search transactions"),
    "help": ("Alt+Slash", "Show/hide this help"),
}

# Colours become CSS variables (see review/templates/base.html).
UI_THEME = {
    "bg": "#eef0ee", "surface": "#fbfbfa", "surface_alt": "#e4e8e5",
    "ink": "#1d2a27", "ink_soft": "#5b6a65", "line": "#c9d1cd",
    "accent": "#0f6b5c", "accent_ink": "#ffffff", "accent_soft": "#d3ebe5",
    "selected_row": "#cfe8e1", "selected_edge": "#0f6b5c",
    "ok": "#2f7d4f", "warn": "#a86a00", "warn_soft": "#f7e8c8",
    "error": "#b3261e", "error_soft": "#f6d9d6", "suggested": "#6a4fb3",
    "suggested_soft": "#e9e3f7", "info_soft": "#dde8f3",
    "font_ui": "'Avenir Next', 'Segoe UI', system-ui, -apple-system, sans-serif",
    "font_mono": "'SF Mono', 'Menlo', 'Consolas', monospace",
    "font_size_px": 14, "radius_px": 5,
}

# ──────────────────────────────────────────────────────────────────────────────
# 14. LOGGING
# ──────────────────────────────────────────────────────────────────────────────
LOG_LEVEL = "INFO"
LOG_TO_FILE = True
LOG_TO_CONSOLE = True
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3
LOG_SECRET_MASK = "***"
# Never log descriptions/amounts. Keep it that way unless you are debugging.
LOG_TRANSACTION_DETAILS = False
