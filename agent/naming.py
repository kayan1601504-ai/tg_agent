import re
from pathlib import Path

_URL = re.compile(r"https?://\S+|t\.me/\S+", re.I)
_HANDLE = re.compile(r"@\w+")
_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]')
_MULTI = re.compile(r"\s+")


class SafeDict(dict):
    def __missing__(self, key):
        return ""


def clean_text(s) -> str:
    s = s or ""
    s = _URL.sub(" ", s)
    s = _HANDLE.sub(" ", s)
    s = _BAD.sub(" ", s)
    s = s.replace("_", " ")
    s = _MULTI.sub(" ", s)
    return s.strip(" .-–—")


def safe_filename(name: str, max_len: int = 150) -> str:
    return _BAD.sub("_", name or "file")[:max_len]


def make_name(template: str, ext: str, max_len: int = 120, **parts) -> str:
    vals = SafeDict({k: clean_text(v) for k, v in parts.items()})
    try:
        name = template.format_map(vals)
    except (KeyError, IndexError, ValueError):
        name = vals.get("title", "")
    name = re.sub(r"(\s*[-–]\s*){2,}", " - ", name)
    name = _MULTI.sub(" ", name).strip(" -–")
    if not name:
        name = "ملف"
    name = name[:max_len].rstrip(" .-")
    if ext and not ext.startswith("."):
        ext = "." + ext
    return name + (ext or "").lower()


def ext_of(name: str) -> str:
    return Path(name or "").suffix.lower()
