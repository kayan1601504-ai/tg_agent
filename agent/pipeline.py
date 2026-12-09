import asyncio
import hashlib
import logging
import random
import re
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from telethon import events
from telethon.errors import FloodWaitError

from . import classifier, downloader, items, peers, publisher, reports
from .db import now
from .keypool import AllKeysBusy, AllKeysDead
from .naming import ext_of, safe_filename

log = logging.getLogger("pipeline")
URL_RE = re.compile(r"https?://[^\s<>\"')،]+")


def _is_telegram_link(u: str) -> bool:
    return bool(re.match(r"https?://(t\.me|telegram\.me|telegram\.org)/", u, re.I))


def norm_channel(ref: str) -> str:
    ref = ref.strip()
    ref = re.sub(r"^https?://(t\.me|telegram\.me)/", "", ref, flags=re.I).strip("/")
    if ref.lstrip("-").isdigit():
        return ref.replace("-100", "", 1)
    return "@" + ref.lstrip("@").lower()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ استقبال
async def ingest_message(ctx, msg, source: str, via: str = "user") -> list:
    """بيحول الرسالة لعناصر (ملف و/أو روابط) في الطابور."""
    db, cfg = ctx.db, ctx.cfg
    created = []
    caption = msg.message or ""
    exts = {e.lower() for e in cfg.get("allowed_extensions", [])}
    max_bytes = int(cfg.get("max_file_mb", 200)) * 1024 * 1024

    if msg.document and msg.file:
        name = msg.file.name or f"file_{msg.id}{msg.file.ext or ''}"
        if ext_of(name) in exts and (msg.file.size or 0) <= max_bytes:
            if not db.one("SELECT id FROM items WHERE kind='file' AND chat_id=? AND msg_id=?",
                          (msg.chat_id, msg.id)):
                created.append(db.add_item(
                    source=source, kind="file", chat_id=msg.chat_id, msg_id=msg.id, via=via,
                    orig_name=name, caption=caption[:2000], size=msg.file.size,
                ))

    urls = URL_RE.findall(caption)
    for e in (msg.entities or []):
        u = getattr(e, "url", None)
        if u:
            urls.append(u)
    seen = set()
    for url in urls:
        url = url.rstrip(".,)")
        if url in seen or _is_telegram_link(url):
            continue
        seen.add(url)
        if db.one("SELECT id FROM items WHERE kind='link' AND link=?", (url,)):
            continue
        created.append(db.add_item(
            source=source, kind="link", link=url, chat_id=msg.chat_id, msg_id=msg.id, via=via,
            orig_name=url[:80], caption=caption[:2000],
        ))
    if created:
        db.log_event("ingest", f"جديد من {source}: {len(created)} عنصر")
    return created


def register_user_handlers(ctx):
    @ctx.user.on(events.NewMessage(incoming=True))
    async def _on_message(event):
        if event.is_private:
            return
        watched = {r["ref"].lower() for r in ctx.db.q("SELECT ref FROM channels")}
        if not watched:
            return
        chat = await event.get_chat()
        uname = (getattr(chat, "username", None) or "").lower()
        keys = {str(event.chat_id).replace("-100", "", 1)}
        if uname:
            keys.add("@" + uname)
        if not (keys & watched):
            return
        source = ("@" + uname) if uname else str(event.chat_id)
        await ingest_message(ctx, event.message, source)


