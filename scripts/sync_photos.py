"""Fetch organiser photos from the shared Google Drive folder into images/.

Each photo is cropped to a square, resized to 400 px and saved as
images/<surname>.jpg, using the file name from Drive (e.g. "Bergström.png"
becomes images/bergstrom.jpg). Files are only rewritten when they change.
"""
import io, os, sys, tempfile, unicodedata
from pathlib import Path

import gdown
from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

FOLDER_URL = os.environ.get("DRIVE_FOLDER_URL", "")  # set as repository secret
OUT = Path(__file__).resolve().parent.parent / "images"
SIZE = 400
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}


def slug(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "-".join(s.lower().replace("_", " ").split())


def square(img: Image.Image) -> Image.Image:
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = int((h - side) * 0.3)  # portrait photos: keep the face, crop more from the bottom
    return img.crop((left, top, left + side, top + side)).resize((SIZE, SIZE), Image.LANCZOS)


def main() -> int:
    if not FOLDER_URL:
        print("DRIVE_FOLDER_URL secret is not set")
        return 1
    OUT.mkdir(exist_ok=True)
    changed = 0
    with tempfile.TemporaryDirectory() as tmp:
        # List the folder first and download only image files, so other files
        # in the folder (such as the organiser sheet) are ignored.
        listing = gdown.download_folder(url=FOLDER_URL, output=tmp, skip_download=True,
                                        quiet=True, use_cookies=False) or []
        for item in listing:
            if Path(item.path).suffix.lower() not in EXTS:
                continue
            f = Path(tmp) / Path(item.path).name
            try:
                gdown.download(id=item.id, output=str(f), quiet=True, use_cookies=False)
                img = square(Image.open(f))
            except Exception as e:  # unreadable file: skip, keep the rest
                print(f"skip {f.name}: {e}")
                continue
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=85, optimize=True, progressive=True)
            target = OUT / f"{slug(f.stem)}.jpg"
            if target.exists() and target.read_bytes() == buf.getvalue():
                continue
            target.write_bytes(buf.getvalue())
            changed += 1
            print(f"updated {target.name}")
    print(f"{changed} photo(s) updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
