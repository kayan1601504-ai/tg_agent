import asyncio
from pathlib import Path

from .naming import SafeDict


def target_of(v):
    s = str(v).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return s


async def add_cover(ctx, path: Path) -> Path:
    """بيبعت الملف لبوت الصورة ويستنى الملف الراجع (بالصورة)."""
    ib = ctx.cfg["image_bot"]
    timeout = int(ib.get("timeout_sec", 180))
    async with ctx.user.conversation(
        target_of(ib["username"]), timeout=timeout, total_timeout=timeout * 2
    ) as conv:
        for cmd in ib.get("pre_commands", []):
            await conv.send_message(cmd)
            await asyncio.sleep(1.5)
        await conv.send_file(str(path), caption=ib.get("send_caption") or None, force_document=True)
        while True:
            try:
                resp = await conv.get_response()
            except asyncio.TimeoutError:
                raise RuntimeError("بوت الصورة مردش في الوقت المحدد")
            if resp.document:
                out = path.parent / f"cover_{path.name}"
                got = await resp.download_media(file=str(out))
                if not got:
                    raise RuntimeError("معرفتش أنزل الملف الراجع من بوت الصورة")
                return Path(got)
            # رسائل نصية (جاري المعالجة...) نكمل ننتظر


async def send(ctx, it: dict, path: Path):
    pub = ctx.cfg.get("publisher", {})
    target = target_of(pub.get("section_targets", {}).get(it["section"]) or pub.get("default_target", "me"))
    caption = pub.get("caption_template", "").format_map(
        SafeDict(section=it.get("section") or "", title=it.get("title") or "", subject=it.get("subject") or "")
    )
    await ctx.user.send_file(
        target, str(path), caption=caption or None, force_document=True, parse_mode=None
    )
