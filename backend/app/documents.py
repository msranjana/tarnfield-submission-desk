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
        return [{"loc": f"p{i}", "text": _page_text(page)} for i, page in enumerate(pdf.pages, 1)]


def _page_text(page) -> str:
    """Page text in reading order, with each table row on one line. Plain extraction would split a row
    whose cell wraps, mixing one cell's second line into the next row."""
    tables = page.find_tables()
    inside = lambda o: any(t.bbox[0] <= (o["x0"] + o["x1"]) / 2 <= t.bbox[2] and t.bbox[1] <= (o["top"] + o["bottom"]) / 2 <= t.bbox[3]
                           for t in tables)
    outside = page.filter(lambda o: o["object_type"] != "char" or not inside(o))
    lines = [(line["top"], line["text"]) for line in outside.extract_text_lines()]
    for t in tables:
        for row, cells in zip(t.rows, t.extract()):
            text = " | ".join(" ".join((c or "").split()) for c in cells)
            if text.strip(" |"):
                lines.append((row.bbox[1], text))
    return "\n".join(text for _, text in sorted(lines, key=lambda x: x[0]))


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
    image.save(buffer, "PNG", compress_level=3)    # quick: the free host has little CPU
    return buffer.getvalue()


def _match(words: list, tokens: list[str]) -> list:
    """The words of a quote. If they are not in one run (a table row with a wrapped cell), take the
    words found close below the first few."""
    texts = [t for t, _ in words]
    for size in dict.fromkeys((len(tokens), min(3, len(tokens)), 1)):
        for start in range(len(texts) - size + 1):
            if texts[start:start + size] == tokens[:size]:
                if size == len(tokens):
                    return [w for _, w in words[start:start + size]]
                top, rest, found = words[start][1]["top"], list(tokens), []
                for t, w in words[start:]:
                    if t in rest and w["top"] - top < 40:
                        rest.remove(t)
                        found.append(w)
                if len(rest) <= len(tokens) // 4:
                    return found
    return []


def highlight(content: bytes, page: int, quote: str) -> list[dict]:
    """Where a quote sits on a page, as percentages of the page size, one box per line."""
    tokens = [t for t in (re.sub(r"\W", "", w).lower() for w in quote.split()) if t]
    if not tokens:
        return []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        p = pdf.pages[page - 1]
        words = [(re.sub(r"\W", "", w["text"]).lower(), w) for w in p.extract_words()]
        words = [(t, w) for t, w in words if t]
        if matched := _match(words, tokens):
            lines: dict[int, list] = {}
            for w in matched:
                lines.setdefault(round(w["top"] / 4), []).append(w)
            return [{"left": 100 * min(w["x0"] for w in ws) / p.width,
                     "top": 100 * min(w["top"] for w in ws) / p.height,
                     "width": 100 * (max(w["x1"] for w in ws) - min(w["x0"] for w in ws)) / p.width,
                     "height": 100 * (max(w["bottom"] for w in ws) - min(w["top"] for w in ws)) / p.height}
                    for ws in lines.values()]
    return []
