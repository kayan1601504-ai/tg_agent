import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent import learning, peers, web, youtube
from agent.db import DB
from agent.llm import LLM
from agent.tools import build_tools


def make_ctx(**cfg):
    d = Path(tempfile.mkdtemp())
    db = DB(d / "t.db")
    s = SimpleNamespace(session="SESSION_SECRET_123", bot_token="BOT_TOKEN_SECRET", api_hash="HASHSECRET123",
                        gemini_keys=["GEMINIKEY_ABCDEFG"])
    return SimpleNamespace(db=db, cfg={"timezone": "Africa/Cairo", **cfg}, s=s, loop=None,
                           paused=lambda: False)


class FakeMsg:
    def __init__(self, text): self.text = text


class FakeConv:
    def __init__(self, replies): self.replies, self.sent = list(replies), []
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def send_message(self, m): self.sent.append(m)
    async def get_response(self, timeout=None):
        if not self.replies:
            raise asyncio.TimeoutError
        return FakeMsg(self.replies.pop(0))


class Web(unittest.TestCase):
    def test_video_id(self):
        for u in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5", "https://youtu.be/dQw4w9WgXcQ",
                  "https://youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"):
            self.assertEqual(youtube.video_id(u), "dQw4w9WgXcQ")
        with self.assertRaises(ValueError):
            youtube.video_id("https://example.com")

    def test_html_to_text(self):
        t, x = web.html_to_text("<html><title>عنوان</title><nav>قايمة</nav><script>bad()</script>"
                                "<p>فقرة 1</p><p>فقرة 2</p></html>")
        self.assertEqual(t, "عنوان")
        self.assertIn("فقرة 1", x)
        self.assertNotIn("bad", x)
        self.assertNotIn("قايمة", x)

    def test_ssrf_guard(self):
        for u in ("http://127.0.0.1/x", "http://localhost:8000", "http://169.254.169.254/latest/meta-data",
                  "http://10.0.0.5/", "file:///etc/passwd", "ftp://example.com"):
            with self.assertRaises(web.UnsafeURL, msg=u):
                web.check_url(u)

    def test_grounded_sources(self):
        llm = LLM(["k"], "m")
        ch = lambda u: SimpleNamespace(web=SimpleNamespace(uri=u, title="t"))
        resp = SimpleNamespace(text=" جواب ", candidates=[SimpleNamespace(
            grounding_metadata=SimpleNamespace(grounding_chunks=[ch("http://a"), ch("http://a"), ch("http://b")]))])
        llm._generate = lambda *a, **k: resp
        text, src = llm.grounded("q")
        self.assertEqual(text, "جواب")
        self.assertEqual([s["url"] for s in src], ["http://a", "http://b"])
        llm._generate = lambda *a, **k: SimpleNamespace(text="x", candidates=[])
        self.assertEqual(llm.grounded("q"), ("x", []))


class Peers(unittest.TestCase):
    def test_conf_and_tools(self):
        ctx = make_ctx(peers={"instinct": {"username": "", "max_calls_per_hour": 2}})
        t = {f.__name__: f for f in build_tools(ctx)}
        self.assertFalse(peers.is_ready(peers.conf(ctx, "instinct")))
        self.assertFalse(t["list_peer_agents"]()["peers"][0]["ready"])
        self.assertTrue(t["set_peer_agent"]("Instinct", username="https://t.me/instinct_bot")["ok"])
        p = peers.conf(ctx, "instinct")
        self.assertEqual(p["username"], "@instinct_bot")
        self.assertEqual(p["max_calls_per_hour"], 2)   # دمج مع config.json
        self.assertTrue(peers.is_ready(p))
        self.assertFalse(t["set_peer_agent"]("x")["ok"])

    def test_scrub(self):
        ctx = make_ctx()
        out = peers.scrub(ctx, "token BOT_TOKEN_SECRET و GEMINIKEY_ABCDEFG و SESSION_SECRET_123")
        self.assertNotIn("SECRET", out)
        self.assertNotIn("GEMINIKEY", out)

    def test_ask_not_ready_and_telegram_flow(self):
        ctx = make_ctx(peers={"instinct": {"username": "@inst", "max_calls_per_hour": 2, "quiet_sec": 0.1}})
        conv = FakeConv(["رد 1", "رد 2"])
        ctx.user = SimpleNamespace(conversation=lambda *a, **k: conv)

        async def run():
            with self.assertRaises(peers.PeerError):
                await peers.ask(ctx, "nobody", "hi")
            r = await peers.ask(ctx, "instinct", "عندي مشكلة BOT_TOKEN_SECRET")
            self.assertEqual(r, "رد 1\nرد 2")
            self.assertNotIn("BOT_TOKEN_SECRET", conv.sent[0])        # السر اتشال قبل الإرسال
            conv.replies = ["تاني"]
            await peers.ask(ctx, "instinct", "كمان")
            with self.assertRaises(peers.PeerError):                  # الحد الأقصى في الساعة
                await peers.ask(ctx, "instinct", "تالت")
        asyncio.run(run())
        self.assertEqual(len(ctx.db.q("SELECT * FROM peer_log WHERE direction='in'")), 2)

    def test_ask_timeout_first(self):
        ctx = make_ctx(peers={"instinct": {"username": "@inst"}})
        ctx.user = SimpleNamespace(conversation=lambda *a, **k: FakeConv([]))
        with self.assertRaises(peers.PeerError):
            asyncio.run(peers.ask(ctx, "instinct", "hi"))


