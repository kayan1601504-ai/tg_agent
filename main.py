import asyncio
import logging

from telethon import TelegramClient
from telethon.sessions import StringSession

from agent import config, learning, pipeline, ui
from agent.assistant import Assistant
from agent.context import Ctx
from agent.db import DB
from agent.llm import LLM
from agent.tools import build_tools

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("main")


def seed(db: DB, cfg: dict):
    """أول تشغيل بس: بيملا الأقسام والقنوات من config.json. بعد كده بتتعدل بالكلام."""
    if not db.q("SELECT 1 FROM sections LIMIT 1"):
        for s in cfg.get("sections", []):
            db.x("INSERT OR IGNORE INTO sections(name, description) VALUES(?,?)",
                 (s["name"], s.get("description", "")))
    if not db.q("SELECT 1 FROM channels LIMIT 1"):
        for c in cfg.get("channels", []):
            if "channel_one" in c or "channel_two" in c:
                continue  # أمثلة مش حقيقية
            db.x("INSERT OR IGNORE INTO channels(ref) VALUES(?)", (pipeline.norm_channel(c),))


async def main():
    s = config.load()
    db = DB(s.data_dir / "agent.db")
    seed(db, s.cfg)

    user = TelegramClient(StringSession(s.session), s.api_id, s.api_hash)
    await user.connect()
    if not await user.is_user_authorized():
        raise SystemExit("SESSION_STRING مش صالح. شغّل gen_session.py تاني.")

    bot = TelegramClient(str(s.data_dir / "control_bot"), s.api_id, s.api_hash)
    await bot.start(bot_token=s.bot_token)

    llm = LLM(s.gemini_keys, s.model, s.fallback_model or None, on_event=db.log_event)
    log.info("Gemini keys: %d", len(s.gemini_keys))
    ctx = Ctx(s, db, user, bot, llm)
    ctx.loop = asyncio.get_running_loop()
    ctx.ask_approval = ui.ask_approval
    assistant = Assistant(ctx, build_tools(ctx))

    pipeline.register_user_handlers(ctx)
    ui.register(ctx, assistant)

    try:
        await ctx.notify("🟢 الـ Agent شغل. اكتب /help.")
    except Exception:
        log.warning("ابعت /start لبوت التحكم الأول عشان يقدر يكلمك.")

    await asyncio.gather(
        user.run_until_disconnected(),
        bot.run_until_disconnected(),
        pipeline.worker(ctx),
        pipeline.scheduler(ctx),
        learning.reflector(ctx),
    )


if __name__ == "__main__":
    asyncio.run(main())
