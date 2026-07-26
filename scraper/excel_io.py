"""
excel_io.py
Reads the input Excel file into a list of row-dicts and writes results back
out. Any of these columns missing from the input file are created
automatically and simply start blank.
"""

import os
import re
import uuid

from openpyxl import Workbook, load_workbook

COLUMNS = [
    "company_name",
    "website",
    "instagram_url",
    "followers_count",
    "following_count",
    "posts_count",
    "bio",
    "post_captions",
    "verified",
    "category",
    "contact_number",
    "mobile_number",
    "email",
    "whatsapp_number",
    "confidence",
    "needs_review",
    "match_reasons",
    "verification_method",
    "status",
    "last_updated",
]

# Characters that are illegal inside an .xlsx's underlying XML and will
# make openpyxl raise partway through writing if not stripped first -
# scraped bio text occasionally contains stray control characters that
# trigger this. A save that fails partway through is exactly how a
# corrupted/unreadable .xlsx file gets produced.
_ILLEGAL_XML_CHARS_RE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]"
)
_MAX_CELL_LENGTH = 32000  # Excel's real limit is 32767; leaving margin


def _sanitize_cell(value):
    if isinstance(value, str):
        # Strip characters invalid in Excel's underlying XML.
        value = _ILLEGAL_XML_CHARS_RE.sub("", value)
        # Belt-and-suspenders: force through valid UTF-8, dropping
        # anything (e.g. stray lone surrogates from a bad decode) that
        # isn't cleanly representable.
        value = value.encode("utf-8", errors="ignore").decode("utf-8")
        # A scraped bio/caption starting with =, +, -, or @ can make Excel
        # treat it as a formula, or throw a "we found a problem with some
        # content" warning on open. A leading space neutralizes this
        # (Excel only treats a cell as a formula if one of these
        # characters is the very first thing in it) without visibly
        # altering the text.
        if value[:1] in ("=", "+", "-", "@"):
            value = " " + value
        if len(value) > _MAX_CELL_LENGTH:
            value = value[:_MAX_CELL_LENGTH]
    return value


def load_excel(path: str):
    wb = load_workbook(path)
    ws = wb.active

    header = [str(c.value).strip().lower() if c.value else "" for c in ws[1]]
    col_index = {name: header.index(name) for name in header if name}

    rows = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        row = {}
        for col in COLUMNS:
            idx = col_index.get(col)
            row[col] = r[idx] if idx is not None and idx < len(r) else ""
        if row.get("company_name") or row.get("website"):
            rows.append(row)
    return rows


def save_excel(path: str, rows: list):
    """
    Writes to a temporary file first, then atomically swaps it into place
    with os.replace(). This matters for two reasons:
      1. If the process is interrupted (crash, force-quit, power loss)
         partway through writing, the ORIGINAL file is untouched - you
         never end up with a half-written, corrupted .xlsx.
      2. os.replace() is a single atomic filesystem operation, which
         also protects against two threads/processes racing to write the
         same path at the same moment (see main.py's save_lock for the
         other half of that protection - both are needed together).
    """
    wb = Workbook()
    ws = wb.active
    ws.append(COLUMNS)
    for row in rows:
        ws.append([_sanitize_cell(row.get(col, "")) for col in COLUMNS])

    tmp_path = f"{path}.{uuid.uuid4().hex}.tmp"
    wb.save(tmp_path)
    os.replace(tmp_path, path)
