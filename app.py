"""
RGX FREE FIRE LIKES BOT
Python 3.10+ | python-telegram-bot | HTTPX | SQLite

Configure only BOT_TOKEN and ADMIN_ID below.
The third-party API key is preconfigured as requested; rotate it if exposed.
"""
import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, MessageHandler,
    ContextTypes, filters,
)

# ======================== CONFIGURATION ========================
BOT_TOKEN = "9165081483:AAER2_nzGjtdfx5FAblrIGCXDdtLEAJNJyU"
ADMIN_ID = 8139116763  # Replace with your numeric Telegram ID

API_URL = "https://apijejn-jsjs.vercel.app/like"
API_METHOD = "GET"
API_KEY = "VIJAY11"
API_TIMEOUT = 20.0
DB_PATH = "rgx_likes_bot.sqlite3"

REGIONS = ["IND", "BD", "PK", "BR", "ID", "SG", "TH", "TW", "VN", "ME", "US", "EU"]
# ===============================================================

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("RGX")

USER_STATES: dict[int, dict[str, Any]] = {}
IN_FLIGHT: set[int] = set()
DB_LOCK = asyncio.Lock()
API_HEALTH = "Not checked"


def db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT,
            joined_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL, uid TEXT NOT NULL, region TEXT NOT NULL,
            player_name TEXT, before_likes TEXT, after_likes TEXT,
            likes_sent TEXT, status TEXT NOT NULL, api_status TEXT,
            response_json TEXT, created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        )""")
        con.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('maintenance','0')")


def now_text():
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def maintenance_enabled():
    with db() as con:
        row = con.execute("SELECT value FROM settings WHERE key='maintenance'").fetchone()
        return bool(row and row["value"] == "1")


def set_maintenance(enabled: bool):
    with db() as con:
        con.execute(
            "INSERT INTO settings(key,value) VALUES('maintenance',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("1" if enabled else "0",),
        )


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


def safe(value: Any, default="Not available") -> str:
    if value is None or value == "":
        return default
    return str(value)[:200]


def find_value(data: Any, keys: list[str]):
    """Find a named field in nested JSON objects without assuming one schema."""
    wanted = {k.lower().replace("_", "").replace("-", "") for k in keys}
    if isinstance(data, dict):
        for k, v in data.items():
            norm = str(k).lower().replace("_", "").replace("-", "")
            if norm in wanted and not isinstance(v, (dict, list)):
                return v
        for v in data.values():
            found = find_value(v, keys)
            if found is not None:
                return found
    elif isinstance(data, list):
        for item in data:
            found = find_value(item, keys)
            if found is not None:
                return found
    return None


def response_success(data: Any) -> bool:
    """Only accept explicit success indicators; HTTP 200 alone is not success."""
    status = find_value(data, ["status", "success", "result", "message"])
    if isinstance(status, bool):
        return status
    if isinstance(status, (int, float)):
        return status == 1
    if isinstance(status, str):
        s = status.strip().lower()
        if s in {"success", "successful", "ok", "true", "1", "done"}:
            return True
        if s in {"failed", "failure", "error", "false", "0", "invalid"}:
            return False
    # Some APIs expose a numeric likes-given field. Its presence is not
    # sufficient by itself to prove success, so do not infer success here.
    return False


def normalize_response(data: Any) -> dict[str, Any]:
    return {
        "player_name": find_value(data, [
            "PlayerNickname", "player_name", "nickname", "name"
        ]),
        "before": find_value(data, [
            "LikesbeforeCommand", "before_likes", "likes_before", "before"
        ]),
        "after": find_value(data, [
            "LikesafterCommand", "after_likes", "likes_after", "after"
        ]),
        "sent": find_value(data, [
            "LikesGivenByAPI", "likes_sent", "likes_given", "sent"
        ]),
        "region": find_value(data, ["Region", "region"]),
        "uid": find_value(data, ["UID", "uid", "player_uid"]),
        "status": find_value(data, ["status", "success", "result"]),
    }


async def call_likes_api(uid: str, region: str) -> tuple[bool, dict[str, Any], int | None, str | None]:
    global API_HEALTH
    params = {"uid": uid, "region": region, "key": API_KEY}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(API_TIMEOUT)) as client:
            response = await client.get(API_URL, params=params)
            http_code = response.status_code
            try:
                payload = response.json()
            except ValueError:
                payload = {"raw_response": response.text[:1500]}
            API_HEALTH = f"HTTP {http_code} · {now_text()}"
            if not isinstance(payload, (dict, list)):
                payload = {"response": payload}
            ok = response.is_success and response_success(payload)
            return ok, payload, http_code, None
    except httpx.TimeoutException:
        API_HEALTH = "Timeout"
        return False, {}, None, "API request timed out."
    except httpx.HTTPError as exc:
        API_HEALTH = "Connection error"
        log.exception("API request failed")
        return False, {}, None, f"API connection error: {type(exc).__name__}"
    except Exception as exc:
        API_HEALTH = "Unexpected error"
        log.exception("Unexpected API error")
        return False, {}, None, f"Unexpected error: {type(exc).__name__}"


async def add_user(update: Update):
    u = update.effective_user
    if not u:
        return
    async with DB_LOCK:
        with db() as con:
            con.execute(
                """INSERT INTO users(user_id,username,first_name,joined_at)
                   VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                   username=excluded.username, first_name=excluded.first_name""",
                (u.id, u.username or "", u.first_name or "", now_text()),
            )


def main_keyboard(user_id: int):
    rows = [
        [InlineKeyboardButton("❤️ Send Likes", callback_data="send"),
         InlineKeyboardButton("👤 My Profile", callback_data="profile")],
        [InlineKeyboardButton("📜 Request History", callback_data="history"),
         InlineKeyboardButton("🌍 Available Regions", callback_data="regions")],
        [InlineKeyboardButton("📊 Bot Statistics", callback_data="stats"),
         InlineKeyboardButton("❓ How To Use", callback_data="how")],
        [InlineKeyboardButton("🛟 Support", callback_data="support")],
    ]
    if is_admin(user_id):
        rows.append([InlineKeyboardButton("🛡 Admin Panel", callback_data="admin")])
    return InlineKeyboardMarkup(rows)


def back_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back to Menu", callback_data="home")]])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await add_user(update)
    user = update.effective_user
    msg = (
        "⚡ <b>RGX FREE FIRE LIKES BOT</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Welcome, <b>{safe(user.first_name, 'Player')}</b>!\n\n"
        "🎮 Send a Free Fire UID and region to request likes.\n"
        "📡 Results are shown only when the API explicitly confirms success.\n\n"
        "🟢 <b>Status:</b> Online\n"
        "🔷 <b>Version:</b> 1.0.0\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Select an option below:"
    )
    await update.message.reply_text(msg, parse_mode=ParseMode.HTML,
                                    reply_markup=main_keyboard(user.id))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Use /start to open the menu.\n"
        "/cancel - Cancel the current UID entry.\n"
        "Admins: /admin opens the admin panel.",
        reply_markup=back_keyboard(),
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    USER_STATES.pop(update.effective_user.id, None)
    await update.message.reply_text("Entry cancelled.", reply_markup=main_keyboard(update.effective_user.id))


async def show_home(query, user_id):
    await query.edit_message_text(
        "⚡ <b>RGX FREE FIRE LIKES BOT</b>\n━━━━━━━━━━━━━━━━━━\nChoose an option:",
        parse_mode=ParseMode.HTML, reply_markup=main_keyboard(user_id)
    )


async def begin_send(query, user_id):
    if maintenance_enabled() and not is_admin(user_id):
        await query.edit_message_text("🛠 <b>Maintenance Mode</b>\nPlease try again later.", parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
        return
    USER_STATES[user_id] = {"step": "region"}
    rows = [[InlineKeyboardButton(r, callback_data=f"region:{r}") for r in REGIONS[i:i+3]]
            for i in range(0, len(REGIONS), 3)]
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="home")])
    await query.edit_message_text(
        "🌍 <b>Select Player Region</b>\n\nChoose the region linked to the player's account:",
        parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
    )


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid_user = q.from_user.id
    data = q.data or ""

    if data == "home":
        USER_STATES.pop(uid_user, None)
        await show_home(q, uid_user)
    elif data == "send":
        await begin_send(q, uid_user)
    elif data.startswith("region:"):
        region = data.split(":", 1)[1]
        if region not in REGIONS:
            await q.edit_message_text("Invalid region.", reply_markup=back_keyboard())
            return
        USER_STATES[uid_user] = {"step": "uid", "region": region}
        await q.edit_message_text(
            f"🌍 Region selected: <b>{region}</b>\n\n"
            "✍️ Now send the player's numeric Free Fire UID.\n"
            "Use /cancel to stop.",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard()
        )
    elif data == "confirm":
        state = USER_STATES.get(uid_user, {})
        if state.get("step") != "confirm":
            await q.edit_message_text("Session expired. Start again.", reply_markup=back_keyboard())
            return
        uid = state["uid"]
        region = state["region"]
        if uid_user in IN_FLIGHT:
            await q.edit_message_text("⏳ Your request is already processing.", reply_markup=back_keyboard())
            return
        IN_FLIGHT.add(uid_user)
        state["step"] = "processing"
        await q.edit_message_text(
            "⏳ <b>Request Processing</b>\n\nChecking API response. Please wait...",
            parse_mode=ParseMode.HTML
        )
        try:
            ok, payload, http_code, error = await call_likes_api(uid, region)
            result = normalize_response(payload)
            status = "SUCCESS" if ok else "FAILED"
            with db() as con:
                con.execute(
                    """INSERT INTO requests(user_id,uid,region,player_name,before_likes,
                       after_likes,likes_sent,status,api_status,response_json,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (uid_user, uid, region, safe(result["player_name"], ""),
                     safe(result["before"], ""), safe(result["after"], ""),
                     safe(result["sent"], ""), status, str(http_code or error or ""),
                     json.dumps(payload, ensure_ascii=False)[:8000], now_text())
                )
            if ok:
                text = (
                    "✅ <b>LIKES REQUEST SUCCESSFUL</b>\n━━━━━━━━━━━━━━━━━━\n"
                    f"👤 Player: <b>{safe(result['player_name'])}</b>\n"
                    f"🆔 UID: <code>{uid}</code>\n"
                    f"🌍 Region: <b>{region}</b>\n"
                    f"❤️ Before Likes: <b>{safe(result['before'])}</b>\n"
                    f"💙 After Likes: <b>{safe(result['after'])}</b>\n"
                    f"🚀 Actual Likes Sent: <b>{safe(result['sent'])}</b>\n"
                    "━━━━━━━━━━━━━━━━━━\n🟢 Status: <b>SUCCESS</b>"
                )
            else:
                detail = error or safe(find_value(payload, ["message", "error", "reason"]), "API did not return an explicit success status.")
                text = (
                    "❌ <b>LIKES REQUEST FAILED / UNCONFIRMED</b>\n━━━━━━━━━━━━━━━━━━\n"
                    f"🆔 UID: <code>{uid}</code>\n🌍 Region: <b>{region}</b>\n"
                    f"📡 HTTP: <b>{safe(http_code)}</b>\n"
                    f"⚠️ Details: {safe(detail)}\n\n"
                    "No likes are reported as sent because the API did not explicitly confirm success."
                )
            await q.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
        finally:
            IN_FLIGHT.discard(uid_user)
            USER_STATES.pop(uid_user, None)
    elif data == "profile":
        with db() as con:
            total = con.execute("SELECT COUNT(*) n FROM requests WHERE user_id=?", (uid_user,)).fetchone()["n"]
            success = con.execute("SELECT COUNT(*) n FROM requests WHERE user_id=? AND status='SUCCESS'", (uid_user,)).fetchone()["n"]
        await q.edit_message_text(
            f"👤 <b>My Profile</b>\n\n🆔 Telegram ID: <code>{uid_user}</code>\n"
            f"📨 Total Requests: <b>{total}</b>\n✅ Successful: <b>{success}</b>\n"
            f"❌ Failed: <b>{total-success}</b>",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard()
        )
    elif data == "history":
        with db() as con:
            rows = con.execute(
                "SELECT uid,region,status,created_at FROM requests WHERE user_id=? ORDER BY id DESC LIMIT 10",
                (uid_user,)
            ).fetchall()
        if not rows:
            body = "No requests yet."
        else:
            body = "\n\n".join(
                f"🆔 <code>{r['uid']}</code> · {r['region']}\n"
                f"Status: <b>{r['status']}</b> · {r['created_at']}"
                for r in rows
            )
        await q.edit_message_text("📜 <b>Recent Request History</b>\n\n"+body,
                                  parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
    elif data == "regions":
        await q.edit_message_text("🌍 <b>Available Regions</b>\n\n"+", ".join(REGIONS),
                                  parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
    elif data == "how":
        await q.edit_message_text(
            "❓ <b>How To Use</b>\n\n1. Tap Send Likes.\n2. Select the correct region.\n"
            "3. Enter the numeric player UID.\n4. Confirm the UID and region.\n"
            "5. Wait for the API result.\n\nOnly an explicit API success response is shown as successful.",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
    elif data == "support":
        await q.edit_message_text(
            "🛟 <b>Support</b>\n\nContact the bot administrator for help.",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
    elif data == "stats":
        with db() as con:
            users = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
            req = con.execute("SELECT COUNT(*) n FROM requests").fetchone()["n"]
            ok = con.execute("SELECT COUNT(*) n FROM requests WHERE status='SUCCESS'").fetchone()["n"]
        await q.edit_message_text(
            f"📊 <b>Bot Statistics</b>\n\n👥 Users: <b>{users}</b>\n"
            f"📨 Requests: <b>{req}</b>\n✅ Successful: <b>{ok}</b>\n❌ Failed: <b>{req-ok}</b>",
            parse_mode=ParseMode.HTML, reply_markup=back_keyboard())
    elif data == "admin":
        if not is_admin(uid_user):
            await q.edit_message_text("⛔ Access denied.", reply_markup=back_keyboard())
            return
        await show_admin(q)
    elif data == "maint":
        if not is_admin(uid_user):
            return
        set_maintenance(not maintenance_enabled())
        await show_admin(q)
    elif data == "apihealth":
        if not is_admin(uid_user):
            return
        await q.edit_message_text(
            f"📡 <b>API Status</b>\n\n{API_HEALTH}\n\n"
            "This is the last observed request status, not a guaranteed live uptime check.",
            parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())
    elif data == "logs":
        if not is_admin(uid_user):
            return
        with db() as con:
            rows = con.execute(
                "SELECT user_id,uid,region,status,created_at FROM requests ORDER BY id DESC LIMIT 10"
            ).fetchall()
        body = "\n".join(
            f"{r['created_at']} | {r['status']} | {r['uid']} | {r['region']} | {r['user_id']}"
            for r in rows
        ) or "No request logs."
        await q.edit_message_text("<b>Latest Request Logs</b>\n<pre>"+body+"</pre>",
                                  parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())
    elif data == "broadcast":
        if not is_admin(uid_user):
            return
        USER_STATES[uid_user] = {"step": "broadcast"}
        await q.edit_message_text("Send the broadcast message now. Use /cancel to cancel.",
                                  reply_markup=admin_keyboard())
    elif data == "users":
        if not is_admin(uid_user):
            return
        with db() as con:
            rows = con.execute("SELECT user_id,username,first_name FROM users ORDER BY joined_at DESC LIMIT 30").fetchall()
        body = "\n".join(f"{r['user_id']} | @{r['username']} | {r['first_name']}" for r in rows) or "No users."
        await q.edit_message_text("<b>Users (latest 30)</b>\n<pre>"+body+"</pre>",
                                  parse_mode=ParseMode.HTML, reply_markup=admin_keyboard())


def admin_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Statistics", callback_data="stats"),
         InlineKeyboardButton("📡 API Status", callback_data="apihealth")],
        [InlineKeyboardButton("🛠 Toggle Maintenance", callback_data="maint")],
        [InlineKeyboardButton("👥 User Management", callback_data="users"),
         InlineKeyboardButton("📜 Request Logs", callback_data="logs")],
        [InlineKeyboardButton("📢 Broadcast", callback_data="broadcast")],
        [InlineKeyboardButton("⬅️ Main Menu", callback_data="home")],
    ])


async def show_admin(q):
    with db() as con:
        users = con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        total = con.execute("SELECT COUNT(*) n FROM requests").fetchone()["n"]
        success = con.execute("SELECT COUNT(*) n FROM requests WHERE status='SUCCESS'").fetchone()["n"]
    mode = "ON" if maintenance_enabled() else "OFF"
    await q.edit_message_text(
        f"🛡 <b>RGX ADMIN PANEL</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"👥 Total Users: <b>{users}</b>\n📨 Total Requests: <b>{total}</b>\n"
        f"✅ Successful: <b>{success}</b>\n❌ Failed/Unconfirmed: <b>{total-success}</b>\n"
        f"🛠 Maintenance: <b>{mode}</b>",
        parse_mode=ParseMode.HTML, reply_markup=admin_keyboard()
    )


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ Admin access denied.")
        return
    class FakeQuery:
        async def edit_message_text(self, *args, **kwargs):
            await update.message.reply_text(*args, **kwargs)
    await show_admin(FakeQuery())


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text_in = (update.message.text or "").strip()
    state = USER_STATES.get(user_id, {})
    step = state.get("step")

    if step == "uid":
        if not re.fullmatch(r"\d{5,20}", text_in):
            await update.message.reply_text("❌ Please enter a valid numeric UID (5–20 digits).")
            return
        state["uid"] = text_in
        state["step"] = "confirm"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Confirm & Send", callback_data="confirm")],
            [InlineKeyboardButton("❌ Cancel", callback_data="home")],
        ])
        await update.message.reply_text(
            f"🔎 <b>Confirm Request</b>\n\n🆔 UID: <code>{text_in}</code>\n"
            f"🌍 Region: <b>{state['region']}</b>\n\nProceed?",
            parse_mode=ParseMode.HTML, reply_markup=kb
        )
    elif step == "broadcast" and is_admin(user_id):
        USER_STATES.pop(user_id, None)
        with db() as con:
            ids = [r["user_id"] for r in con.execute("SELECT user_id FROM users").fetchall()]
        sent = 0
        failed = 0
        for chat_id in ids:
            try:
                await context.bot.send_message(chat_id=chat_id, text=text_in)
                sent += 1
                await asyncio.sleep(0.04)
            except Exception:
                failed += 1
        await update.message.reply_text(f"📢 Broadcast complete.\nSent: {sent}\nFailed: {failed}",
                                        reply_markup=main_keyboard(user_id))
    else:
        await update.message.reply_text("Use /start to open the menu.", reply_markup=main_keyboard(user_id))


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception("Unhandled bot error", exc_info=context.error)
    try:
        if isinstance(update, Update) and update.effective_message:
            await update.effective_message.reply_text("⚠️ Something went wrong. Please try again.")
    except Exception:
        pass


def main():
    if BOT_TOKEN == "PASTE_YOUR_TELEGRAM_BOT_TOKEN_HERE" or not BOT_TOKEN.strip():
        raise SystemExit("Please enter your Telegram Bot Token in BOT_TOKEN.")
    if ADMIN_ID == 123456789:
        raise SystemExit("Please replace ADMIN_ID with your Telegram numeric ID.")
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_error_handler(error_handler)
    log.info("RGX FREE FIRE LIKES BOT starting...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
