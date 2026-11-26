"""
Config-driven base reader.

A subclass only overrides the hooks that differ for its bank. Everything that
can be expressed as configuration (column names, date formats, sign rules)
comes from settings.SOURCES so adding a similar bank needs little or no code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import settings
from processing.csv_readers import read_table
from processing.models import Transaction
from processing.normalization import (NormalizationError, clean_text, money_str,
                                      parse_date, parse_money)


@dataclass
class ReadResult:
    source_key: str
    filename: str
    transactions: list[Transaction] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)       # {row_number, reason, row}
    notes: list[str] = field(default_factory=list)
    unmapped_columns: list[str] = field(default_factory=list)
    row_count: int = 0                                       # data rows in the file


class BaseSourceReader:
    def __init__(self, source_key: str, cfg: dict):
        self.source_key = source_key
        self.cfg = cfg

    # ── public API ─────────────────────────────────────────────────────────
    def read(self, path: Path, filename: str) -> ReadResult:
        table = read_table(Path(path), self.cfg["required_columns"], self.cfg.get("delimiter", ","))
        self._lookup = {h.casefold(): h for h in table.headers}
        res = ReadResult(self.source_key, filename, row_count=len(table.rows))
        mapped = {c.casefold() for c in self.cfg["columns"].values()}
        res.unmapped_columns = [h for h in table.headers if h.casefold() not in mapped]
        if res.unmapped_columns:
            res.notes.append("Columns kept as source data only: " + ", ".join(res.unmapped_columns))
        if table.preamble:
            res.notes.append(f"{len(table.preamble)} line(s) before the header row were ignored.")
        if table.blank_rows:
            res.notes.append(f"{len(table.blank_rows)} blank row(s) ignored.")
        if table.ragged_rows:
            res.notes.append(f"{len(table.ragged_rows)} row(s) had a different number of cells than the header.")
        for n, row in table.rows:
            skip = self.skip_reason(row)
            if skip:
                res.skipped.append({"row_number": n, "reason": skip, "row": row})
                continue
            res.transactions.append(self.row_to_transaction(n, row, filename))
        self.post_process(res)
        return res

    # ── hooks ──────────────────────────────────────────────────────────────
    def skip_reason(self, row: dict) -> str | None:
        return None

    def post_process(self, res: ReadResult) -> None:
        pass

    def apply_sign(self, amount: Decimal, type_hint: str, txn: Transaction) -> Decimal:
        """Default: the file's sign is already correct."""
        return amount

    def build_description(self, row: dict) -> str:
        return clean_text(self.get(row, "description"))

    # ── shared machinery ───────────────────────────────────────────────────
    def get(self, row: dict, key: str) -> str:
        header = self.cfg["columns"].get(key)
        if not header:
            return ""
        actual = self._lookup.get(header.casefold())
        return row.get(actual, "") if actual else ""

    def row_to_transaction(self, n: int, row: dict, filename: str) -> Transaction:
        t = Transaction(source_key=self.source_key, filename=filename, row_number=n,
                        source_row=dict(row), currency=settings.PRIMARY_CURRENCY)
        t.external_id = clean_text(self.get(row, "external_id"))
        t.source_type = clean_text(self.get(row, "type_hint"))
        t.description = self.build_description(row)
        t.merchant = clean_text(self.get(row, "merchant"))
        t.source_category = clean_text(self.get(row, "source_category"))
        t.source_subcategory = clean_text(self.get(row, "source_subcategory"))
        if self.get(row, "balance"):
            t.source_extra["daily_posted_balance"] = self.get(row, "balance")
        self.fill_dates(t, row)
        self.fill_amount(t, row)
        t.normalized = {
            "date": t.date, "posted_date": t.posted_date, "amount": money_str(t.amount),
            "description": t.description, "merchant": t.merchant,
            "external_id": t.external_id,
        }
        return t

    def fill_dates(self, t: Transaction, row: dict) -> None:
        fmts = self.cfg["date_formats"]
        for key, attr in (("date", "date"), ("posted_date", "posted_date")):
            raw = self.get(row, key)
            if not raw and key == "posted_date":
                continue
            try:
                setattr(t, attr, parse_date(raw, fmts).strftime(settings.DATE_DISPLAY_FORMAT))
            except NormalizationError as e:
                t.add_flag("info", f"{key}_parse", f"{e}", field=attr, clears_on=attr)

    def fill_amount(self, t: Transaction, row: dict) -> None:
        raw = self.get(row, "amount")
        try:
            value = parse_money(raw)
        except NormalizationError as e:
            t.add_flag("info", "amount_parse", f"{e}", field="amount", clears_on="amount")
            return
        t.amount = self.apply_sign(value, t.source_type, t)
