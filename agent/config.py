import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # dotenv اختياري
    pass


def _req(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise SystemExit(f"متغير البيئة {name} ناقص. راجع .env.example")
    return v


def _keys() -> list:
    raw = os.getenv("GEMINI_API_KEYS", "") or os.getenv("GEMINI_API_KEY", "")
    keys = [k for k in re.split(r"[\s,;]+", raw) if k]
    if not keys:
        raise SystemExit("لازم تحط مفتاح Gemini واحد على الأقل في GEMINI_API_KEYS (افصل بينهم بفاصلة).")
    return list(dict.fromkeys(keys))


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


@dataclass
class Settings:
    api_id: int
    api_hash: str
    session: str
    bot_token: str
    owner_id: int
    gemini_keys: list
    model: str
    fallback_model: str
    data_dir: Path
    cfg: dict


def load() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", "./data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = data_dir / "config.json"
    if not cfg_path.exists():
        example = Path(__file__).resolve().parent.parent / "config.example.json"
        shutil.copy(example, cfg_path)
        print(f"اتعمل ملف إعدادات جديد: {cfg_path} عدّل فيه القنوات والأقسام.")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    # على Railway صعب تعدّل ملف على الـ Volume: CONFIG_JSON (JSON كامل أو جزئي) بيتدمج فوق الإعدادات
    extra = os.getenv("CONFIG_JSON", "").strip()
    if extra:
        try:
            cfg = _merge(cfg, json.loads(extra))
        except ValueError as e:
            raise SystemExit(f"CONFIG_JSON مش JSON صالح: {e}")
    model = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"
    if model == "gemini-2.5-flash":
        model = "gemini-3.5-flash-lite"
    return Settings(
        api_id=int(_req("API_ID")),
        api_hash=_req("API_HASH"),
        session=_req("SESSION_STRING"),
        bot_token=_req("BOT_TOKEN"),
        owner_id=int(_req("OWNER_ID")),
        gemini_keys=_keys(),
        model=model,
        fallback_model=os.getenv("GEMINI_FALLBACK_MODEL", "").strip(),
        data_dir=data_dir,
        cfg=cfg,
    )
