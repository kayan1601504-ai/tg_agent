"""بوت التحكم: الأوامر، أزرار الموافقة، والمحادثة مع المساعد."""
import logging

from telethon import Button, events

from . import items, pipeline, reports
from .keypool import AllKeysBusy, AllKeysDead

log = logging.getLogger("ui")

HELP = """👋 أنا الـ Agent بتاعك. اتكلم معايا عادي أو استخدم الأوامر:

/status الحالة العامة
/keys حالة مفاتيح Gemini
/report [أيام] تقرير
/queue الملفات المستنية موافقتك
/sections الأقسام
/approval on|off وضع الموافقة (on = كل حاجة تستناك)
/pause و /resume إيقاف/تشغيل الطابور
/backfill @قناة 20 معالجة آخر 20 رسالة من قناة (للتجربة)
/title رقم العنوان الجديد
/lessons اللي اتعلمه الـ Agent
/peers الـ agents التانية (زي instinct)

وكمان تقدر تبعتلي ملف مباشرة وهصنفه، أو تقولي مثلا:
«ضيف قناة @abc» • «ضيف قسم الأحياء» • «غيّر قسم ملف 12 للجامعة» • «ذكرني بكرة أراجع الملفات»
🔎 «ابحث عن...» • «لخصلي الفيديو ده <لينك>» • «دوّر في يوتيوب على...»
🤝 «instinct هو @username» ثم «اسأل instinct عن...»"""


def fmt_item(ctx, it: dict) -> str:
    e = ctx.esc
    conf = int((it.get("confidence") or 0) * 100)
    lines = [
        f"📥 <b>ملف جديد #{it['id']}</b>",
        f"📄 الأصلي: {e(it.get('orig_name') or '-')}",
        f"🗂 القسم: <b>{e(it.get('section') or 'غير محدد')}</b>",
        f"📘 المادة: {e(it.get('subject') or '-')}",
        f"✏️ الاسم النهائي: {e(it.get('final_name') or '-')}",
        f"🎯 الثقة: {conf}%",
    ]
    if it.get("reason"):
        lines.append(f"💬 {e(it['reason'])}")
    if it.get("source"):
        lines.append(f"🔗 المصدر: {e(it['source'])}")
    return "\n".join(lines)


async def ask_approval(ctx, item_id: int):
    it = ctx.db.item(item_id)
    i = item_id
    rows = []
    if it.get("section"):
        rows.append([Button.inline("✅ نشر", f"ok:{i}".encode()),
                     Button.inline("🗂 غيّر القسم", f"sec:{i}".encode())])
    else:
        rows.append([Button.inline("🗂 اختار القسم", f"sec:{i}".encode())])
    rows.append([Button.inline("❌ تجاهل", f"no:{i}".encode())])
    await ctx.notify(fmt_item(ctx, it) + "\n\nلتعديل العنوان: /title %d العنوان الجديد" % i, buttons=rows)


def _section_buttons(ctx, item_id: int):
    names = [s["name"] for s in ctx.db.q("SELECT name FROM sections ORDER BY name")]
    btns = [Button.inline(n, f"set:{item_id}:{idx}".encode()) for idx, n in enumerate(names)]
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
    rows.append([Button.inline("⬅️ رجوع", f"back:{item_id}".encode())])
    return rows, names


def _status_text(ctx) -> str:
    rows = ctx.db.q("SELECT status, COUNT(*) c FROM items GROUP BY status ORDER BY c DESC")
    chans = [r["ref"] for r in ctx.db.q("SELECT ref FROM channels ORDER BY ref")]
    k = ctx.llm.pool.status(ctx.llm.model)
    lines = [
        "🟢 شغال" if not ctx.paused() else "⏸ متوقف",
        f"🔑 مفاتيح Gemini: {k['ready']} جاهز من {k['total']}" + (f" ({k['dead']} معطل)" if k["dead"] else ""),
        f"🛡 وضع الموافقة: {'شغال' if ctx.approval_mode() else 'مقفول (نشر تلقائي من %d%%)' % int(ctx.threshold() * 100)}",
        f"📡 القنوات: {', '.join(chans) or 'مفيش'}",
        "",
    ]
    lines += [f"{r['status']}: {r['c']}" for r in rows] or ["لسه مفيش ملفات."]
    return "\n".join(lines)


