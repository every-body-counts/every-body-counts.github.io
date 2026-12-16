"""Update the showcase carousel on the website from the shared Google Drive folder.

Organisers enter the file name of a video in the column "Showcase-Video" of the
sheet "Organiser details" and upload the video to the shared Drive folder (any
subfolder works; a link to a Drive file shared with "anyone with the link" also
works, and so does a direct public link to a video or GIF file, e.g. a GIF in a
project's GitHub repository). Optional columns: "Showcase caption" (what the clip shows) and
"Showcase link" (paper, code or project page).

Several videos per person: put one entry per line in the cell (Ctrl+Enter or
Alt+Enter in Google Sheets). The n-th line of "Showcase caption" and
"Showcase link" belongs to the n-th video. The first video is saved as
videos/<organiser-name>.mp4, further ones as videos/<organiser-name>-2.mp4 etc.

Order: an optional column "Showcase order" takes a number per video (again one
per line). Videos are sorted by that number; videos without a number follow in
the order of the sheet. The showcase box only appears once there are at least
MIN_SLIDES videos.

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
MIN_SLIDES = 2
SCALE = "scale='min(1280,iw)':'min(720,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
DRIVE_ID = re.compile(r"(?:/d/|[?&]id=)([\w-]{20,})")
MAX_BYTES = 200 * 1024 * 1024
YOUTUBE = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/|v/)|youtu\.be/)([\w-]{11})")


def youtube(ref: str) -> tuple[str, int]:
    """YouTube video ID and start time in seconds, or ("", 0) for other references."""
    m = YOUTUBE.search(ref)
    if not m:
        return "", 0
    t = re.search(r"[?&#](?:t|start)=(?:(\d+)h)?(?:(\d+)m)?(\d+)s?", ref)
    start = sum(int(x or 0) * f for x, f in zip(t.groups(), (3600, 60, 1))) if t else 0
    return m.group(1), start


LINKEDIN = re.compile(r"linkedin\.com/(?:feed/update/|embed/feed/update/)?(urn:li:(?:activity|share|ugcPost):\d+)|linkedin\.com/posts/\S*?-activity-(\d+)")


def linkedin(ref: str) -> str:
    """URN of a public LinkedIn post (e.g. urn:li:activity:123), or "" for other references."""
    m = LINKEDIN.search(ref)
    if not m:
        return ""
    return m.group(1) or f"urn:li:activity:{m.group(2)}"


def linkedin_poster(urn: str, dst: Path) -> None:
    """Save the post's preview image (og:image) locally, if LinkedIn provides one."""
    r = requests.get(f"https://www.linkedin.com/feed/update/{urn}/", timeout=30,
                     headers={"User-Agent": "Mozilla/5.0 (compatible; every-body-counts-sync)"})
    m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', r.text) if r.ok else None
    if m:
        img = requests.get(html.unescape(m.group(1)), timeout=30)
        if img.ok and len(img.content) > 2000:
            dst.with_suffix(".jpg").write_bytes(img.content)


def youtube_poster(video_id: str, dst: Path) -> None:
    """Save YouTube's thumbnail locally, so visitors only contact YouTube when they press play."""
    for size in ("maxresdefault", "hqdefault"):
        r = requests.get(f"https://i.ytimg.com/vi/{video_id}/{size}.jpg", timeout=30)
        if r.ok and len(r.content) > 2000:
            dst.with_suffix(".jpg").write_bytes(r.content)
            return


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


def lines(value: str) -> list[str]:
    return [l.strip() for l in value.splitlines()]