# ------------------------------------------------------------------ معالجة
async def process_new(ctx, it: dict):
    db = ctx.db
    cfg = ctx.cfg
    manual = it["source"] == "manual"
    path = Path(it["local_path"]) if it.get("local_path") else None

    if not path or not path.exists():
        if it["kind"] == "file":
            client = ctx.user if it["via"] == "user" else ctx.bot
            msg = await client.get_messages(it["chat_id"], ids=it["msg_id"])
            if not msg:
                raise RuntimeError("الرسالة الأصلية اتمسحت")
            dest = ctx.downloads / f"{it['id']}_{safe_filename(it['orig_name'])}"
            got = await client.download_media(msg, file=str(dest))
            if not got:
                raise RuntimeError("التحميل فشل")
            path = Path(got)
        else:
            max_bytes = int(cfg.get("max_file_mb", 200)) * 1024 * 1024
            try:
                path, name = await asyncio.to_thread(downloader.fetch_sync, it["link"], ctx.downloads, max_bytes)
            except downloader.NotAFile as e:
                db.update_item(it["id"], status="failed" if manual else "ignored", error=str(e))
                if manual:
                    await ctx.notify(f"⚠️ الرابط #{it['id']} مش ملف مباشر: {ctx.esc(e)}\n{ctx.esc(it['link'])}")
                return
            if ext_of(name) not in {e.lower() for e in cfg.get("allowed_extensions", [])}:
                path.unlink(missing_ok=True)
                db.update_item(it["id"], status="ignored", error=f"امتداد غير مدعوم: {ext_of(name)}")
                return
            db.update_item(it["id"], orig_name=name)
            it["orig_name"] = name
        db.update_item(it["id"], local_path=str(path))

    # تكرار بنفس المحتوى
    h = await asyncio.to_thread(sha256_file, path)
    dup = db.one(
        "SELECT id FROM items WHERE file_hash=? AND id<>? AND status NOT IN ('failed','rejected','ignored')",
        (h, it["id"]),
    )
    if dup:
        path.unlink(missing_ok=True)
        db.update_item(it["id"], status="duplicate", file_hash=h, reason=f"نفس ملف #{dup['id']}", local_path=None)
        if manual:
            await ctx.notify(f"🔁 الملف #{it['id']} مكرر (نفس #{dup['id']}).")
        return
    db.update_item(it["id"], file_hash=h)

    # تصنيف
    it = db.item(it["id"])
    r = await classifier.classify(ctx, it, path)
    db.update_item(
        it["id"], section=r.get("section"), ai_section=r.get("section"), subject=r.get("subject"),
        title=r.get("title"), ai_title=r.get("title"), grade=r.get("grade"),
        confidence=r.get("confidence"), reason=r.get("reason"),
    )
    items.refresh_name(ctx, it["id"])

    if not r.get("is_relevant") and not manual:
        path.unlink(missing_ok=True)
        db.update_item(it["id"], status="ignored", local_path=None)
        return

    # تكرار بالعنوان داخل القسم
    if r.get("section"):
        sim = classifier.find_similar(db, r["section"], r.get("title"))
        if sim and not manual:
            path.unlink(missing_ok=True)
            db.update_item(it["id"], status="duplicate", reason=f"عنوان مشابه جدا لـ '{sim['title']}'", local_path=None)
            return

    auto = (
        not ctx.approval_mode()
        and r.get("section")
        and float(r.get("confidence") or 0) >= ctx.threshold()
    )
    if auto:
        db.update_item(it["id"], status="approved")
    else:
        db.update_item(it["id"], status="pending")
        await ctx.ask_approval(ctx, it["id"])


async def publish_item(ctx, it: dict):
    db = ctx.db
    src = Path(it["local_path"]) if it.get("local_path") else None
    if not src or not src.exists():
        db.update_item(it["id"], status="new", local_path=None)  # نعيد التحميل
        return
    out_dir = ctx.downloads / "out" / str(it["id"])
    out_dir.mkdir(parents=True, exist_ok=True)
    final_name = it.get("final_name") or src.name
    dst = out_dir / final_name
    if src != dst:
        shutil.move(str(src), str(dst))
    db.update_item(it["id"], local_path=str(dst))

    if ctx.cfg.get("image_bot", {}).get("enabled"):
        covered = await publisher.add_cover(ctx, dst)
        final = out_dir / final_name
        if covered.suffix.lower() == final.suffix.lower():
            covered.replace(final)
            dst = final
        else:
            dst = covered

    await publisher.send(ctx, db.item(it["id"]), dst)
    db.update_item(it["id"], status="published", published_at=now(), error=None)
    db.add_catalog(it["section"], it.get("subject") or "", it.get("title") or final_name, it["id"])
    if not ctx.cfg.get("keep_files_after_publish", False):
        shutil.rmtree(out_dir, ignore_errors=True)
        db.update_item(it["id"], local_path=None)
    db.log_event("publish", f"اتنشر #{it['id']} في {it['section']}: {final_name}")
    await ctx.notify(
        f"✅ <b>اتنشر #{it['id']}</b>\n📚 {ctx.esc(it['section'])}\n📄 {ctx.esc(final_name)}"
    )