def register(ctx, assistant):
    owner = ctx.s.owner_id
    bot = ctx.bot

    @bot.on(events.NewMessage(from_users=owner))
    async def _on_msg(event):
        text = (event.raw_text or "").strip()
        try:
            if text.startswith("/"):
                await _command(ctx, event, text)
                return
            # ملف أو رابط مبعوت مباشرة
            if event.message.document or pipeline.URL_RE.search(text):
                made = await pipeline.ingest_message(ctx, event.message, "manual", via="bot")
                if made:
                    await event.reply(f"📥 استلمت {len(made)} عنصر، بصنّفهم دلوقتي...", parse_mode=None)
                    return
            if not text:
                return
            async with bot.action(owner, "typing"):
                out = await assistant.reply(text)
            chunks = [out[i:i + 3900] for i in range(0, len(out), 3900)] or ["تمام."]
            await event.reply(chunks[0], parse_mode=None)
            for extra in chunks[1:]:
                await bot.send_message(owner, extra, parse_mode=None, link_preview=False)
        except AllKeysBusy:
            await event.reply("⏳ كل مفاتيح Gemini مشغولة دلوقتي. جرب كمان دقيقة.", parse_mode=None)
        except AllKeysDead:
            await event.reply("🛑 مفاتيح Gemini كلها مش صالحة. راجع GEMINI_API_KEYS.", parse_mode=None)
        except Exception as e:  # noqa: BLE001
            log.exception("handler error")
            await event.reply(f"⚠️ حصل خطأ: {e}", parse_mode=None)

    @bot.on(events.CallbackQuery)
    async def _on_cb(event):
        if event.sender_id != owner:
            await event.answer("غير مصرح", alert=True)
            return
        action, _, rest = event.data.decode().partition(":")
        try:
            if action == "ok":
                r = items.approve(ctx, int(rest))
                await event.answer("تمام ✅" if r["ok"] else r["error"], alert=not r["ok"])
                if r["ok"]:
                    await event.edit(fmt_item(ctx, ctx.db.item(int(rest))) + "\n\n✅ <b>اتوافق عليه، في الطابور</b>",
                                     parse_mode="html")
            elif action == "no":
                items.reject(ctx, int(rest))
                await event.answer("اتتجاهل")
                await event.edit(fmt_item(ctx, ctx.db.item(int(rest))) + "\n\n❌ <b>اتتجاهل</b>", parse_mode="html")
            elif action == "sec":
                rows, _ = _section_buttons(ctx, int(rest))
                await event.edit(buttons=rows)
            elif action == "back":
                it = ctx.db.item(int(rest))
                rows = [[Button.inline("✅ نشر", f"ok:{rest}".encode()),
                         Button.inline("🗂 غيّر القسم", f"sec:{rest}".encode())],
                        [Button.inline("❌ تجاهل", f"no:{rest}".encode())]]
                await event.edit(fmt_item(ctx, it), buttons=rows, parse_mode="html")
            elif action == "set":
                iid, idx = rest.split(":")
                _, names = _section_buttons(ctx, int(iid))
                items.set_section(ctx, int(iid), names[int(idx)])
                r = items.approve(ctx, int(iid))
                await event.answer("اتغير القسم واتوافق عليه ✅" if r["ok"] else r["error"], alert=not r["ok"])
                await event.edit(fmt_item(ctx, ctx.db.item(int(iid))) + "\n\n✅ <b>اتوافق عليه، في الطابور</b>",
                                 parse_mode="html")
        except Exception as e:  # noqa: BLE001
            log.exception("callback error")
            await event.answer(f"خطأ: {e}", alert=True)


async def _command(ctx, event, text: str):
    parts = text.split(maxsplit=2)
    cmd = parts[0].lower().split("@")[0]
    arg1 = parts[1] if len(parts) > 1 else ""
    reply = lambda t: event.reply(t, parse_mode=None)

    if cmd in ("/start", "/help"):
        await reply(HELP)
    elif cmd == "/status":
        await reply(_status_text(ctx))
    elif cmd == "/keys":
        k = ctx.llm.pool.status(ctx.llm.model)
        await reply(f"🔑 {k['ready']} جاهز من {k['total']} مفتاح، المعطل: {k['dead']}")
    elif cmd == "/report":
        days = int(arg1) if arg1.isdigit() else 1
        await reply(reports.build(ctx.db, days, int(ctx.cfg.get("gap_alert_days", 7))))
    elif cmd == "/queue":
        rows = ctx.db.q("SELECT id FROM items WHERE status='pending' ORDER BY id LIMIT 10")
        if not rows:
            await reply("مفيش حاجة مستنية موافقتك 👌")
        for r in rows:
            await ask_approval(ctx, r["id"])
    elif cmd == "/sections":
        rows = ctx.db.q("SELECT name, description FROM sections ORDER BY name")
        await reply("\n".join(f"• {r['name']}: {r['description']}" for r in rows) or "مفيش أقسام.")
    elif cmd == "/approval":
        on = arg1.lower() in ("on", "1", "شغل", "تشغيل")
        ctx.db.set("approval_mode", "1" if on else "0")
        await reply("🛡 وضع الموافقة شغال، كل حاجة هتستناك." if on else "⚡ وضع الموافقة اتقفل، النشر التلقائي للثقة العالية.")
    elif cmd == "/pause":
        ctx.db.set("paused", "1")
        await reply("⏸ الطابور اتوقف.")
    elif cmd == "/resume":
        ctx.db.set("paused", "0")
        await reply("▶️ الطابور اشتغل.")
    elif cmd == "/title":
        if len(parts) < 3 or not arg1.isdigit():
            await reply("الصيغة: /title رقم العنوان الجديد")
            return
        r = items.set_title(ctx, int(arg1), parts[2])
        await reply(f"✏️ الاسم النهائي: {r['final_name']}" if r["ok"] else r["error"])
    elif cmd == "/lessons":
        rows = ctx.db.q("SELECT id, topic, text, source FROM lessons WHERE kind='lesson' ORDER BY id DESC LIMIT 20")
        await reply("\n".join(f"{r['id']}. {r['text']} ({r['source']})" for r in reversed(rows)) or "لسه مفيش دروس.")
    elif cmd == "/peers":
        from . import peers
        lines = [f"• {n}: {'جاهز' if peers.is_ready(peers.conf(ctx, n)) else 'مش متظبط'}" for n in peers.names(ctx)]
        await reply("\n".join(lines) or "مفيش agents متسجلة. قولي مثلا: «instinct هو @username».")
    elif cmd == "/backfill":
        if not arg1:
            await reply("الصيغة: /backfill @قناة 20")
            return
        n = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 20
        ref = arg1 if not arg1.lstrip("-").isdigit() else int(arg1)
        msgs = [m async for m in ctx.user.iter_messages(ref, limit=min(n, 100))]
        total = 0
        for m in reversed(msgs):
            total += len(await pipeline.ingest_message(ctx, m, str(arg1)))
        await reply(f"📥 اتضاف {total} عنصر للطابور من آخر {len(msgs)} رسالة.")
    else:
        await reply("أمر مش معروف. اكتب /help")
