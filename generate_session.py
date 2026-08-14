"""
Telegram Session String Generator
Run locally (NOT on Vercel). One-time use.

Usage:
    pip install telethon
    python generate_session.py
"""
import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession


async def main():
    api_id = input("Enter API_ID: ").strip()
    api_hash = input("Enter API_HASH: ").strip()

    async with TelegramClient(StringSession(), int(api_id), api_hash) as client:
        me = await client.get_me()
        print("\n" + "=" * 60)
        print("Login OK! Logged in as: @", me.username)
        print("=" * 60)
        print("\nYour SESSION_STRING (paste this in Vercel env):\n")
        print(client.session.save())
        print("\n" + "=" * 60)
        print("Keep this secret! Do NOT share it publicly.")


if __name__ == "__main__":
    asyncio.run(main())
