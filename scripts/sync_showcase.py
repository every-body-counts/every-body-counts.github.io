"""Update the showcase carousel on the website from the shared Google Drive folder.

Organisers enter the file name of a video in the column "Showcase-Video" of the
sheet "Organiser details" and upload the video to the shared Drive folder (any
subfolder works; a link to a Drive file shared with "anyone with the link" also
works, and so does a direct public link to a video or GIF file, e.g. a GIF in a
project's GitHub repository). Optional columns: "Showcase caption" (what the clip shows) and
"Showcase link" (paper, code or project page).

Each video is trimmed to 30 s, muted, scaled down to at most 1280x720 and saved
as videos/<organiser-name>.mp4 (H.264) with a poster frame
videos/<organiser-name>.jpg. videos/showcase.json records the Drive file behind
each video, so a video is only downloaded again when the entry in the sheet
points to another file. The slides between <!-- showcase:start --> and
<!-- showcase:end --> in index.html follow the order of rows in the sheet. The
showcase box stays hidden while it has no slides.
"""
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import gdown
import imageio_ffmpeg
import requests
from sync_organisers import FOLDER_URL, INDEX, col, find_sheet_id, read_rows, slug

OUT = INDEX.parent / "videos"
MANIFEST = OUT / "showcase.json"
START, END = "<!-- showcase:start -->", "<!-- showcase:end -->"
EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".gif"}
MAX_SECONDS = 30
SCALE = "scale='min(1280,iw)':'min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
DRIVE_ID = re.compile(r"(?:/d/|[?&]id=)([\w-]{20,})")
MAX_BYTES = 200 * 1024 * 1024


def fetch_url(url: str, dst: Path) -> None:
    """Download a public video or GIF file (e.g. from a GitHub repository)."""
    if re.match(r"^https://github\.com/[^/]+/[^/]+/blob/", url):  # page link -> raw file
        url = url.replace("/blob/", "/raw/", 1)
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        size = 0
        with open(dst, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("file larger than 200 MB")
                f.write(chunk)


def norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).strip().lower()


def field(row: dict, name: str) -> str:
    """Value of the first column whose header starts with `name` ("-" and "_" count as spaces)."""
    for k, v in row.items():
        if re.sub(r"[\s_-]+", " ", k).startswith(name):
            return v.strip()
    return ""


def ffmpeg(*args: str, check: bool = True) -> None:
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-y", *args], check=check)


def encode(src: Path, dst: Path) -> None:
    """Save dst.mp4 (muted H.264) and the poster frame dst.jpg."""
    mp4, jpg = src.with_name("out.mp4"), src.with_name("out.jpg")
    ffmpeg("-i", str(src), "-t", str(MAX_SECONDS), "-an", "-vf", SCALE, "-fpsmax", "30",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", str(mp4))
    for seek in ("1", "0"):  # frame at 1 s; the first frame for clips shorter than that
        ffmpeg("-ss", seek, "-i", str(mp4), "-frames:v", "1", "-q:v", "4", str(jpg), check=False)
        if jpg.exists():
            break
    shutil.move(mp4, dst.with_suffix(".mp4"))
    if jpg.exists():
        shutil.move(jpg, dst.with_suffix(".jpg"))


def slide(row: dict, name: str) -> str:
    person = col(row, "name")
    who = [html.escape(person), html.escape(col(row, "affiliation"))]
    link = field(row, "showcase link")
    if re.match(r"^https?://\S+$", link):
        host = urlparse(link).netloc.removeprefix("www.")
        who.append(f'<a href="{html.escape(link, quote=True)}">{html.escape(host)}</a>')
    return (f'        <figure class="slide"><video src="videos/{name}.mp4" poster="videos/{name}.jpg" '
            f'aria-label="Showcase by {html.escape(person, quote=True)}" muted loop playsinline controls preload="none"></video>'
            f'<figcaption>{html.escape(field(row, "showcase caption"))}'
            f'<span class="who">{" · ".join(w for w in who if w)}</span></figcaption></figure>')


def main() -> int:
    if not FOLDER_URL:
        print("DRIVE_FOLDER_URL secret is not set")
        return 1
    listing = gdown.download_folder(url=FOLDER_URL, skip_download=True, quiet=True, use_cookies=False) or []
    sheet_id = find_sheet_id(listing)
    if not sheet_id:
        print("Organiser sheet not found in the Drive folder; website unchanged")
        return 0
    files = {}
    for item in listing:
        p = Path(item.path)
        if p.suffix.lower() in EXTS:
            for k in (norm(p.name), norm(p.stem)):  # file name with or without extension
                files.setdefault(k, item)

    OUT.mkdir(exist_ok=True)
    known = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    keep, slides = {}, []
    for row in read_rows(sheet_id):
        ref = field(row, "showcase video")
        if not ref:
            continue
        name = slug(col(row, "name"))
        dst = OUT / name
        m = DRIVE_ID.search(ref) if "google.com" in ref else None
        url = ref if re.match(r"^https?://\S+$", ref) and not m else ""
        item = SimpleNamespace(id=m.group(1)) if m else SimpleNamespace(id=url) if url else files.get(norm(ref))
        if item is None:
            print(f"{ref}: not found in the Drive folder")
        elif item.id != known.get(name) or not dst.with_suffix(".mp4").exists():
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    src = Path(tmp) / "source"
                    if url:
                        fetch_url(url, src)
                    else:
                        gdown.download(id=item.id, output=str(src), quiet=True, use_cookies=False)
                    encode(src, dst)
                known[name] = item.id
                print(f"updated videos/{name}.mp4")
            except Exception as e:  # private, unreadable or broken file: skip it, keep the rest
                print(f"skip {ref}: {e}")
        if dst.with_suffix(".mp4").exists():
            keep[name] = known.get(name, "")
            slides.append(slide(row, name))

    for f in OUT.iterdir():  # videos whose entry was removed from the sheet
        if f.suffix in (".mp4", ".jpg") and f.stem not in keep:
            f.unlink()
            print(f"removed videos/{f.name}")
    MANIFEST.write_text(json.dumps(keep, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    page = INDEX.read_text(encoding="utf-8")
    a, b = page.index(START) + len(START), page.index(END)
    block = "".join("\n" + s for s in slides) + "\n        "
    if page[a:b] != block:
        INDEX.write_text(page[:a] + block + page[b:], encoding="utf-8")
    print(f"{len(slides)} showcase video(s) on the website")
    return 0


if __name__ == "__main__":
    sys.exit(main())
