import time

from .db import now


def counts(db, days: int = 1) -> dict:
    since = now() - days * 86400
    published = db.q(
        "SELECT section, title, final_name FROM items WHERE status='published' AND published_at>=? ORDER BY section, id",
        (since,),
    )
    one = lambda s, a=(): db.one(s, a)["c"]
    return {
        "published": published,
        "duplicates": one("SELECT COUNT(*) c FROM items WHERE status='duplicate' AND updated_at>=?", (since,)),
        "ignored": one("SELECT COUNT(*) c FROM items WHERE status='ignored' AND updated_at>=?", (since,)),
        "failed": one("SELECT COUNT(*) c FROM items WHERE status='failed' AND updated_at>=?", (since,)),
        "pending": one("SELECT COUNT(*) c FROM items WHERE status='pending'"),
        "queue": one("SELECT COUNT(*) c FROM items WHERE status IN ('new','approved')"),
    }


def gaps(db, gap_days: int):
    limit = now() - gap_days * 86400
    out = []
    for s in db.q("SELECT name FROM sections ORDER BY name"):
        r = db.one("SELECT MAX(published_at) m FROM items WHERE status='published' AND section=?", (s["name"],))
        last = r["m"] if r else None
        if not last or last < limit:
            out.append(s["name"])
    return out


def build(db, days: int = 1, gap_days: int = 7) -> str:
    c = counts(db, days)
    label = "اليوم" if days == 1 else f"آخر {days} يوم"
    lines = [f"📊 تقرير {label}", ""]
    if c["published"]:
        lines.append(f"✅ اتنشر {len(c['published'])} ملف:")
        cur = None
        for p in c["published"]:
            if p["section"] != cur:
                cur = p["section"]
                lines.append(f"\n📚 {cur}")
            lines.append(f"  • {p['title'] or p['final_name']}")
        lines.append("")
    else:
        lines += ["✅ مفيش حاجة اتنشرت الفترة دي.", ""]
    lines.append(f"🔁 مكرر اتتجاهل: {c['duplicates']}")
    lines.append(f"🚫 مش تعليمي اتتجاهل: {c['ignored']}")
    lines.append(f"⚠️ فشل: {c['failed']}")
    lines.append(f"⏳ مستني موافقتك: {c['pending']}")
    lines.append(f"📥 في الطابور: {c['queue']}")
    g = gaps(db, gap_days)
    if g:
        lines += ["", f"📭 أقسام معندهاش جديد من {gap_days} أيام: " + "، ".join(g)]
    return "\n".join(lines)


def brief(db) -> str:
    """ملخص الصبح: مهام + ملفات مستنية + فشل."""
    c = counts(db, 1)
    tasks = db.q("SELECT text FROM tasks WHERE done=0 ORDER BY id LIMIT 10")
    lines = ["☀️ صباح الخير! ملخص يومك:", ""]
    lines.append(f"✅ اتنشر آخر 24 ساعة: {len(c['published'])}")
    lines.append(f"⏳ مستني موافقتك: {c['pending']}")
    if c["failed"]:
        lines.append(f"⚠️ فشلوا: {c['failed']}")
    if tasks:
        lines += ["", "📝 مهامك المفتوحة:"] + [f"  • {t['text']}" for t in tasks]
    return "\n".join(lines)
