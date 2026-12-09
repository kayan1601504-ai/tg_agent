import html
from pathlib import Path


class Ctx:
    """حاوية مشتركة: الإعدادات + القاعدة + عميل المستخدم + بوت التحكم + Gemini."""

    def __init__(self, settings, db, user, bot, llm):
        self.s = settings
        self.cfg = settings.cfg
        self.db = db
        self.user = user
        self.bot = bot
        self.llm = llm
        self.downloads = Path(settings.data_dir) / "downloads"
        self.downloads.mkdir(parents=True, exist_ok=True)
        self.ask_approval = None  # بيتحط من main.py
        self.loop = None          # الـ event loop الرئيسي (للأدوات اللي بتشتغل في threads)

    # حالة قابلة للتعديل بالكلام (بتتخزن في القاعدة وتغلب الـ config)
    def approval_mode(self) -> bool:
        default = "1" if self.cfg.get("approval_mode", True) else "0"
        return self.db.get("approval_mode", default) == "1"

    def threshold(self) -> float:
        return float(self.db.get("threshold", self.cfg.get("auto_publish_threshold", 0.9)))

    def paused(self) -> bool:
        return self.db.get("paused", "0") == "1"

    async def notify(self, text: str, buttons=None):
        """text لازم يكون HTML صالح."""
        return await self.bot.send_message(
            self.s.owner_id, text, buttons=buttons, parse_mode="html", link_preview=False
        )

    async def notify_plain(self, text: str):
        for i in range(0, len(text), 3900):
            await self.bot.send_message(
                self.s.owner_id, text[i:i + 3900], parse_mode=None, link_preview=False
            )

    @staticmethod
    def esc(s) -> str:
        return html.escape(str(s if s is not None else ""))
