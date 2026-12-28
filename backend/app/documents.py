"""Turn broker files into text that can be cited.

Each document becomes a list of segments. A segment has a location the agent must quote
('p2' for a PDF page, 'Schedule!R7' for a spreadsheet row, 'L4' for a text line).
"""
import csv
import hashlib
import io
import re

import openpyxl
import pdfplumber
import pypdfium2

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES, MAX_ROWS = 60, 1500
KINDS = {"pdf": "pdf", "xlsx": "xlsx", "csv": "csv", "txt": "txt"}


class UnsupportedFile(ValueError):
    pass


def check(filename: str, content: bytes) -> str:
    """The file kind, or an UnsupportedFile error worded for the person uploading."""
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in KINDS:
        raise UnsupportedFile(f"{filename}: only PDF, XLSX, CSV and TXT files can be read")
    if len(content) > MAX_BYTES:
        raise UnsupportedFile(f"{filename}: larger than 10 MB")
    return ext


def parse(filename: str, content: bytes) -> dict:
    ext = check(filename, content)
    out = {"kind": KINDS[ext], "sha256": hashlib.sha256(content).hexdigest(), "segments": [], "problem": None}
    try:
        out["segments"] = {"pdf": _pdf, "xlsx": _xlsx, "csv": _csv, "txt": _txt}[ext](content)
    except Exception as e:
        out["problem"] = f"This file could not be opened ({type(e).__name__}). It may be damaged or password protected."
        return out
    if sum(len(s["text"].strip()) for s in out["segments"]) < 20:
        out["problem"] = "No readable text. This looks like a scan or photo, so a person needs to read it."
    elif ext == "pdf":
        blank = [s["loc"] for s in out["segments"] if len(s["text"].strip()) < 20]
        if blank:
            out["problem"] = f"Some pages have no readable text ({', '.join(blank)}) and were not read by the agents."
    return out


def _pdf(content: bytes) -> list[dict]:
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            raise ValueError("too many pages")
        return [{"loc": f"p{i}", "text": page.extract_text(layout=False) or ""}
                for i, page in enumerate(pdf.pages, 1)]


def _cell(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _rows(sheet: str, rows) -> list[dict]:
    segments = []
    for number, row in enumerate(rows, 1):
        if number > MAX_ROWS:
            raise ValueError("too many rows")
        cells = [_cell(v) for v in row]
        while cells and not cells[-1]:
            cells.pop()
        if cells:
            segments.append({"loc": f"{sheet}!R{number}", "text": " | ".join(cells), "cells": cells})
    return segments


def _xlsx(content: bytes) -> list[dict]:
    book = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    return [s for ws in book.worksheets for s in _rows(ws.title, ws.iter_rows(values_only=True))]


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def _csv(content: bytes) -> list[dict]:
    return _rows("CSV", csv.reader(io.StringIO(_decode(content))))


def _txt(content: bytes) -> list[dict]:
    return [{"loc": f"L{i}", "text": line.strip()}
            for i, line in enumerate(_decode(content).splitlines(), 1) if line.strip()]


def render_page(content: bytes, page: int) -> bytes:
    """PNG of one PDF page, for the evidence viewer."""
    pdf = pypdfium2.PdfDocument(content)
    try:
        image = pdf[page - 1].render(scale=1.6).to_pil()
    finally:
        pdf.close()
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def highlight(content: bytes, page: int, quote: str) -> list[dict]:
    """Where a quote sits on a page, as percentages of the page size, one box per line."""
    tokens = [t for t in (re.sub(r"\W", "", w).lower() for w in quote.split()) if t]
    if not tokens:
        return []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        p = pdf.pages[page - 1]
        words = [(re.sub(r"\W", "", w["text"]).lower(), w) for w in p.extract_words()]
        words = [(t, w) for t, w in words if t]
        for start in range(len(words) - len(tokens) + 1):
            if [t for t, _ in words[start:start + len(tokens)]] == tokens:
                lines: dict[int, list] = {}
                for _, w in words[start:start + len(tokens)]:
                    lines.setdefault(round(w["top"] / 4), []).append(w)
                return [{"left": 100 * min(w["x0"] for w in ws) / p.width,
                         "top": 100 * min(w["top"] for w in ws) / p.height,
                         "width": 100 * (max(w["x1"] for w in ws) - min(w["x0"] for w in ws)) / p.width,
                         "height": 100 * (max(w["bottom"] for w in ws) - min(w["top"] for w in ws)) / p.height}
                        for ws in lines.values()]
    return []
