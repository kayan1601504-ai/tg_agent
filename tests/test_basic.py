import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from agent import items, reports
from agent.awareness import snapshot
from agent.db import DB
from agent.keypool import KeyPool, classify_error
from agent.naming import clean_text, make_name
from agent.pipeline import norm_channel
from agent.tools import build_tools


def make_ctx():
    d = Path(tempfile.mkdtemp())
    db = DB(d / "t.db")
    cfg = {"naming": {"template": "{subject} - {title}", "max_len": 120}, "timezone": "Africa/Cairo"}
    ctx = SimpleNamespace(db=db, cfg=cfg, paused=lambda: False)
    db.x("INSERT INTO sections(name, description) VALUES('الجامعة','x')")
    return ctx


class Basic(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(clean_text("ملخص @chan https://t.me/x الكهربية_ 2024?"), "ملخص الكهربية 2024")

    def test_name(self):
        self.assertEqual(make_name("{subject} - {title}", ".PDF", subject="فيزياء", title="الكهربية"),
                         "فيزياء - الكهربية.pdf")
        self.assertEqual(make_name("{subject} - {title}", ".pdf", subject="", title="الكهربية"),
                         "الكهربية.pdf")

    def test_channel(self):
        self.assertEqual(norm_channel("https://t.me/AbC"), "@abc")
        self.assertEqual(norm_channel("-1001234"), "1234")

    def test_items_flow(self):
        ctx = make_ctx()
        iid = ctx.db.add_item(source="@c", kind="file", orig_name="a.pdf", status="pending",
                              section=None, ai_section=None, subject="كيمياء", title="مراجعة")
        self.assertFalse(items.approve(ctx, iid)["ok"])          # من غير قسم
        self.assertTrue(items.set_section(ctx, iid, "الجامعة")["ok"])
        self.assertEqual(ctx.db.item(iid)["final_name"], "كيمياء - مراجعة.pdf")
        self.assertTrue(items.approve(ctx, iid)["ok"])
        self.assertEqual(ctx.db.item(iid)["status"], "approved")
        self.assertEqual(len(ctx.db.q("SELECT * FROM corrections")), 1)  # اتعلم من التصحيح

    def test_tools_and_report(self):
        ctx = make_ctx()
        tools = {f.__name__: f for f in build_tools(ctx)}
        tools["add_channel"]("https://t.me/Demo")
        self.assertEqual(tools["list_channels"]()["channels"], ["@demo"])
        self.assertFalse(tools["add_task"]("x", "بكرة")["ok"])               # صيغة وقت غلط
        r = tools["add_task"]("مراجعة", "2030-01-01T17:00")
        self.assertTrue(r["reminder"])
        tid = r["task_id"]
        self.assertGreater(ctx.db.one("SELECT remind_at r FROM tasks WHERE id=?", (tid,))["r"], 0)
        self.assertEqual(len(tools["list_tasks"]()["tasks"]), 1)
        tools["complete_task"](tid)
        self.assertEqual(tools["list_tasks"]()["tasks"], [])
        self.assertIn("تقرير", reports.build(ctx.db, 1, 7))


    def test_keypool(self):
        p = KeyPool(["a", "b", "b", "c"])
        self.assertEqual(p.keys, ["a", "b", "c"])
        self.assertEqual([p.pick("m") for _ in range(4)], ["a", "b", "c", "a"])   # تناوب
        p.limited("b", "m")
        self.assertNotIn("b", [p.pick("m") for _ in range(4)])                      # راحة
        self.assertIsNotNone(p.pick("other-model"))                                  # الموديل التاني مستقل
        p.bad("a"); p.bad("c")
        self.assertIsNone(p.pick("m"))
        self.assertGreater(p.soonest(["m"]), 0)
        p.bad("b")
        self.assertIsNone(p.soonest(["m"]))                                          # كلهم مش صالحين
        self.assertEqual(p.status()["dead"], 3)

    def test_errors(self):
        class E(Exception):
            def __init__(self, code, msg): super().__init__(msg); self.code = code
        self.assertEqual(classify_error(E(429, "RESOURCE_EXHAUSTED")), "quota")
        self.assertEqual(classify_error(E(400, "API key not valid. Please pass a valid API key")), "auth")
        self.assertEqual(classify_error(E(503, "The model is overloaded")), "transient")
        self.assertEqual(classify_error(E(400, "bad schema")), "other")

    def test_snapshot_and_brief(self):
        ctx = make_ctx()
        ctx.llm = SimpleNamespace(model="m", pool=KeyPool(["k1", "k2"]))
        ctx.db.add_item(source="@c", kind="file", orig_name="a.pdf", status="pending", title="ملخص", section="الجامعة")
        ctx.db.log_event("ingest", "جديد من @c: 1 عنصر")
        ctx.db.x("INSERT INTO tasks(text,created_at) VALUES('مهمة',1)")
        snap = snapshot(ctx)
        for needle in ("pending=1", "ملخص", "مهمة", "2 جاهز من 2", "جديد من @c"):
            self.assertIn(needle, snap)
        self.assertIn("مهامك المفتوحة", reports.brief(ctx.db))


if __name__ == "__main__":
    unittest.main()
