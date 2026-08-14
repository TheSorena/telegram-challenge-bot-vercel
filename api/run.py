"""
Vercel Serverless Function - Telegram Challenge Bot (Cron Poller)

Vercel cron every minute calls /api/run. Each run:
  1. Connects to Telegram (Telethon + StringSession)
  2. Reads control commands from Saved Messages since last STATE marker
  3. Executes them (آماده / کلمه / لغو / وضعیت / تست / پینگ)
  4. If armed: checks the channel for a new "word" message -> sends to target
  5. If scheduled send is due -> sends the word
  6. Writes a new STATE marker so commands are processed exactly once
"""
import os
import re
import json
import time
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from http.server import BaseHTTPRequestHandler

from telethon import TelegramClient
from telethon.sessions import StringSession

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("vercel-bot")

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
SESSION_STRING = os.environ["SESSION_STRING"]
CHAT_ID = int(os.environ["CHAT_ID"])
TARGET_PM_ID = int(os.environ["TARGET_PM_ID"])

TEHRAN = ZoneInfo("Asia/Tehran")
STATE_PREFIX = "STATE:"
REPLY_PREFIXES = ("✅", "❌", "⏰", "🏓", "⚠️", "وضعیت:")

SKIP_KEYWORDS = [
    "چالش", "ساعت", "جایزه", "برنده", "عضو", "فوروارد", "لینک",
    "t.me", "http", "@", "📣", "🔴", "💬", "🗣", "کلمه",
    "فرستاد", "پیویم", "پیوی", "حتماً", "سلام",
]


def parse_state(text):
    state = {"armed": False, "last_cid": 0, "word": None, "target": None}
    if not text or not text.startswith(STATE_PREFIX):
        return state
    try:
        data = text[len(STATE_PREFIX):].strip()
        for part in data.split("|"):
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            if k == "a":
                state["armed"] = v == "1"
            elif k == "cid":
                state["last_cid"] = int(v or 0)
            elif k == "w":
                state["word"] = v or None
            elif k == "t":
                state["target"] = v or None
    except Exception as e:
        log.error("state parse error: %s", e)
    return state


def make_state(state):
    return (
        f"{STATE_PREFIX} a={'1' if state['armed'] else '0'}"
        f"|cid={state['last_cid']}"
        f"|w={state['word'] or ''}"
        f"|t={state['target'] or ''}"
    )


