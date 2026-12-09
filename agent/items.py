"""عمليات متزامنة على العناصر (بتستخدمها الأدوات وأزرار الموافقة)."""
from pathlib import Path

from .naming import ext_of, make_name


def refresh_name(ctx, item_id: int):
    it = ctx.db.item(item_id)
    ext = ext_of(it.get("local_path") or "") or ext_of(it.get("orig_name") or "")
    nm = ctx.cfg.get("naming", {})
    name = make_name(
        nm.get("template", "{subject} - {title}"),
        ext,
        int(nm.get("max_len", 120)),
        subject=it.get("subject"),
        title=it.get("title"),
        section=it.get("section"),
        grade=it.get("grade"),
    )
    ctx.db.update_item(item_id, final_name=name)
    return name


def find_section(ctx, name: str):
    name = (name or "").strip().lower()
    for s in ctx.db.q("SELECT name FROM sections"):
        if s["name"].strip().lower() == name:
            return s["name"]
    return None


def _learn(ctx, it, new_section, new_title):
    if (new_section and new_section != it.get("ai_section")) or (
        new_title and new_title != it.get("ai_title")
    ):
        ctx.db.add_correction(
            it.get("orig_name"), it.get("ai_section"), it.get("ai_title"),
            new_section or it.get("section"), new_title or it.get("title"),
        )


def set_section(ctx, item_id: int, section: str):
    sec = find_section(ctx, section)
    if not sec:
        return {"ok": False, "error": f"القسم '{section}' مش موجود"}
    it = ctx.db.item(item_id)
    if not it:
        return {"ok": False, "error": "العنصر مش موجود"}
    ctx.db.update_item(item_id, section=sec)
    _learn(ctx, it, sec, None)
    refresh_name(ctx, item_id)
    return {"ok": True, "section": sec}


def set_title(ctx, item_id: int, title: str):
    it = ctx.db.item(item_id)
    if not it:
        return {"ok": False, "error": "العنصر مش موجود"}
    ctx.db.update_item(item_id, title=title.strip())
    _learn(ctx, it, None, title.strip())
    return {"ok": True, "final_name": refresh_name(ctx, item_id)}


def approve(ctx, item_id: int):
    it = ctx.db.item(item_id)
    if not it:
        return {"ok": False, "error": "العنصر مش موجود"}
    if it["status"] != "pending":
        return {"ok": False, "error": f"الحالة الحالية '{it['status']}'، مش مستنية موافقة. جرب retry_item"}
    if not it.get("section"):
        return {"ok": False, "error": "لازم تحدد القسم الأول"}
    ctx.db.update_item(item_id, status="approved", attempts=0, next_try=0)
    return {"ok": True}


def reject(ctx, item_id: int):
    it = ctx.db.item(item_id)
    if not it:
        return {"ok": False, "error": "العنصر مش موجود"}
    ctx.db.update_item(item_id, status="rejected")
    p = it.get("local_path")
    if p:
        Path(p).unlink(missing_ok=True)
    return {"ok": True}


def retry(ctx, item_id: int):
    it = ctx.db.item(item_id)
    if not it:
        return {"ok": False, "error": "العنصر مش موجود"}
    ctx.db.update_item(item_id, status="new", attempts=0, next_try=0, error=None)
    return {"ok": True}
