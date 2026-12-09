"""استيراد المحتوى الموجود فعلا في بوتك عشان الـ Agent يعرفه ويتجنب التكرار.
الاستخدام:  python import_catalog.py catalog.csv
الملف أعمدته: section,subject,title  (بترميز UTF-8)"""
import csv
import os
import sys
from pathlib import Path

from agent.db import DB

data_dir = Path(os.getenv("DATA_DIR", "./data"))
data_dir.mkdir(parents=True, exist_ok=True)
db = DB(data_dir / "agent.db")

path = sys.argv[1] if len(sys.argv) > 1 else "catalog.csv"
n = 0
with open(path, encoding="utf-8-sig", newline="") as f:
    for row in csv.DictReader(f):
        sec = (row.get("section") or "").strip()
        if not sec:
            continue
        db.x("INSERT OR IGNORE INTO sections(name, description) VALUES(?, '')", (sec,))
        db.add_catalog(sec, (row.get("subject") or "").strip(), (row.get("title") or "").strip())
        n += 1
print(f"تم استيراد {n} صف.")
