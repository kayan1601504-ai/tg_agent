"""تدوير مفاتيح Gemini: توزيع الحمل، راحة للمفتاح اللي يوصل للحد، وإيقاف المفتاح الغلط."""
import threading
import time

BACKOFF = [60, 300, 1800, 3600]  # بالثواني: كل فشل ورا بعض بيزود الراحة


class AllKeysBusy(Exception):
    """كل المفاتيح وصلت للحد مؤقتا."""


class AllKeysDead(Exception):
    """كل المفاتيح مش صالحة."""


def classify_error(e: Exception) -> str:
    """quota | auth | transient | other"""
    code = getattr(e, "code", None)
    msg = str(e).lower()
    if code == 429 or "resource_exhausted" in msg or "quota" in msg or "rate limit" in msg:
        return "quota"
    if code in (401, 403) or "api key not valid" in msg or "api_key_invalid" in msg \
            or "permission_denied" in msg:
        return "auth"
    if code in (500, 502, 503, 504) or "unavailable" in msg or "overloaded" in msg \
            or "deadline" in msg or "timed out" in msg:
        return "transient"
    return "other"


class KeyPool:
    def __init__(self, keys):
        seen = []
        for k in keys:
            k = (k or "").strip()
            if k and k not in seen:
                seen.append(k)
        if not seen:
            raise ValueError("لازم مفتاح Gemini واحد على الأقل")
        self.keys = seen
        self._lock = threading.Lock()
        self._i = 0
        self._until = {}   # (key, model) -> وقت الاستعداد
        self._fails = {}   # (key, model) -> عدد الفشل المتتالي
        self._dead = set()

    @staticmethod
    def label(key: str) -> str:
        return "…" + key[-4:]

    def pick(self, model: str):
        """بيرجع مفتاح جاهز (بالتناوب) أو None لو كلهم في راحة."""
        now = time.time()
        with self._lock:
            n = len(self.keys)
            for step in range(n):
                k = self.keys[(self._i + step) % n]
                if k in self._dead:
                    continue
                if self._until.get((k, model), 0) <= now:
                    self._i = (self._i + step + 1) % n
                    return k
        return None

    def soonest(self, models):
        """أقل وقت انتظار لحد ما يتاح مفتاح. None لو كلهم مش صالحين."""
        now = time.time()
        with self._lock:
            live = [k for k in self.keys if k not in self._dead]
            if not live:
                return None
            return min(max(0.0, self._until.get((k, m), 0) - now) for k in live for m in models)

    def limited(self, key, model, seconds=None) -> int:
        with self._lock:
            f = self._fails.get((key, model), 0)
            secs = seconds if seconds is not None else BACKOFF[min(f, len(BACKOFF) - 1)]
            self._fails[(key, model)] = f + 1
            self._until[(key, model)] = time.time() + secs
            return int(secs)

    def ok(self, key, model):
        with self._lock:
            self._fails[(key, model)] = 0

    def bad(self, key):
        with self._lock:
            self._dead.add(key)

    def status(self, model=None) -> dict:
        now = time.time()
        with self._lock:
            live = [k for k in self.keys if k not in self._dead]
            ready = [k for k in live if model is None or self._until.get((k, model), 0) <= now]
            return {"total": len(self.keys), "dead": len(self._dead), "ready": len(ready)}
