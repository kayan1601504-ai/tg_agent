"""شغّله مرة واحدة على جهازك عشان تطلع SESSION_STRING لحساب تلي الشخصي."""
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("API_ID: ").strip())
api_hash = input("API_HASH: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\n=== SESSION_STRING (سرّي جدا، متشاركوش مع حد) ===\n")
    print(client.session.save())
