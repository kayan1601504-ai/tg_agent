"""بحث على الإنترنت + قراءة صفحات. كل المحتوى اللي بييجي من هنا بيتعامل كبيانات مش أوامر."""
import io
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

UA = "Mozilla/5.0 (compatible; TGAgent/1.0)"
MAX_BYTES = 2_000_000
_SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "form", "iframe", "template"}
_BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table"}


class UnsafeURL(ValueError):
    pass


def check_url(url: str) -> str:
    """بيمنع الوصول لعناوين داخلية (localhost / شبكة خاصة / metadata) عشان محدش يستغل الـ Agent."""
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise UnsafeURL("الرابط لازم يبدأ بـ http أو https")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))
    except socket.gaierror as e:
        raise UnsafeURL(f"مش قادر أحل الدومين: {e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise UnsafeURL("الرابط ده بيشاور على عنوان داخلي ومش مسموح")
    return u.geturl()


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.title, self._skip, self._in_title = [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip and data.strip():
            self.parts.append(data)


def html_to_text(html: str):
    p = _Text()
    p.feed(html)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.parts))
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return p.title.strip(), text


def _pdf_text(data: bytes, pages: int = 15) -> str:
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(data))
    return "\n".join((pg.extract_text() or "") for pg in r.pages[:pages])


def fetch(url: str, max_chars: int = 8000) -> dict:
    """بيجيب صفحة ويب أو PDF ويرجع نصها. بيتبع التحويلات (حد أقصى 4) وبيفحص كل واحدة."""
    cur = check_url(url)
    for _ in range(5):
        r = requests.get(cur, headers={"User-Agent": UA, "Accept-Language": "ar,en;q=0.8"},
                         timeout=20, stream=True, allow_redirects=False)
        if r.is_redirect or r.status_code in (301, 302, 303, 307, 308):
            cur = check_url(urljoin(cur, r.headers.get("Location", "")))
            continue
        break
    else:
        return {"ok": False, "error": "تحويلات كتير"}
    if r.status_code >= 400:
        return {"ok": False, "error": f"الموقع رجّع {r.status_code}"}
    data = b""
    for chunk in r.iter_content(65536):
        data += chunk
        if len(data) > MAX_BYTES:
            break
    ctype = (r.headers.get("Content-Type") or "").lower()
    title = ""
    if "pdf" in ctype or cur.lower().endswith(".pdf"):
        text = _pdf_text(data)
    elif "html" in ctype or "text" in ctype or not ctype:
        enc = r.encoding or "utf-8"
        title, text = html_to_text(data.decode(enc, errors="replace"))
    else:
        return {"ok": False, "error": f"نوع المحتوى مش مدعوم: {ctype}"}
    max_chars = max(500, min(int(max_chars), 20000))
    return {"ok": True, "url": cur, "title": title, "text": text[:max_chars],
            "truncated": len(text) > max_chars}


def search(llm, query: str) -> dict:
    """بحث جوجل عن طريق Gemini، بيرجع إجابة مختصرة + المصادر."""
    prompt = (f"ابحث على الإنترنت عن: {query}\n"
              "لخّص أهم النتائج الحديثة والموثوقة في نقاط قصيرة بالعربية، مع ذكر التواريخ والأرقام لو موجودة. "
              "لو المصادر مختلفة اذكر الاختلاف.")
    text, sources = llm.grounded(prompt)
    return {"answer": text, "sources": sources[:8]}
