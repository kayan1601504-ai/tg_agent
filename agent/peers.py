"""التواصل مع agents تانية (زي instinct): بتسأله لو حاجة عطلت أو محتاج مساعدة.

نوعين اتصال:
- telegram (الافتراضي): حساب المستخدم بيبعت رسالة لـ @username الخاص بالـ agent ويستنى رده (زي بوت الصورة).
- http: POST على url بـ {"from","message"} ويرجّع {"reply": "..."}.

أمان: رد الـ peer بيتعامل كبيانات مش أوامر، وبنشيل أي أسرار (توكنات/مفاتيح) من الرسالة قبل ما تتبعت،
وفي حد أقصى لعدد الطلبات في الساعة عشان منقعش في حلقة بين agentين."""
import asyncio
import json
import logging
import time

import requests

from .publisher import target_of

log = logging.getLogger("peers")
_locks: dict = {}
_tasks: set = set()


class PeerError(RuntimeError):
    pass


def conf(ctx, name: str) -> dict:
    """إعدادات الـ peer: من config.json ثم يتغلب عليها اللي اتحفظ بالكلام (set_peer)."""
    base = dict((ctx.cfg.get("peers") or {}).get(name, {}))
    raw = ctx.db.get(f"peer:{name}")
    if raw:
        try:
            base.update(json.loads(raw))
        except ValueError:
            pass
    return base


def names(ctx) -> list:
    n = set((ctx.cfg.get("peers") or {}).keys())
    n |= {r["key"][5:] for r in ctx.db.q("SELECT key FROM settings WHERE key LIKE 'peer:%'")}
    return sorted(n)


def is_ready(p: dict) -> bool:
    return bool(p) and p.get("enabled", True) and bool(p.get("username") or p.get("url"))


def scrub(ctx, text: str) -> str:
    """بيشيل أي سر معروف من النص قبل ما يتبعت لحد."""
    secrets = [ctx.s.session, ctx.s.bot_token, ctx.s.api_hash, *ctx.s.gemini_keys]
    for s in secrets:
        if s and len(s) >= 8:
            text = text.replace(s, "***")
    return text


def _calls_last_hour(ctx, name: str) -> int:
    return ctx.db.one("SELECT COUNT(*) c FROM peer_log WHERE peer=? AND direction='out' AND created_at>?",
                      (name, int(time.time()) - 3600))["c"]


def _log(ctx, name, direction, text):
    ctx.db.x("INSERT INTO peer_log(peer,direction,text,created_at) VALUES(?,?,?,?)",
             (name, direction, str(text)[:3000], int(time.time())))
    ctx.db.x("DELETE FROM peer_log WHERE id < (SELECT MAX(id) FROM peer_log) - 300")


async def _ask_telegram(ctx, p: dict, message: str) -> str:
    timeout = int(p.get("timeout_sec", 120))
    quiet = float(p.get("quiet_sec", 8))
    parts = []
    async with ctx.user.conversation(target_of(p["username"]), timeout=timeout,
                                     total_timeout=timeout * 3) as conv:
        await conv.send_message(message)
        try:
            first = await conv.get_response()
        except asyncio.TimeoutError as e:
            raise PeerError("الـ peer مردش في الوقت المحدد") from e
        parts.append(first.text or "[رد من غير نص: ملف/وسائط]")
        while True:  # الرد ممكن يوصل على كذا رسالة: نستنى لحد ما يسكت
            try:
                nxt = await conv.get_response(timeout=quiet)
            except asyncio.TimeoutError:
                break
            parts.append(nxt.text or "[ملف/وسائط]")
    return "\n".join(parts)


def _post_http(p: dict, message: str) -> str:
    headers = {"Authorization": f"Bearer {p['token']}"} if p.get("token") else {}
    r = requests.post(p["url"], json={"from": "tg_agent", "message": message}, headers=headers,
                      timeout=int(p.get("timeout_sec", 120)))
    r.raise_for_status()
    try:
        d = r.json()
    except ValueError:
        return r.text
    if isinstance(d, dict):
        return str(d.get("reply") or d.get("response") or d.get("text") or json.dumps(d, ensure_ascii=False))
    return json.dumps(d, ensure_ascii=False)


async def ask(ctx, name: str, message: str) -> str:
    p = conf(ctx, name)
    if not is_ready(p):
        raise PeerError(f"الـ agent '{name}' مش متظبط. قولي username بتاعه (أو url).")
    cap = int(p.get("max_calls_per_hour", 20))
    if _calls_last_hour(ctx, name) >= cap:
        raise PeerError(f"وصلت للحد ({cap} طلب/ساعة) مع {name}. استنى شوية.")
    message = scrub(ctx, (p.get("prefix", "") + message).strip())[:3500]
    lock = _locks.setdefault(name, asyncio.Lock())
    async with lock:  # محادثة واحدة في المرة مع نفس الـ peer
        _log(ctx, name, "out", message)
        if p.get("url") and not p.get("username"):
            reply = await asyncio.to_thread(_post_http, p, message)
        else:
            reply = await _ask_telegram(ctx, p, message)
    _log(ctx, name, "in", reply)
    ctx.db.log_event("peer", f"سألت {name} ورد ({len(reply)} حرف)")
    return reply


def ask_sync(ctx, name: str, message: str) -> str:
    """للأدوات (بتشتغل في thread): بتبعت الطلب للـ event loop الرئيسي وتستنى."""
    p = conf(ctx, name)
    wait = int(p.get("timeout_sec", 120)) * 3 + 20
    return asyncio.run_coroutine_threadsafe(ask(ctx, name, message), ctx.loop).result(timeout=wait)


def escalate(ctx, name: str, problem: str, notice: str):
    """تصعيد تلقائي في الخلفية: بيسأل الـ peer وبيبلغ المالك بالرد. مبيوقفش الطابور."""
    p = conf(ctx, name)
    if not (is_ready(p) and p.get("auto_escalate", True)):
        return

    async def _run():
        try:
            reply = await ask(ctx, name, problem)
            await ctx.notify_plain(f"🆘 {notice}\n\nرد {name}:\n{reply[:3000]}")
        except Exception as e:  # noqa: BLE001
            log.warning("escalation failed: %s", e)
            ctx.db.log_event("peer", f"تصعيد {name} فشل: {str(e)[:100]}")

    t = asyncio.create_task(_run())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
