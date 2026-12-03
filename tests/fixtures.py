"""
Synthetic test fixtures. They follow the column layouts in the project spec; they
are NOT real bank data. Swap in sanitized real exports when you have them.
"""
from __future__ import annotations

import csv
import io
import itertools
import tempfile
from pathlib import Path

from firefly.api import FireflyAPIError, FireflyUnavailable
from firefly.metadata import Metadata

CARD_HEADER = ["Posted Date", "Transaction Date", "Transaction Type", "Check/Serial #", "Description", "Amount"]
BANK_HEADER = ["Posted Date", "Transaction Date", "Transaction Type", "Check/Serial #", "Full description",
               "Merchant name", "Category name", "Sub-category name", "Amount", "Daily Posted Balance"]


def write_csv(rows: list[list], header: list[str], name: str = "f.csv", preamble=()) -> Path:
    d = Path(tempfile.mkdtemp())
    p = d / name
    buf = io.StringIO()
    w = csv.writer(buf)
    for line in preamble:
        w.writerow(line)
    w.writerow(header)
    w.writerows(rows)
    p.write_text(buf.getvalue(), encoding="utf-8")
    return p


def card_file(debits=133, credits=3) -> Path:
    rows = [["2026-08-12", "2026-08-11", "Debit", "", f"MERCHANT {i}", f"{10 + i}.25"] for i in range(debits)]
    rows += [["2026-08-20", "2026-08-19", "Credit", "", f"REFUND {i}", "5.00"] for i in range(credits)]
    return write_csv(rows, CARD_HEADER, "card.csv")


def checking_file() -> Path:
    rows = [["08/12/2026", "08/11/2026", "Debit", "1001", "RENT PAYMENT", "Landlord", "Housing", "Rent",
             "($1465.00)", "$500.00"]]
    rows += [["08/13/2026", "08/13/2026", "Debit", "", f"STORE {i}", "Store", "Shopping", "General",
              f"-$ {i + 1}.50".replace("$ ", "$"), "$400.00"] for i in range(15)]
    rows += [["08/14/2026", "08/14/2026", "Credit", "", f"PAYROLL {i}", "Employer", "Income", "Paycheck",
              "$2,000.00", "$2,400.00"] for i in range(4)]
    return write_csv(rows, BANK_HEADER, "checking.csv")


def mma_file() -> Path:
    rows = [["2026-08-15", "2026-08-15", "Credit", "", f"DEPOSIT {i}", "", "", "", "100.00", "1000.00"] for i in range(7)]
    rows += [["2026-08-16", "2026-08-16", "Debit", "", f"ONLINE TRANSFER {i}", "", "", "", "-50.00", "950.00"] for i in range(7)]
    rows += [["2026-08-31", "2026-08-31", "Interest", "", "INTEREST PAID", "", "", "", "0.42", "950.42"]]
    return write_csv(rows, BANK_HEADER, "mma.csv")


VENMO_HEADER = ["ID", "Datetime", "Note", "From", "To", "Amount (total)", "Funding Source"]


def venmo_file() -> Path:
    pre = [["Account Statement - (@me)"], ["Account Activity"]]
    rows = [["", "", "Beginning Balance", "", "", "", ""],                       # summary row, no ID
            ["111", "2026-08-12T14:30:05", "Pizza 🍕", "Me", "Pal", "- $25.00", "Truist Checking"],
            ["222", "2026-08-13T09:00:00", "Rent share", "Pal", "Me", "+ $50.00", "Venmo balance"],
            ["", "", "Ending Balance", "", "", "", ""]]
    return write_csv(rows, VENMO_HEADER, "venmo.csv", preamble=pre)


def make_metadata() -> Metadata:
    md = Metadata(version="test")
    md.accounts = [
        {"id": "1", "name": "Truist Checking", "type": "asset", "number": "6814", "currency": "USD"},
        {"id": "2", "name": "Truist Money Market", "type": "asset", "number": "6946", "currency": "USD"},
        {"id": "3", "name": "Truist Credit Card", "type": "asset", "number": "9551", "currency": "USD"},
        {"id": "4", "name": "Venmo", "type": "asset", "number": "", "currency": "USD"},
    ]
    md.categories = [{"id": "10", "name": "Groceries"}, {"id": "11", "name": "Housing"}, {"id": "12", "name": "Salary"}]
    md.budgets = [{"id": "20", "name": "Monthly"}]
    md.tags = [{"id": "30", "name": "Trip"}]
    md.bills = [{"id": "40", "name": "Rent"}]
    md.fetched_at = 9e12
    return md


class FakeFirefly:
    """Stands in for FireflyClient. Records writes; can be told to fail."""
    def __init__(self, meta: Metadata | None = None):
        self.meta = meta or make_metadata()
        self.posts: list[dict] = []
        self.groups: dict[str, dict] = {}
        self._ids = itertools.count(100)
        self.fail_after: int | None = None       # raise Unavailable(maybe_sent) after N successes
        self.reject_descriptions: set[str] = set()
        self.available = True
        self.lost_response_for: set[str] = set()  # created in Firefly but response "lost"

    def about(self):
        if not self.available:
            raise FireflyUnavailable("down")
        return {"version": "test"}

    def paginate(self, path, params=None):
        m = self.meta
        src = {"accounts": [{"id": a["id"], "attributes": {"name": a["name"], "type": "asset", "active": True,
                                                            "account_number": a["number"], "currency_code": "USD"}}
                            for a in m.accounts],
               "categories": [{"id": c["id"], "attributes": {"name": c["name"]}} for c in m.categories],
               "budgets": [{"id": c["id"], "attributes": {"name": c["name"], "active": True}} for c in m.budgets],
               "tags": [{"id": c["id"], "attributes": {"tag": c["name"]}} for c in m.tags],
               "bills": [{"id": c["id"], "attributes": {"name": c["name"], "active": True}} for c in m.bills]}
        return src[path]

    def get(self, path, params=None):
        if path == "about":
            return {"data": self.about()}
        gid = path.split("/")[-1]
        g = self.groups.get(gid)
        if not g:
            raise FireflyAPIError(404, "not found")
        return {"data": {"id": gid, "attributes": {"transactions": g["transactions"]}}}

    def post(self, path, json):
        if self.fail_after is not None and len(self.posts) >= self.fail_after:
            raise FireflyUnavailable("connection dropped", maybe_sent=True)
        if path == "categories":
            item = {"id": str(next(self._ids)), "name": json["name"]}
            self.meta.categories.append(item)
            return {"data": {"id": item["id"], "attributes": {"name": item["name"]}}}
        if path == "tags":
            item = {"id": str(next(self._ids)), "name": json["tag"]}
            self.meta.tags.append(item)
            return {"data": {"id": item["id"], "attributes": {"tag": item["name"]}}}
        desc = json["transactions"][0]["description"]
        if desc in self.reject_descriptions:
            raise FireflyAPIError(422, "The given data was invalid.", {"transactions.0.amount": ["bad"]})
        gid = str(next(self._ids))
        self.posts.append(json)
        self.groups[gid] = json
        if desc in self.lost_response_for:
            raise FireflyUnavailable("response lost", maybe_sent=True)
        return {"data": {"id": gid}}