async def _fail(ctx, it, err: Exception):
    attempts = (it.get("attempts") or 0) + 1
    log.exception("item %s failed", it["id"])
    ctx.db.log_event("error", f"#{it['id']} {str(err)[:120]}")
    if attempts >= 3:
        ctx.db.update_item(it["id"], status="failed", attempts=attempts, error=str(err)[:500])
        await ctx.notify(f"⚠️ <b>فشل #{it['id']}</b> بعد 3 محاولات\n{ctx.esc(err)}\nلو عايز: «أعد المحاولة في {it['id']}»")
        # تصعيد تلقائي لـ instinct (لو متظبط): بيشخّص ويبلغك بالرد من غير ما يوقف الطابور
        peers.escalate(
            ctx, "instinct",
            f"الـ Agent بتاع قنوات تيليجرام فشل في معالجة ملف #{it['id']} ({it.get('orig_name')}) 3 مرات. "
            f"نوع المصدر: {it.get('kind')}. الخطأ: {str(err)[:400]}. ممكن تشخّص السبب وتقترح حل؟",
            f"فشل #{it['id']} وسألت instinct عنه.")
    else:
        ctx.db.update_item(
            it["id"], attempts=attempts, error=str(err)[:500], next_try=now() + 90 * attempts
        )


async def _key_notice(ctx, text: str):
    """تنبيه المفاتيح مرة في الساعة بالكتير عشان منزعجكش."""
    last = int(ctx.db.get("last_key_notice", "0"))
    if now() - last >= 3600:
        ctx.db.set("last_key_notice", now())
        await ctx.notify_plain(text)


async def worker(ctx):
    """طابور واحد بيشتغل ببطء وبشكل طبيعي عشان نتجنب الحظر."""
    while True:
        try:
            if ctx.paused():
                await asyncio.sleep(5)
                continue
            it = ctx.db.next_item("approved") or ctx.db.next_item("new")
            if not it:
                await asyncio.sleep(3)
                continue
            try:
                if it["status"] == "approved":
                    await publish_item(ctx, it)
                else:
                    await process_new(ctx, it)
            except AllKeysBusy:
                ctx.db.update_item(it["id"], next_try=now() + 300)
                ctx.db.log_event("key", f"كل المفاتيح مشغولة، #{it['id']} اتأجل 5 دقايق")
                await _key_notice(ctx, "⏳ كل مفاتيح Gemini وصلت للحد مؤقتا. الملفات هتكمل لوحدها بعد شوية.")
            except AllKeysDead:
                ctx.db.update_item(it["id"], next_try=now() + 3600)
                await _key_notice(ctx, "🛑 كل مفاتيح Gemini مش صالحة. راجع GEMINI_API_KEYS.")
            except FloodWaitError as e:
                log.warning("FloodWait %ss", e.seconds)
                await asyncio.sleep(min(e.seconds + 1, 900))
            except Exception as e:  # noqa: BLE001
                await _fail(ctx, it, e)
            lo, hi = ctx.cfg.get("delay_between_items_sec", [5, 15])
            await asyncio.sleep(random.uniform(lo, hi))
        except Exception:  # noqa: BLE001
            log.exception("worker loop error")
            await asyncio.sleep(10)


# ------------------------------------------------------------------ استباقي
def _mins(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


async def scheduler(ctx):
    """تقرير يومي + ملخص الصبح + تذكيرات المهام + تنبيه الملفات المتأخرة."""
    tz = ZoneInfo(ctx.cfg.get("timezone", "Africa/Cairo"))
    while True:
        try:
            cfg, db = ctx.cfg, ctx.db
            n = datetime.now(tz)
            today = n.strftime("%Y-%m-%d")
            cur = n.hour * 60 + n.minute

            rt = cfg.get("daily_report_time", "21:00")
            if cur >= _mins(rt) and db.get("last_report_date") != today:
                db.set("last_report_date", today)
                await ctx.notify_plain(reports.build(db, 1, int(cfg.get("gap_alert_days", 7))))

            bt = cfg.get("morning_brief_time", "08:30")
            if _mins(bt) <= cur < _mins(bt) + 180 and db.get("last_brief_date") != today:
                db.set("last_brief_date", today)
                await ctx.notify_plain(reports.brief(db))

            for t in db.q("SELECT id, text FROM tasks WHERE done=0 AND reminded=0 "
                          "AND remind_at>0 AND remind_at<=?", (now(),)):
                db.x("UPDATE tasks SET reminded=1 WHERE id=?", (t["id"],))
                await ctx.notify(f"⏰ <b>تذكير:</b> {ctx.esc(t['text'])}")

            hrs = float(cfg.get("pending_nudge_hours", 6))
            old = db.one("SELECT COUNT(*) c, MIN(updated_at) m FROM items WHERE status='pending'")
            if old["c"] and old["m"] and old["m"] < now() - hrs * 3600 and db.get("last_nudge_date") != today:
                db.set("last_nudge_date", today)
                await ctx.notify(f"📌 عندك {old['c']} ملف مستني موافقتك من فترة. اكتب /queue.")
        except Exception:  # noqa: BLE001
            log.exception("scheduler error")
        await asyncio.sleep(30)
