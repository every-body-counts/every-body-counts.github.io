"""Update the organiser list on the website from the shared Google Sheet.

Reads the sheet "Organiser details" (in the shared Drive folder) and rewrites
the block between <!-- organisers:start --> and <!-- organisers:end --> in
index.html: name (linked to the website given in the sheet), affiliation and
photo. The order on the website follows the order of rows in the sheet.
"""
import csv, html, io, os, re, sys, unicodedata
from pathlib import Path

import gdown
import requests

FOLDER_URL = os.environ.get("DRIVE_FOLDER_URL", "")
SHEET_ID = os.environ.get("ORGANISER_SHEET_ID", "")  # optional; found in the folder otherwise
INDEX = Path(__file__).resolve().parent.parent / "index.html"
START, END = "<!-- organisers:start -->", "<!-- organisers:end -->"


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "-".join(s.lower().replace("_", " ").split())


def find_sheet_id(listing=None) -> str:
    if SHEET_ID:
        return SHEET_ID
    if listing is None:
        listing = gdown.download_folder(url=FOLDER_URL, skip_download=True, quiet=True, use_cookies=False) or []
    for item in listing:
        if "organiser details" in Path(item.path).name.lower():
            return item.id
    return ""


def _cells_xlsx(sheet_id: str) -> list[list[str]]:
    """Read the first tab via the XLSX export, which keeps the targets of linked
    text (e.g. a cell showing a video title that links to YouTube)."""
    from openpyxl import load_workbook
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
    rows = []
    for row in ws.iter_rows():
        cells = []
        for c in row:
            text = "" if c.value is None else str(c.value)
            target = c.hyperlink.target if c.hyperlink is not None and c.hyperlink.target else ""
            # Linked text without a visible URL: use the link itself.
            if target and not re.search(r"https?://", text):
                text = target
            cells.append(text)
        rows.append(cells)
    return rows


def _cells_csv(sheet_id: str) -> list[list[str]]:
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    return list(csv.reader(io.StringIO(r.content.decode("utf-8"))))


def read_rows(sheet_id: str) -> list[dict]:
    try:
        rows = _cells_xlsx(sheet_id)
    except Exception as e:  # fall back to the plain-text export
        print(f"XLSX export failed ({e}); using CSV")
        rows = _cells_csv(sheet_id)
    # The header row is the one starting with "Name" (instructions sit above it).
    for i, row in enumerate(rows):
        if row and row[0].strip().lower() == "name":
            header = [h.strip().lower() for h in row]
            return [dict(zip(header, r)) for r in rows[i + 1:] if r and r[0].strip()]
    return []


def col(row: dict, prefix: str) -> str:
    for k, v in row.items():
        if k.startswith(prefix):
            return v.strip()
    return ""


def person_html(row: dict) -> str:
    name = col(row, "name")
    words = [w for w in re.split(r"\s+", name) if w]
    initials = (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()
    photo = col(row, "photo file name")
    stem = slug(Path(photo).stem) if photo else slug(words[-1])
    link = col(row, "website")
    n = html.escape(name)
    if re.match(r"^https?://\S+$", link):
        n = f'<a href="{html.escape(link, quote=True)}">{n}</a>'
    return (f'      <div class="person"><div class="avatar">{html.escape(initials)}'
            f'<img src="images/{stem}.jpg" alt="" loading="lazy" onerror="this.remove()"></div>'
            f'<b>{n}</b><span>{html.escape(col(row, "affiliation"))}</span></div>')


def main() -> int:
    if not FOLDER_URL and not SHEET_ID:
        print("DRIVE_FOLDER_URL secret is not set")
        return 1
    sheet_id = find_sheet_id()
    if not sheet_id:
        print("Organiser sheet not found in the Drive folder; website unchanged")
        return 0
    rows = read_rows(sheet_id)
    if not rows:
        print("No organiser rows found; website unchanged")
        return 0
    page = INDEX.read_text(encoding="utf-8")
    a, b = page.index(START) + len(START), page.index(END)
    block = "\n" + "\n".join(person_html(r) for r in rows) + "\n      "
    if page[a:b] == block:
        print("Organisers unchanged")
        return 0
    INDEX.write_text(page[:a] + block + page[b:], encoding="utf-8")
    print(f"Organisers updated ({len(rows)} people)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