def slide(row: dict, name: str, caption: str, link: str, yt: tuple[str, int] = ("", 0), li: str = "") -> str:
    person = col(row, "name")
    who = [html.escape(person), html.escape(col(row, "affiliation"))]
    if re.match(r"^https?://\S+$", link):
        host = urlparse(link).netloc.removeprefix("www.")
        who.append(f'<a href="{html.escape(link, quote=True)}">{html.escape(host)}</a>')
    if li:  # LinkedIn: preview with a play button; the whole post only loads after a click
        poster = f' style="background-image:url(videos/{name}.jpg)"' if (OUT / f"{name}.jpg").exists() else ""
        media = (f'<button type="button" class="yt li" data-li="{html.escape(li, quote=True)}"{poster} '
                 f'aria-label="Show LinkedIn post by {html.escape(person, quote=True)}">'
                 f'<span aria-hidden="true">▶</span><em>LinkedIn post</em></button>')
    elif yt[0]:  # YouTube: thumbnail with a play button; the player only loads after a click
        poster = f' style="background-image:url(videos/{name}.jpg)"' if (OUT / f"{name}.jpg").exists() else ""
        media = (f'<button type="button" class="yt" data-yt="{yt[0]}" data-start="{yt[1]}"{poster} '
                 f'aria-label="Play video by {html.escape(person, quote=True)} (YouTube)"><span aria-hidden="true">▶</span></button>')
    else:
        media = (f'<video src="videos/{name}.mp4" poster="videos/{name}.jpg" '
                 f'aria-label="Showcase by {html.escape(person, quote=True)}" muted loop playsinline controls preload="none"></video>')
    return (f'        <figure class="slide">{media}'
            f'<figcaption>{html.escape(caption)}'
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
    entries = []  # (row, file name, video reference, caption, link)
    order = []    # sort key per entry: (0, number) if a number is given, else (1, position in sheet)
    for row in read_rows(sheet_id):
        refs = [r for r in lines(field(row, "showcase video"))]
        captions, links = lines(field(row, "showcase caption")), lines(field(row, "showcase link"))
        numbers = lines(field(row, "showcase order"))
        n = 0
        for i, ref in enumerate(refs):
            if not ref:
                continue
            n += 1
            name = slug(col(row, "name")) + ("" if n == 1 else f"-{n}")
            entries.append((row, name, ref,
                            captions[i] if i < len(captions) else "",
                            links[i] if i < len(links) else ""))
            num = numbers[i].replace(",", ".") if i < len(numbers) else ""
            try:
                order.append((0, float(num), len(order)))
            except ValueError:
                order.append((1, 0.0, len(order)))
    entries = [e for _, e in sorted(zip(order, entries), key=lambda x: x[0])]

    for row, name, ref, caption, link in entries:
        dst = OUT / name
        li = linkedin(ref)
        if li:  # embedded, not downloaded; only a preview image is stored, if available
            if known.get(name) != "linkedin:" + li:
                dst.with_suffix(".mp4").unlink(missing_ok=True)
                dst.with_suffix(".jpg").unlink(missing_ok=True)
                try:
                    linkedin_poster(li, dst)
                except Exception as e:
                    print(f"no preview for {ref}: {e}")
                print(f"updated LinkedIn post {li} for {name}")
            keep[name] = known[name] = "linkedin:" + li
            slides.append(slide(row, name, caption, link, li=li))
            continue
        yt = youtube(ref)
        if yt[0]:  # embedded, not downloaded; only the thumbnail is stored
            if known.get(name) != "youtube:" + yt[0] or not dst.with_suffix(".jpg").exists():
                dst.with_suffix(".mp4").unlink(missing_ok=True)
                try:
                    youtube_poster(yt[0], dst)
                except Exception as e:
                    print(f"no thumbnail for {ref}: {e}")
                print(f"updated YouTube video {yt[0]} for {name}")
            keep[name] = known[name] = "youtube:" + yt[0]
            slides.append(slide(row, name, caption, link, yt))
            continue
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
            slides.append(slide(row, name, caption, link))

    for f in OUT.iterdir():  # videos whose entry was removed from the sheet
        if f.suffix in (".mp4", ".jpg") and f.stem not in keep:
            f.unlink()
            print(f"removed videos/{f.name}")
    MANIFEST.write_text(json.dumps(keep, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    page = INDEX.read_text(encoding="utf-8")
    a, b = page.index(START) + len(START), page.index(END)
    if len(slides) < MIN_SLIDES:  # videos stay downloaded, the box stays hidden
        slides = []
    block = "".join("\n" + s for s in slides) + "\n        "
    if page[a:b] != block:
        INDEX.write_text(page[:a] + block + page[b:], encoding="utf-8")
    print(f"{len(slides)} showcase video(s) on the website")
    return 0


if __name__ == "__main__":
    sys.exit(main())