async def run_bot():
    result = {"status": "ok", "log": []}
    client = TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return {"status": "error", "log": ["SESSION_STRING invalid"]}

        me = await client.get_me()
        result["log"].append(f"online as @{me.username} (id={me.id})")

        await client.get_dialogs(limit=200)  # populate entity cache

        # ---------- read control history + state ----------
        msgs = await client.get_messages("me", limit=100)
        state = {"armed": False, "last_cid": 0, "word": None, "target": None}
        marker_date = None
        commands = []
        for m in msgs:  # newest first
            text = (m.message or "").strip()
            if text.startswith(STATE_PREFIX):
                state = parse_state(text)
                marker_date = m.date
                break
            if text and not text.startswith(REPLY_PREFIXES):
                commands.append((m.id, text, m.date))
        commands.reverse()  # oldest first

        # overlap guard: skip if a run happened < 30s ago
        if marker_date:
            age = (datetime.now(timezone.utc) - marker_date).total_seconds()
            if age < 30:
                return {"status": "skip", "log": ["recent run detected, skipping"]}

        replies = []

        # ---------- process commands ----------
        for mid, text, cdate in commands:
            if text == "آماده":
                recent = await client.get_messages(CHAT_ID, limit=50)
                last_before = 0
                for cm in recent:  # newest first
                    if cm.date <= cdate:
                        last_before = cm.id
                        break
                state["armed"] = True
                state["last_cid"] = last_before
                replies.append("✅ ربات مسلح شد.")
                result["log"].append(f"armed (last_cid={last_before})")

            elif re.match(r"^کلمه\s+", text):
                m = re.match(r"^کلمه\s+(.+?)\s+(\d{1,2})[:.](\d{1,2})$", text)
                if not m:
                    replies.append("⚠️ فرمت: کلمه <کلمه> <HH:MM>")
                    continue
                word = m.group(1).strip()
                h, mi = int(m.group(2)), int(m.group(3))
                now_teh = datetime.now(TEHRAN)
                target = now_teh.replace(hour=h, minute=mi, second=0, microsecond=0)
                if target <= now_teh:
                    target += timedelta(days=1)
                state["armed"] = False
                state["word"] = word
                state["target"] = target.isoformat()
                replies.append(
                    f"⏰ برنامه‌ریزی شد: «{word}» در {target.strftime('%H:%M:%S')} (تهران)"
                )
                result["log"].append(f"scheduled '{word}' at {target.isoformat()}")

            elif text == "لغو":
                state = {"armed": False, "last_cid": 0, "word": None, "target": None}
                replies.append("❌ لغو شد.")

            elif text == "وضعیت":
                lines = [f"مسلح: {'بله ✅' if state['armed'] else 'خیر'}"]
                if state["target"]:
                    t = datetime.fromisoformat(state["target"])
                    lines.append(f"زمان‌بندی: «{state['word']}» در {t.strftime('%H:%M:%S')}")
                else:
                    lines.append("زمان‌بندی: ندارد")
                replies.append("وضعیت:\n" + "\n".join(lines))

            elif text == "پینگ":
                t0 = time.monotonic()
                await client.send_message("me", "🏓 ...")
                t1 = time.monotonic()
                replies.append(f"🏓 پونگ! تاخیر: {round((t1 - t0) * 1000, 1)}ms")

            elif text.startswith("تست"):
                parts = text.split()
                tid = int(parts[1]) if len(parts) > 1 else TARGET_PM_ID
                try:
                    ent = await client.get_entity(tid)
                    name = getattr(ent, "first_name", "?")
                    uname = getattr(ent, "username", "?")
                    replies.append(f"✅ شناسایی شد: {name} (@{uname}) id={ent.id}")
                except Exception as e:
                    replies.append(f"❌ شناسایی نشد: {e}")

        # ---------- execute: armed relay (Pattern A) ----------
        if state["armed"]:
            new_msgs = await client.get_messages(
                CHAT_ID, limit=20, min_id=state["last_cid"]
            )
            found = None
            for cm in reversed(new_msgs):  # oldest first
                text = (cm.message or "").strip()
                if not text or len(text) > 100:
                    continue
                if any(kw in text for kw in SKIP_KEYWORDS):
                    continue
                found = (cm.id, text)
                break
            if found:
                mid, word = found
                state["armed"] = False
                state["last_cid"] = mid
                await client.send_message(TARGET_PM_ID, word)
                replies.append(f"✅ ارسال شد (مسلح): «{word}»")
                result["log"].append(f"relayed word: {word}")

        # ---------- execute: scheduled send (Pattern B) ----------
        if state["target"]:
            target = datetime.fromisoformat(state["target"])
            if datetime.now(TEHRAN) >= target:
                word = state["word"] or ""
                state["word"] = None
                state["target"] = None
                await client.send_message(TARGET_PM_ID, word)
                replies.append(f"✅ ارسال راس ساعت: «{word}»")
                result["log"].append(f"scheduled sent: {word}")

        # ---------- write new STATE marker + replies ----------
        for r in replies:
            await client.send_message("me", r)
            result["log"].append(r)

        await client.send_message("me", make_state(state))
        result["log"].append("state saved")

        await client.disconnect()
        return result
    except Exception as e:
        log.error("run error: %s", e)
        result["status"] = "error"
        result["log"].append(f"ERROR: {e}")
        try:
            await client.disconnect()
        except Exception:
            pass
        return result


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            result = asyncio.run(run_bot())
        except Exception as e:
            result = {"status": "error", "log": [f"handler error: {e}"]}
        body = json.dumps(result, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET