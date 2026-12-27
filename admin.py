"""/admin: ban or unban users, and export or import user data. Admin only.

The export is a JSON file. Importing one adds to the current data: a user in the
file replaces the stored record with the same ID, and nobody is deleted.
"""

import io
import json
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, ContextTypes

from broadcast import is_admin
from stats import SOURCES
from texts import LANGUAGES

# Telegram bots cannot download anything larger.
MAX_IMPORT = 20 * 1024 * 1024
ID_SETS = ("subscribers", "blocked", "banned")
RECORDS = ("users", "languages", "verified")


def panel(bot_data: dict) -> tuple[str, InlineKeyboardMarkup]:
    known = set()
    for key in (*RECORDS, "subscribers"):
        known.update(bot_data.get(key, ()))
    text = (
        "🛠 <b>Admin panel</b>\n"
        f"Users: {len(known)}\n"
        f"Banned: {len(bot_data.get('banned', ()))}"
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🚫 Ban user", callback_data="admin:ban"),
                InlineKeyboardButton("✅ Unban user", callback_data="admin:unban"),
            ],
            [
                InlineKeyboardButton("📤 Export data", callback_data="admin:export"),
                InlineKeyboardButton("📥 Import data", callback_data="admin:import"),
            ],
        ]
    )
    return text, keyboard


def export_data(bot_data: dict) -> bytes:
    data = {"version": 1, "exported_at": int(time.time())}
    for key in RECORDS:
        data[key] = bot_data.get(key, {})
    for key in ID_SETS:
        data[key] = sorted(bot_data.get(key, ()))
    # JSON turns the integer user IDs used as keys into strings.
    return json.dumps(data, ensure_ascii=False, indent=1).encode()


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("invalid data")


def _number(value, limit: float = 1e12) -> bool:
    return type(value) in (int, float) and 0 <= value <= limit


def _user_id(value) -> int:
    number = int(value)
    _check(0 < number < 2**63)
    return number


def _user(record: dict) -> dict:
    # Timestamps are capped so that they can always be shown as dates.
    _check(_number(record["since"], 1e11))
    _check(all(type(record[k]) is int and record[k] >= 0 for k in ("total", "completed", "failed")))
    _check(all(record[k] is None or _number(record[k]) for k in ("max_speed", "fastest")))
    for item in record["log"]:
        _check(isinstance(item["name"], str) and isinstance(item["filename"], str))
        _check(item["kind"] in SOURCES and type(item["ok"]) is bool)
        _check(_number(item["seconds"]) and _number(item["bytes"]) and _number(item["at"], 1e11))
    return record


def _verified(record: dict) -> dict:
    _check(type(record["serial"]) is int and type(record["notified"]) is bool)
    return record


def _language(code: str) -> str:
    _check(code in LANGUAGES)
    return code


def parse_import(raw: bytes) -> dict:
    """The whole file is checked before any of it is used. Raises ValueError."""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        _check(data["version"] == 1)
        checks = {"users": _user, "languages": _language, "verified": _verified}
        result = {
            key: {_user_id(uid): check(value) for uid, value in data[key].items()}
            for key, check in checks.items()
        }
        for key in ID_SETS:
            _check(isinstance(data[key], list))
            result[key] = {_user_id(uid) for uid in data[key]}
    except (KeyError, TypeError, AttributeError, OverflowError, RecursionError) as error:
        raise ValueError("invalid data") from error
    return result


def merge(bot_data: dict, incoming: dict, admin_id: int) -> None:
    verified = bot_data.setdefault("verified", {})
    taken = {record["serial"] for uid, record in verified.items() if uid not in incoming["verified"]}
    for uid, record in sorted(incoming["verified"].items(), key=lambda item: item[1]["serial"]):
        if record["serial"] in taken:  # serial numbers stay unique
            record = {**record, "serial": max(taken) + 1}
        taken.add(record["serial"])
        verified[uid] = record
    for key in ("users", "languages"):
        bot_data.setdefault(key, {}).update(incoming[key])
    for key in ID_SETS:
        bot_data.setdefault(key, set()).update(incoming[key])
    bot_data["banned"].discard(admin_id)


async def ban_gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every other handler and stops banned users."""
    user = update.effective_user
    if user is None or user.id not in context.bot_data.get("banned", ()) or is_admin(update):
        return
    notice = "🚫 You are banned from using this bot."
    try:
        if update.callback_query:
            await update.callback_query.answer(notice, show_alert=True)
        elif update.effective_chat and update.effective_chat.type == "private":
            await update.effective_message.reply_text(notice)
    except TelegramError as error:
        print(f"Could not tell {user.id} about the ban: {error}")
    raise ApplicationHandlerStop


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    action = query.data.split(":", 1)[1]
    await query.answer()
    context.user_data.pop("admin", None)
    context.user_data.pop("promo", None)

    if action == "export":
        stamp = time.strftime("%Y%m%d-%H%M", time.gmtime())
        await query.message.reply_document(
            document=io.BytesIO(export_data(context.bot_data)),
            filename=f"users-{stamp}.json",
            caption="User data export. Keep it private.",
        )
        return

    if action == "ban":
        text = "Send the numeric user ID to ban."
    elif action == "unban":
        banned = sorted(context.bot_data.get("banned", ()))
        if not banned:
            await query.message.reply_text("Nobody is banned.")
            return
        listed = "\n".join(f"<code>{uid}</code>" for uid in banned[:100])
        if len(banned) > 100:
            listed += f"\n…and {len(banned) - 100} more"
        text = f"Send the numeric user ID to unban.\n\nBanned:\n{listed}"
    elif action == "import":
        text = (
            "Send the exported .json file. Users in the file replace stored records "
            "with the same ID; nobody is deleted."
        )
    else:
        return
    context.user_data["admin"] = action
    await query.message.reply_text(f"{text}\n\n/cancel to stop.", parse_mode="HTML")


async def on_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """The message that answers a Ban, Unban or Import prompt."""
    message = update.message
    admin_id = update.effective_user.id
    action = context.user_data["admin"]

    if action == "import":
        document = message.document
        if not document or not (document.file_name or "").lower().endswith(".json"):
            await message.reply_text("Send a .json export file, or /cancel.")
            return
        if (document.file_size or 0) > MAX_IMPORT:
            await message.reply_text("That file is over 20 MB, which bots cannot download.")
            return
        try:
            remote = await document.get_file()
            incoming = parse_import(bytes(await remote.download_as_bytearray()))
        except TelegramError:
            await message.reply_text("Could not download the file. Send it again.")
            return
        except ValueError:
            await message.reply_text("That is not a valid export file. Nothing was changed.")
            return
        merge(context.bot_data, incoming, admin_id)
        context.user_data.pop("admin")
        everyone = set().union(*(incoming[key] for key in (*RECORDS, "subscribers")))
        await message.reply_text(f"✅ Imported data for {len(everyone)} users.")
        return

    value = (message.text or "").strip()
    if not (value.isascii() and value.isdecimal() and 0 < int(value) < 2**63):
        await message.reply_text("Send a numeric user ID, or /cancel.")
        return
    user_id = int(value)
    banned = context.bot_data.setdefault("banned", set())
    if action == "ban":
        if user_id == admin_id:
            await message.reply_text("You cannot ban yourself.")
            return
        result = "is already banned" if user_id in banned else "is now banned"
        banned.add(user_id)
    else:
        result = "is now unbanned" if user_id in banned else "was not banned"
        banned.discard(user_id)
    context.user_data.pop("admin")
    await message.reply_text(f"User {user_id} {result}.")


async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Stops the update when the admin panel used it."""
    if not is_admin(update):
        return  # for everyone else /admin does not exist

    query, message = update.callback_query, update.message
    if query:
        if not (query.data or "").startswith("admin:"):
            return
        await on_button(update, context)
    elif message:
        text = message.text or ""
        command = (
            text.split()[0].split("@")[0].lower()
            if text.startswith("/") and message.forward_origin is None
            else ""
        )
        if command == "/admin":
            context.user_data.pop("admin", None)
            context.user_data.pop("promo", None)
            body, keyboard = panel(context.bot_data)
            await message.reply_text(body, parse_mode="HTML", reply_markup=keyboard)
        elif "admin" not in context.user_data:
            return
        elif command == "/cancel":
            context.user_data.pop("admin")
            await message.reply_text("Cancelled.")
        elif command:
            context.user_data.pop("admin")  # any other command leaves the prompt
            return
        else:
            await on_input(update, context)
    else:
        return
    raise ApplicationHandlerStop
