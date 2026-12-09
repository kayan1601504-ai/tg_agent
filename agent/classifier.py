import difflib
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from .pdf_utils import extract_text


class Classification(BaseModel):
    is_relevant: bool
    section: Optional[str] = None
    subject: Optional[str] = None
    title: Optional[str] = None
    grade: Optional[str] = None
    confidence: float = 0.0
    reason: str = ""


def _sections_block(db) -> str:
    lines = []
    for s in db.q("SELECT name, description FROM sections ORDER BY name"):
        subs = db.q(
            "SELECT DISTINCT subject FROM catalog WHERE section=? AND subject<>'' LIMIT 30",
            (s["name"],),
        )
        subj = "، ".join(x["subject"] for x in subs if x["subject"])
        line = f"- {s['name']}: {s['description']}"
        if subj:
            line += f" | مواد موجودة: {subj}"
        lines.append(line)
    return "\n".join(lines) or "(مفيش أقسام)"


def _examples_block(db) -> str:
    rows = db.q("SELECT * FROM corrections ORDER BY id DESC LIMIT 15")
    if not rows:
        return ""
    out = ["تصحيحات سابقة من صاحب البوت (اتعلم منها):"]
    for r in rows:
        out.append(
            f"- ملف '{r['orig_name']}' -> القسم الصح '{r['fixed_section']}', العنوان الصح '{r['fixed_title']}'"
        )
    return "\n".join(out)


def build_prompt(db, name, caption, excerpt) -> str:
    return f"""You classify educational files for a Telegram content bot (Arabic audience).
Decide if the file is educational/study material that fits one of the sections below.
Reply in the JSON schema requested. Rules:
- is_relevant=false for ads, promos, chit-chat, unrelated files.
- section MUST be exactly one of the section names below, or null if none fits.
- subject: the school/university subject (e.g. فيزياء). title: a clean, short, correct title in the
  file's own language, without channel names, @handles, links, emojis or years of upload noise.
- grade: class/level if clear, else null.
- confidence: 0..1, be honest; lower it if you are guessing.
- reason: one short Arabic sentence.

الأقسام:
{_sections_block(db)}

{_examples_block(db)}

اسم الملف الأصلي: {name}
نص الرسالة المصاحبة: {caption or '-'}
مقتطف من محتوى الملف:
{excerpt or '(مفيش نص مقروء)'}
"""


def find_similar(db, section, title, threshold=0.92):
    if not title:
        return None
    for r in db.q("SELECT id, title FROM catalog WHERE section=? LIMIT 2000", (section,)):
        if difflib.SequenceMatcher(None, (r["title"] or "").lower(), title.lower()).ratio() >= threshold:
            return r
    return None


async def classify(ctx, item: dict, path: Path) -> dict:
    excerpt = ""
    pdf_bytes = None
    if path.suffix.lower() == ".pdf":
        excerpt = extract_text(path)
        if len(excerpt) < 100 and path.stat().st_size <= 10 * 1024 * 1024:
            pdf_bytes = path.read_bytes()  # سكان: Gemini يقراه كصور
    prompt = build_prompt(ctx.db, item.get("orig_name"), item.get("caption"), excerpt)
    out = await ctx.llm.structured(prompt, Classification, pdf_bytes)
    names = {s["name"] for s in ctx.db.q("SELECT name FROM sections")}
    if out.get("section") not in names:
        out["section"] = None
        out["confidence"] = min(float(out.get("confidence") or 0), 0.3)
    out["confidence"] = max(0.0, min(1.0, float(out.get("confidence") or 0)))
    return out
