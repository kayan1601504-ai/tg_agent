import asyncio
import inspect
import json
import time

from google import genai
from google.genai import types

from .keypool import AllKeysBusy, AllKeysDead, KeyPool, classify_error


def _coerce(fn, args: dict) -> dict:
    """Gemini أحيانا بيبعت الأرقام كـ float؛ نرجعها int لو الدالة عايزاها int."""
    sig = inspect.signature(fn)
    out = {}
    for k, v in args.items():
        ann = sig.parameters[k].annotation if k in sig.parameters else None
        if ann is int and isinstance(v, float):
            v = int(v)
        out[k] = v
    return out


class LLM:
    """غلاف على Gemini بيدوّر على عدة مفاتيح، وبيجرب موديل بديل لو المفاتيح اتشبعت."""

    def __init__(self, keys, model: str, fallback_model: str | None = None, on_event=None):
        self.pool = KeyPool(keys)
        self.model = model
        self.fallback = fallback_model if fallback_model and fallback_model != model else None
        self.on_event = on_event or (lambda kind, text: None)
        self._clients = {}

    def _client(self, key):
        if key not in self._clients:
            self._clients[key] = genai.Client(api_key=key)
        return self._clients[key]

    def _generate(self, contents, config, max_wait: float = 60):
        models = [self.model] + ([self.fallback] if self.fallback else [])
        deadline = time.time() + max_wait
        last = None
        while True:
            for m in models:
                for _ in range(len(self.pool.keys)):
                    k = self.pool.pick(m)
                    if k is None:
                        break
                    try:
                        resp = self._client(k).models.generate_content(
                            model=m, contents=contents, config=config)
                        self.pool.ok(k, m)
                        return resp
                    except Exception as e:  # noqa: BLE001
                        kind = classify_error(e)
                        if kind == "other":
                            raise
                        last = e
                        lab = self.pool.label(k)
                        if kind == "auth":
                            self.pool.bad(k)
                            self.on_event("key", f"مفتاح {lab} مش صالح واتقفل")
                        elif kind == "quota":
                            secs = self.pool.limited(k, m)
                            self.on_event("key", f"مفتاح {lab} وصل للحد ({m}) وراحة {secs} ثانية")
                        else:
                            self.pool.limited(k, m, seconds=15)
            wait = self.pool.soonest(models)
            if wait is None:
                raise AllKeysDead("كل مفاتيح Gemini مش صالحة")
            if time.time() + wait > deadline:
                raise AllKeysBusy(str(last) if last else "كل المفاتيح مشغولة")
            time.sleep(wait + 0.5)

    # ---------- رد منظم (تصنيف) ----------
    def _structured_sync(self, prompt: str, schema, pdf_bytes=None, max_wait: float = 120) -> dict:
        parts = []
        if pdf_bytes:
            parts.append(types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"))
        parts.append(types.Part.from_text(text=prompt))
        resp = self._generate(
            [types.Content(role="user", parts=parts)],
            types.GenerateContentConfig(
                response_mime_type="application/json", response_schema=schema, temperature=0.1),
            max_wait,
        )
        parsed = getattr(resp, "parsed", None)
        if parsed is not None:
            return parsed.model_dump() if hasattr(parsed, "model_dump") else dict(parsed)
        return json.loads(resp.text)

    async def structured(self, prompt: str, schema, pdf_bytes=None) -> dict:
        return await asyncio.to_thread(self._structured_sync, prompt, schema, pdf_bytes)

    # ---------- نص عادي (تلخيص...) ----------
    def text(self, prompt: str, max_wait: float = 60) -> str:
        resp = self._generate(
            [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])],
            types.GenerateContentConfig(temperature=0.2), max_wait)
        return (resp.text or "").strip()

    # ---------- بحث على الإنترنت (Google Search grounding) ----------
    def grounded(self, prompt: str, max_wait: float = 45):
        """بيرجع (النص, المصادر). البحث بيتعمل في طلب منفصل لأن Gemini مبيجمعش بحث جوجل مع أدوات الدوال في نفس الطلب."""
        resp = self._generate(
            [types.Content(role="user", parts=[types.Part.from_text(text=prompt)])],
            types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0.2),
            max_wait)
        sources, seen = [], set()
        try:
            for ch in (resp.candidates[0].grounding_metadata.grounding_chunks or []):
                w = getattr(ch, "web", None)
                if w and w.uri and w.uri not in seen:
                    seen.add(w.uri)
                    sources.append({"title": w.title or "", "url": w.uri})
        except (AttributeError, IndexError, TypeError):
            pass
        return (resp.text or "").strip(), sources

    # ---------- فيديو يوتيوب مباشرة (احتياطي لما مفيش transcript) ----------
    def video(self, url: str, prompt: str, max_wait: float = 120) -> str:
        parts = [types.Part(file_data=types.FileData(file_uri=url)), types.Part.from_text(text=prompt)]
        resp = self._generate(
            [types.Content(role="user", parts=parts)],
            types.GenerateContentConfig(
                temperature=0.2, media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW),
            max_wait)
        return (resp.text or "").strip()

    # ---------- محادثة بأدوات (حلقة يدوية: مفيش أداة بتتنفذ مرتين لو المفتاح اتبدل) ----------
    def chat(self, system: str, history: list, text: str, tools: list,
             max_wait: float = 25, max_rounds: int = 12) -> str:
        fns = {f.__name__: f for f in tools}
        contents = [types.Content(role=r, parts=[types.Part.from_text(text=t)]) for r, t in history]
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
        config = types.GenerateContentConfig(
            system_instruction=system, tools=tools, temperature=0.4,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        for _ in range(max_rounds):
            resp = self._generate(contents, config, max_wait)
            calls = resp.function_calls or []
            if not calls:
                return (resp.text or "").strip() or "تمام."
            contents.append(resp.candidates[0].content)
            parts = []
            for fc in calls:
                fn = fns.get(fc.name)
                try:
                    result = fn(**_coerce(fn, dict(fc.args or {}))) if fn else {"error": "أداة مش موجودة"}
                except Exception as e:  # noqa: BLE001
                    result = {"error": str(e)}
                    self.on_event("tool_error", f"{fc.name}: {str(e)[:200]}")
                if not isinstance(result, dict):
                    result = {"result": result}
                parts.append(types.Part.from_function_response(name=fc.name, response=result))
            contents.append(types.Content(role="user", parts=parts))
        return "وصلت لحد الخطوات المسموح بيها. ابعتلي الطلب تاني بتفصيل أقل."
