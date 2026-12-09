"""لقطة وعي: بتتحط في تعليمات المساعد كل رسالة، عشان يعرف حالته وحالة شغله وقت الكلام."""
from datetime import datetime
from zoneinfo import ZoneInfo


def _fmt(ts, tz) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%m-%d %H:%M") if ts else "-"


def snapshot(ctx) -> str:
    db = ctx.db
    tz = ZoneInfo(ctx.cfg.get("timezone", "Africa/Cairo"))
    L = []

    st = db.q("SELECT status, COUNT(*) c FROM items GROUP BY status ORDER BY c DESC")
    L.append("الطابور: " + (" | ".join(f"{r['status']}={r['c']}" for r in st) or "فاضي")
             + (" (متوقف)" if ctx.paused() else ""))

    pend = db.q("SELECT id,title,orig_name,section FROM items WHERE status='pending' ORDER BY id LIMIT 5")
    if pend:
        L.append("مستنية موافقة: " + "؛ ".join(
            f"#{p['id']} {p['title'] or p['orig_name']} ({p['section'] or 'بدون قسم'})" for p in pend))

    pub = db.q("SELECT id,title,final_name,section,published_at FROM items WHERE status='published' "
               "ORDER BY published_at DESC LIMIT 5")
    if pub:
        L.append("آخر المنشور: " + "؛ ".join(
            f"#{p['id']} {p['title'] or p['final_name']} [{p['section']}] {_fmt(p['published_at'], tz)}" for p in pub))

    bad = db.q("SELECT id,orig_name,error FROM items WHERE status='failed' ORDER BY updated_at DESC LIMIT 3")
    if bad:
        L.append("فاشلة: " + "؛ ".join(f"#{b['id']} {b['orig_name']} ({(b['error'] or '')[:60]})" for b in bad))

    tasks = db.q("SELECT id,text,remind_at FROM tasks WHERE done=0 ORDER BY id LIMIT 8")
    if tasks:
        L.append("مهام مفتوحة: " + "؛ ".join(
            f"#{t['id']} {t['text']}" + (f" ⏰{_fmt(t['remind_at'], tz)}" if t["remind_at"] else "") for t in tasks))

    chans = [r["ref"] for r in db.q("SELECT ref FROM channels ORDER BY ref")]
    L.append("القنوات: " + (", ".join(chans) or "مفيش"))

    pool = getattr(getattr(ctx, "llm", None), "pool", None)
    if pool:
        k = pool.status(ctx.llm.model)
        L.append(f"مفاتيح Gemini: {k['ready']} جاهز من {k['total']}" + (f" ({k['dead']} معطل)" if k["dead"] else ""))

    ev = db.q("SELECT kind,text,created_at FROM events ORDER BY id DESC LIMIT 8")
    if ev:
        L.append("آخر الأحداث:\n" + "\n".join(f"  {_fmt(e['created_at'], tz)} {e['text']}" for e in reversed(ev)))

    n = db.one("SELECT COUNT(*) c FROM corrections")["c"]
    if n:
        L.append(f"عدد التصحيحات اللي اتعلمتها منك: {n}")
    return "\n".join(L)
