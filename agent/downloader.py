import mimetypes
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests

from .naming import safe_filename

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}


class NotAFile(Exception):
    """الرابط مش بيودي لملف مباشر (صفحة ويب مثلا)."""


def normalize(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if "drive.google.com" in host:
        m = re.search(r"/file/d/([\w-]+)", url) or re.search(r"[?&]id=([\w-]+)", url)
        if m:
            return f"https://drive.usercontent.google.com/download?id={m.group(1)}&export=download&confirm=t"
    if "dropbox.com" in host:
        if "dl=1" in url:
            return url
        if "dl=0" in url:
            return url.replace("dl=0", "dl=1")
        return url + ("&" if "?" in url else "?") + "dl=1"
    return url


def _filename(resp, url) -> str:
    cd = resp.headers.get("content-disposition", "")
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I)
    if m:
        return unquote(m.group(1).strip().strip('"'))
    m = re.search(r'filename="?([^";]+)"?', cd, re.I)
    if m:
        n = m.group(1)
        try:
            n = n.encode("latin-1").decode("utf-8")
        except Exception:
            pass
        return unquote(n)
    n = unquote(Path(urlparse(resp.url).path).name)
    return n or "download"


def fetch_sync(url: str, dest_dir: Path, max_bytes: int):
    """بينزل الملف ويرجع (المسار، الاسم). بيرمي NotAFile لو الرابط مش ملف."""
    url = normalize(url)
    sess = requests.Session()
    sess.headers.update(UA)
    for _ in range(3):
        with sess.get(url, stream=True, timeout=(15, 60), allow_redirects=True) as r:
            r.raise_for_status()
            ctype = r.headers.get("content-type", "").lower()
            if "text/html" in ctype:
                chunk = next(r.iter_content(500_000), b"")
                html = chunk.decode("utf-8", "ignore")
                m = re.search(r'href="(https?://download\d*\.mediafire\.com/[^"]+)"', html)
                if m:
                    url = m.group(1)
                    continue
                raise NotAFile("الرابط صفحة ويب مش ملف مباشر")
            total = int(r.headers.get("content-length") or 0)
            if total > max_bytes:
                raise NotAFile("الملف أكبر من الحد المسموح")
            name = _filename(r, url)
            if not Path(name).suffix:
                ext = mimetypes.guess_extension(ctype.split(";")[0].strip()) or ""
                name += ext
            dest = Path(dest_dir) / f"dl_{os.urandom(4).hex()}_{safe_filename(name)}"
            size = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    size += len(chunk)
                    if size > max_bytes:
                        f.close()
                        dest.unlink(missing_ok=True)
                        raise NotAFile("الملف أكبر من الحد المسموح")
                    f.write(chunk)
            return dest, name
    raise NotAFile("معرفتش أوصل للملف من الرابط")