class Learning(unittest.TestCase):
    def test_lessons_and_skills_tools(self):
        ctx = make_ctx()
        t = {f.__name__: f for f in build_tools(ctx)}
        r = t["save_lesson"]("تسمية", "اسم الملف لازم يبدأ باسم المادة")
        self.assertTrue(r["ok"])
        self.assertTrue(t["save_lesson"]("تسمية", "اسم الملف لازم يبدأ باسم المادة")["duplicate"])
        self.assertFalse(t["save_lesson"]("x", "قص")["ok"])
        self.assertIn("اسم الملف", learning.lessons_block(ctx.db))
        self.assertEqual(len(t["search_lessons"]("المادة")["results"]), 1)
        t["forget_lesson"](r["lesson_id"])
        self.assertEqual(t["list_lessons"]()["lessons"], [])

        self.assertTrue(t["save_skill"]("حل فشل التحميل", "لما لينك درايف يفشل", "1. جرب لينك تاني\n2. اسأل instinct")["ok"])
        self.assertIn("حل فشل التحميل", learning.skills_block(ctx.db))
        self.assertEqual(t["get_skill"]("حل فشل التحميل")["steps"].splitlines()[0], "1. جرب لينك تاني")
        self.assertEqual(ctx.db.one("SELECT uses FROM skills")["uses"], 1)
        self.assertIn("error", t["get_skill"]("مش موجودة"))
        t["propose_improvement"]("أداة جديدة", "تفاصيل")
        self.assertEqual(ctx.db.one("SELECT kind FROM lessons WHERE kind='proposal'")["kind"], "proposal")

    def test_lesson_cap(self):
        ctx = make_ctx()
        for i in range(learning.MAX_LESSONS + 5):
            learning.add_lesson(ctx.db, "t", f"درس رقم {i} طويل كفاية")
        self.assertEqual(ctx.db.one("SELECT COUNT(*) c FROM lessons WHERE kind='lesson'")["c"], learning.MAX_LESSONS)

    def test_reflect(self):
        ctx = make_ctx()
        ctx.db.log_event("error", "#5 download failed")
        ctx.db.x("INSERT INTO chat_log(role,text,created_at) VALUES('user','خلي الأسماء تبدأ بالمادة',1)")
        learning.add_lesson(ctx.db, "قديم", "درس قديم موجود فعلا")
        seen = {}
        def fake(prompt, schema, pdf_bytes=None, max_wait=0):
            seen["p"] = prompt
            return {"lessons": [{"topic": "a", "text": "درس قديم موجود فعلا"}, {"topic": "b", "text": "درس جديد مفيد"}]}
        ctx.llm = SimpleNamespace(_structured_sync=fake)
        added = learning.reflect(ctx)
        self.assertEqual([a["text"] for a in added], ["درس جديد مفيد"])     # المكرر اتشال
        self.assertIn("download failed", seen["p"])
        self.assertNotEqual(ctx.db.get("last_reflect_chat_id"), "0")
        ctx.llm = SimpleNamespace(_structured_sync=lambda *a, **k: self.fail("مفروض مفيش حاجة جديدة"))
        self.assertEqual(learning.reflect(ctx), [])  # مفيش جديد من بعد آخر مراجعة


if __name__ == "__main__":
    unittest.main()
