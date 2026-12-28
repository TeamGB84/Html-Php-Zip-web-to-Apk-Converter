#!/usr/bin/env python3
"""APK CreatorX Telegram bot example (Version 3.3.0).

Requirements: Python 3.10+ and python-telegram-bot 21/22 with httpx.

Set TELEGRAM_BOT_TOKEN in the environment. Optionally set
ALLOWED_TELEGRAM_USER_ID to your numeric Telegram user ID to restrict access.

Set CHANNEL_JOIN to a public channel username (e.g. @mychannel) to require users
to join it first; the bot must be an administrator of that channel. Set ADMIN_ID
to your numeric Telegram user ID to be told about each newly verified user (send
the bot /start once so that it can message you). The same ID can send /promoads
to broadcast a post to every user, and /admin to ban or unban users and to export
or import user data. That ID is also told about every APK built.

Run: python main.py

API endpoint: https://api.apkcreatorx.cv/api/v1/build
Developer docs: https://docs.apkcreatorx.cv/
Live status: https://status.apkcreatorx.cv/
Updates: https://info.apkcreatorx.cv/
Website: https://apkcreatorx.cv/
No API key is required.
"""

import html
import io
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from telegram import (
    BotCommand,
    BotCommandScopeChat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    PersistenceInput,
    PicklePersistence,
    TypeHandler,
    filters,
)

import admin
import broadcast
import stats
from texts import LANGUAGES, TEXTS

API_URL = "https://api.apkcreatorx.cv/api/v1/build"
DOCS_URL = "https://docs.apkcreatorx.cv/"
STATUS_URL = "https://status.apkcreatorx.cv/"
WEBSITE_URL = "https://apkcreatorx.cv/"

# Telegram bots can download files up to about 20 MB, so keep a safe margin.
# The CreatorX API itself accepts HTML/ZIP/PHP sources up to 32 MiB.
MAX_SOURCE = 16 * 1024 * 1024
MAX_ICON = 12 * 1024 * 1024

NAME, PACKAGE, SOURCE, PHP_CONSENT, ICON, CUSTOMIZE = range(6)

# Label of the reply-keyboard button sent by earlier versions of this bot.
LEGACY_NEW_BUTTON = "＋ New build"

HEADER = "◆ <b>APK CreatorX</b>  · <i>HTML to APK Studio</i>\n━━━━━━━━━━━━━━━━"
CONFIG_EXAMPLE = (
    "<code>version_name=1.2.0\nversion_code=7\nrotation=portrait\nfullscreen=false</code>"
)

# Optional defaults. Users can override these in the Customize step, e.g.
# version_name=1.2.0
# version_code=7
# appearance_mode=custom
# appearance_color=#6d5ae0
# rotation=portrait
# fullscreen=false
DEFAULT_CUSTOMIZATION = {
    "version_name": "1.0",
    "version_code": "1",
    "appearance_mode": "auto",
    "rotation": "auto",
    "splash": "true",
    "splash_duration": "1500",
    "fullscreen": "false",
    "hide_title_bar": "false",
    "allow_long_press": "true",
    "show_loading": "true",
    "allow_zoom": "true",
    "pc_mode": "false",
    "media_autoplay": "false",
    "swipe_refresh": "true",
    "camera": "false",
    "microphone": "false",
}

CUSTOMIZATION_FIELDS = {
    "version_name",
    "version_code",
    "title_bar_color",
    "rotation",
    "homepage",
    "splash",
    "splash_duration",
    "fullscreen",
    "hide_title_bar",
    "allow_long_press",
    "show_loading",
    "allow_zoom",
    "pc_mode",
    "media_autoplay",
    "swipe_refresh",
    "camera",
    "microphone",
    "appearance_mode",
    "appearance_color",
    "update_token",
}

PACKAGE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\Z")
COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}\Z")


def language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    return context.bot_data.get("languages", {}).get(update.effective_user.id, "en")


def tr(update: Update, context: ContextTypes.DEFAULT_TYPE, key: str, **values) -> str:
    text = TEXTS[language(update, context)][key]
    return text.format(**values) if values else text


def screen(title: str, *blocks: str) -> str:
    """The branded card used by every bot message that has a title."""
    return f"{HEADER}\n{title}" + "".join(f"\n\n{block}" for block in blocks)


def step_title(update: Update, context: ContextTypes.DEFAULT_TYPE, title: str, n: int) -> str:
    bar = "▬" * n + "▭" * (4 - n)
    return f"{title}\n<i>{tr(update, context, 'step', n=n)}</i>   {bar}"


def button(update, context, key: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(tr(update, context, key), callback_data=data)


def menu_keyboard(update, context) -> InlineKeyboardMarkup:
    def b(key, data):
        return button(update, context, key, data)

    return InlineKeyboardMarkup(
        [
            [b("btn_html", "src:html"), b("btn_url", "src:url")],
            [b("btn_php", "src:php")],
            [b("btn_how", "info:how"), b("btn_builds", "info:builds")],
            [b("btn_limits", "info:limits"), b("btn_language", "info:language")],
        ]
    )


def back_keyboard(update, context) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[button(update, context, "back", "nav:menu")]])


def controls(update, context, *, skip: bool = False) -> InlineKeyboardMarkup:
    row = [button(update, context, "skip", "flow:skip")] if skip else []
    row.append(button(update, context, "cancel", "nav:menu"))
    return InlineKeyboardMarkup([row])


def language_screen(update, context) -> tuple[str, InlineKeyboardMarkup]:
    current = language(update, context)
    buttons = [
        InlineKeyboardButton(("✅ " if code == current else "") + label, callback_data=f"lang:{code}")
        for code, label in LANGUAGES.items()
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([button(update, context, "back", "nav:menu")])
    text = screen(
        tr(update, context, "lang_title"),
        tr(update, context, "lang_body"),
        f"<blockquote>🌐 {tr(update, context, 'lang_current')}   {LANGUAGES[current]}</blockquote>",
    )
    return text, InlineKeyboardMarkup(rows)


def display(value: str, limit: int = 60) -> str:
    value = str(value)
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return html.escape(value)


async def reply(update: Update, text: str, markup=None):
    return await update.effective_message.reply_text(text, parse_mode="HTML", reply_markup=markup)


async def edit(update: Update, text: str, markup=None) -> None:
    """Swap the content of the message whose button was tapped."""
    try:
        await update.callback_query.edit_message_text(
            text, parse_mode="HTML", reply_markup=markup
        )
    except BadRequest as error:
        if "not modified" not in str(error).lower():
            await reply(update, text, markup)


async def drop_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove the buttons from the previous prompt so it cannot be tapped again."""
    message_id = context.user_data.pop("prompt_id", None)
    if message_id:
        try:
            await context.bot.edit_message_reply_markup(update.effective_chat.id, message_id)
        except TelegramError:
            pass


async def prompt(update, context, text: str, markup) -> None:
    await drop_buttons(update, context)
    message = await reply(update, text, markup)
    context.user_data["prompt_id"] = message.message_id


async def complain(update, context, key: str, *, skip: bool = False) -> None:
    await prompt(update, context, tr(update, context, key), controls(update, context, skip=skip))


def permitted(update: Update) -> bool:
    allowed = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()
    return (
        update.effective_chat is not None
        and update.effective_chat.type == "private"
        and update.effective_user is not None
        and (not allowed or str(update.effective_user.id) == allowed)
    )


def valid_name(name: str) -> bool:
    return (
        bool(name)
        and len(name.encode("utf-16-le")) // 2 <= 80
        and len(name.encode("utf-8")) <= 120
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    )


def apk_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', "_", name)
    name = re.sub(r"\.apk$", "", name, flags=re.IGNORECASE).rstrip(". ").strip()
    return (name or "My App") + ".apk"


def upload_name(name: str) -> str:
    return (name or "").replace("\\", "/").rsplit("/", 1)[-1]


def menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    welcome = tr(update, context, "welcome", user=update.effective_user.mention_html())
    return f"{HEADER}\n{welcome}"


def required_channel() -> str:
    """CHANNEL_JOIN as a bare username; accepts name, @name or a t.me link."""
    value = os.getenv("CHANNEL_JOIN", "").strip().rstrip("/")
    return value.rsplit("/", 1)[-1].lstrip("@")


async def is_member(context: ContextTypes.DEFAULT_TYPE, channel: str, user_id: int):
    """True or False, or None when Telegram would not tell us."""
    try:
        member = await context.bot.get_chat_member(f"@{channel}", user_id)
    except TelegramError as error:
        print(f"Cannot check @{channel} membership (is the bot a channel admin?): {error}")
        return None
    if member.status == "restricted":
        return member.is_member
    return member.status in ("creator", "administrator", "member")


async def notify_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, record: dict) -> None:
    """Tell the admin about a verified user. A failed send is retried on their next update."""
    admin = os.getenv("ADMIN_ID", "").strip()
    if record["notified"] or not admin:
        return
    user = update.effective_user
    username = f"@{html.escape(user.username)}" if user.username else "—"
    try:
        await context.bot.send_message(
            admin,
            "🔔 <b>New verified user</b>\n"
            f"<b>Serial:</b> {record['serial']}\n"
            f"<b>Name:</b> {html.escape(user.full_name)}\n"
            f"<b>Username:</b> {username}\n"
            f"<b>UID:</b> <code>{user.id}</code>",
            parse_mode="HTML",
        )
    except TelegramError as error:
        print(f"Could not notify ADMIN_ID: {error}")
        return
    record["notified"] = True


async def notify_build(update: Update, context: ContextTypes.DEFAULT_TYPE, name: str) -> None:
    """Tell the admin about a finished APK and how many have been built in total."""
    admin_id = os.getenv("ADMIN_ID", "").strip()
    if not admin_id:
        return
    total = sum(user["completed"] for user in context.bot_data.get("users", {}).values())
    try:
        await context.bot.send_message(
            admin_id,
            "📦 <b>New APK built</b>\n"
            f"<b>App:</b> {display(name)}\n"
            f"<b>UID:</b> <code>{update.effective_user.id}</code>\n"
            f"<b>Total APKs created:</b> {total}",
            parse_mode="HTML",
        )
    except TelegramError as error:
        print(f"Could not notify ADMIN_ID: {error}")


async def require_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every other handler and stops users who are not in the channel."""
    channel = required_channel()
    if not channel or not permitted(update):
        return

    user = update.effective_user
    query = update.callback_query
    checking = query is not None and query.data == "join:check"
    verified = context.bot_data.setdefault("verified", {})
    record = verified.get(user.id)
    member = await is_member(context, channel, user.id) if record or checking else False

    if member and (record or checking):
        if record is None:
            record = verified[user.id] = {"serial": max((r["serial"] for r in verified.values()), default=0) + 1, "notified": False}
        await notify_admin(update, context, record)
        if not checking:
            return
        await query.answer(tr(update, context, "verified"))
        stats.profile(context.bot_data, user.id)
        context.user_data.clear()
        await edit(update, menu_text(update, context), menu_keyboard(update, context))
        raise ApplicationHandlerStop

    if checking:
        key = "check_failed" if member is None else "not_joined"
        await query.answer(tr(update, context, key), show_alert=True)
        raise ApplicationHandlerStop

    if query:
        await query.answer()
    keyboard = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(tr(update, context, "btn_join"), url=f"https://t.me/{channel}")],
            [button(update, context, "btn_check", "join:check")],
        ]
    )
    text = screen(
        tr(update, context, "join_title"),
        tr(update, context, "join_body", channel="@" + html.escape(channel)),
    )
    await reply(update, text, keyboard)
    raise ApplicationHandlerStop


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not permitted(update):
        if update.effective_message:
            await update.effective_message.reply_text("This bot is not available in this chat.")
        return ConversationHandler.END

    await drop_buttons(update, context)
    context.user_data.clear()
    stats.profile(context.bot_data, update.effective_user.id)
    if update.message and update.message.text == LEGACY_NEW_BUTTON:
        await update.message.reply_text("👌", reply_markup=ReplyKeyboardRemove())
    await reply(update, menu_text(update, context), menu_keyboard(update, context))
    return ConversationHandler.END


async def go_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Back and Cancel: end any build in progress and show the menu in place."""
    await update.callback_query.answer()
    if not permitted(update):
        return ConversationHandler.END
    context.user_data.clear()
    await edit(update, menu_text(update, context), menu_keyboard(update, context))
    return ConversationHandler.END


async def new_build(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.callback_query.answer()
    return await start(update, context)


async def info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if not permitted(update):
        return

    topic = query.data.split(":", 1)[1]
    if topic == "language":
        await edit(update, *language_screen(update, context))
        return
    if topic == "builds":
        user = update.effective_user
        blocks = stats.my_builds(
            language(update, context), user, stats.profile(context.bot_data, user.id)
        )
        keyboard = InlineKeyboardMarkup(
            [
                [
                    button(update, context, "back", "nav:menu"),
                    button(update, context, "global_stats", "info:global"),
                ]
            ]
        )
        await edit(update, screen(tr(update, context, "builds_title"), *blocks), keyboard)
        return
    if topic == "global":
        try:
            blocks = stats.global_stats(language(update, context), await stats.fetch_global())
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            blocks = [tr(update, context, "stats_down")]
        keyboard = InlineKeyboardMarkup(
            [
                [
                    button(update, context, "back_builds", "info:builds"),
                    button(update, context, "refresh", "info:global"),
                ]
            ]
        )
        await edit(update, screen(tr(update, context, "global_title"), *blocks), keyboard)
        return
    if topic == "limits":
        text = screen(
            tr(update, context, "limits_title"),
            f"<blockquote>{tr(update, context, 'limits')}</blockquote>",
        )
    else:
        text = screen(tr(update, context, "how_title"), tr(update, context, "how"))
    await edit(update, text, back_keyboard(update, context))


async def set_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if not permitted(update):
        return
    languages = context.bot_data.setdefault("languages", {})
    languages[update.effective_user.id] = query.data.split(":", 1)[1]
    await edit(update, *language_screen(update, context))


async def stale_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A Skip or consent button left over from a finished or restarted build."""
    await update.callback_query.answer()
    try:
        await update.callback_query.edit_message_reply_markup()
    except TelegramError:
        pass


async def choose_source(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if not permitted(update):
        return ConversationHandler.END
    context.user_data.clear()
    kind = query.data.split(":", 1)[1]
    context.user_data["source_kind"] = kind
    text = screen(
        step_title(update, context, tr(update, context, f"{kind}_title"), 1),
        tr(update, context, f"{kind}_body"),
        f"<blockquote>💡 {tr(update, context, f'{kind}_tip')}</blockquote>",
    )
    await edit(update, text, controls(update, context))
    context.user_data["prompt_id"] = query.message.message_id
    return SOURCE


async def receive_source(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    message = update.message
    kind = context.user_data["source_kind"]
    bad = "bad_" + kind

    if kind != "url":
        document = message.document
        name = upload_name(document.file_name) if document else ""
        pattern = r"\.php$" if kind == "php" else r"\.(?:html?|zip)$"
        if not re.search(pattern, name, re.IGNORECASE):
            await complain(update, context, bad)
            return SOURCE
        if document.file_size is not None and (
            document.file_size <= 0 or document.file_size > MAX_SOURCE
        ):
            await complain(update, context, "bad_size")
            return SOURCE
        try:
            remote = await document.get_file()
            data = bytes(await remote.download_as_bytearray())
        except TelegramError:
            await complain(update, context, "download_failed")
            return SOURCE
        if not data or len(data) > MAX_SOURCE:
            await complain(update, context, "bad_size")
            return SOURCE

        # ZIPs go through the API's html field; the API checks their contents.
        context.user_data["source_file"] = (name, data)
        if kind == "php":
            text = screen(
                tr(update, context, "consent_title"), tr(update, context, "consent_body")
            )
            keyboard = InlineKeyboardMarkup(
                [
                    [
                        button(update, context, "agree", "flow:consent"),
                        button(update, context, "cancel", "nav:menu"),
                    ]
                ]
            )
            await prompt(update, context, text, keyboard)
            return PHP_CONSENT

    else:
        value = (message.text or "").strip()
        try:
            parsed = urlsplit(value if "://" in value else "https://" + value)
            valid = (
                value
                and parsed.scheme.lower() in ("http", "https")
                and parsed.hostname
                and not parsed.username
                and not parsed.password
                and len(value) <= 2048
                and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
            )
        except ValueError:
            valid = False
        if not valid:
            await complain(update, context, bad)
            return SOURCE
        context.user_data["url"] = value

    return await prompt_name(update, context)


async def prompt_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = screen(
        step_title(update, context, tr(update, context, "name_title"), 2),
        tr(update, context, "name_body"),
        f"<blockquote>💡 {tr(update, context, 'name_tip')}</blockquote>",
    )
    await prompt(update, context, text, controls(update, context))
    return NAME


async def prompt_package(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = screen(
        step_title(update, context, tr(update, context, "package_title"), 3),
        tr(update, context, "package_body"),
        f"<blockquote>💡 {tr(update, context, 'package_tip')}</blockquote>",
    )
    await prompt(update, context, text, controls(update, context, skip=True))
    return PACKAGE


async def app_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = update.message.text.strip()
    if not valid_name(name):
        await complain(update, context, "bad_name")
        return NAME

    context.user_data["app_name"] = name
    return await prompt_package(update, context)


async def package_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    package = update.message.text.strip()
    if len(package) > 200 or not PACKAGE_RE.fullmatch(package):
        await complain(update, context, "bad_package", skip=True)
        return PACKAGE

    context.user_data["package_name"] = package
    return await prompt_icon(update, context)


async def skip_package(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
    context.user_data.pop("package_name", None)
    return await prompt_icon(update, context)


async def php_consent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.callback_query.answer()
    context.user_data["php_consent"] = "yes"
    return await prompt_name(update, context)


async def prompt_icon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = screen(
        step_title(update, context, tr(update, context, "icon_title"), 4),
        tr(update, context, "icon_body"),
        f"<blockquote>💡 {tr(update, context, 'icon_tip')}</blockquote>",
    )
    await prompt(update, context, text, controls(update, context, skip=True))
    return ICON


async def receive_icon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    message = update.message
    if message.photo:
        item = message.photo[-1]
        filename = "icon.jpg"
    elif message.document:
        item = message.document
        filename = upload_name(item.file_name)
        if not re.search(r"\.(?:png|jpe?g)$", filename, re.IGNORECASE):
            await complain(update, context, "bad_icon", skip=True)
            return ICON
    else:
        await complain(update, context, "bad_icon", skip=True)
        return ICON

    if item.file_size is not None and (item.file_size <= 0 or item.file_size > MAX_ICON):
        await complain(update, context, "icon_size", skip=True)
        return ICON
    try:
        remote = await item.get_file()
        data = bytes(await remote.download_as_bytearray())
    except TelegramError:
        await complain(update, context, "download_failed", skip=True)
        return ICON
    if not data or len(data) > MAX_ICON:
        await complain(update, context, "icon_size", skip=True)
        return ICON

    context.user_data["icon"] = (filename, data)
    return await prompt_customize(update, context)


async def skip_icon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
    context.user_data.pop("icon", None)
    return await prompt_customize(update, context)


async def prompt_customize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = screen(
        tr(update, context, "custom_title"),
        tr(update, context, "custom_body"),
        CONFIG_EXAMPLE,
        f"<blockquote>💡 {tr(update, context, 'custom_tip', docs=DOCS_URL)}</blockquote>",
    )
    await prompt(update, context, text, controls(update, context, skip=True))
    return CUSTOMIZE


def parse_customization(text: str) -> dict:
    result = dict(DEFAULT_CUSTOMIZATION)
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError(f"Invalid line: {line}")
        key, value = [part.strip() for part in line.split("=", 1)]
        if key not in CUSTOMIZATION_FIELDS:
            raise ValueError(f"Unknown customization field: {key}")
        if key in {"appearance_color", "title_bar_color"} and not COLOR_RE.fullmatch(value):
            raise ValueError(f"{key} must look like #6d5ae0")
        if key == "appearance_mode" and value not in {"auto", "custom"}:
            raise ValueError("appearance_mode must be auto or custom")
        if key == "rotation" and value not in {"auto", "portrait", "landscape"}:
            raise ValueError("rotation must be auto, portrait or landscape")
        result[key] = value
    return result


async def receive_customize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        context.user_data["customization"] = parse_customization(update.message.text)
    except ValueError as error:
        await prompt(
            update,
            context,
            f"{display(error, 200)}\n\n" + tr(update, context, "fix_settings"),
            controls(update, context, skip=True),
        )
        return CUSTOMIZE
    return await build(update, context)


async def skip_customize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.callback_query:
        await update.callback_query.answer()
    context.user_data["customization"] = dict(DEFAULT_CUSTOMIZATION)
    return await build(update, context)


async def request_apk(data: dict) -> tuple[bytes, dict]:
    # Put even text fields in 'files' to keep URL-only requests multipart.
    fields = {"app_name": (None, data["app_name"])}
    if data.get("package_name"):
        fields["package_name"] = (None, data["package_name"])

    if "source_file" in data:
        filename, contents = data["source_file"]
        field = "php" if data.get("source_kind") == "php" else "html"
        fields[field] = (filename, contents, "application/octet-stream")
        if field == "php":
            fields["php_consent"] = (None, data.get("php_consent", ""))
    else:
        fields["url"] = (None, data["url"])

    if "icon" in data:
        filename, contents = data["icon"]
        fields["icon"] = (filename, contents, "application/octet-stream")

    for key, value in data.get("customization", {}).items():
        fields[key] = (None, str(value))

    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=20.0)) as client:
        response = await client.post(API_URL, files=fields)

    if response.status_code != 200:
        try:
            payload = response.json()
            detail = payload.get("error", "") if isinstance(payload, dict) else ""
        except ValueError:
            detail = ""
        raise RuntimeError(detail or f"API request failed (HTTP {response.status_code}).")

    if not response.content or not response.headers.get(
        "content-type", ""
    ).lower().startswith("application/vnd.android.package-archive"):
        raise RuntimeError("The API did not return an APK. Please try again.")

    metadata = {
        "sha256": response.headers.get("x-apk-sha256", ""),
        "package": response.headers.get("x-apk-package", ""),
        "size": response.headers.get("x-apk-size", ""),
        "update_token": response.headers.get("x-update-token", ""),
    }
    return response.content, metadata


async def build(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    details = context.user_data
    source = details["source_file"][0] if "source_file" in details else details.get("url", "Website")
    summary = screen(
        tr(update, context, "building_title"),
        f"<b>{tr(update, context, 'app')}:</b> {display(details['app_name'])}\n"
        f"<b>{tr(update, context, 'package')}:</b> "
        f"{display(details.get('package_name', tr(update, context, 'automatic')))}\n"
        f"<b>{tr(update, context, 'source')}:</b> {display(source)}",
        f"<blockquote>💡 {tr(update, context, 'queue')}</blockquote>",
    )
    await drop_buttons(update, context)
    progress = await reply(update, summary)
    kind = details.get("source_kind", "url")
    if kind == "html" and source.lower().endswith(".zip"):
        kind = "zip"
    result = {
        "name": details["app_name"],
        "kind": kind,
        "filename": apk_filename(details["app_name"]),
    }
    started = time.monotonic()
    seconds = None
    delivered = False
    try:
        apk, metadata = await request_apk(details)
        seconds = time.monotonic() - started
        caption = tr(update, context, "ready")
        if metadata.get("sha256"):
            caption += f"\nSHA-256: {metadata['sha256']}"
        await update.effective_message.reply_document(
            document=io.BytesIO(apk),
            filename=apk_filename(details["app_name"]),
            caption=caption,
            reply_markup=InlineKeyboardMarkup(
                [[button(update, context, "new_build", "nav:new")]]
            ),
        )
        stats.record(
            context.bot_data, update.effective_user.id,
            **result, seconds=seconds, bytes_=len(apk), ok=True,
        )
        delivered = True
        await notify_build(update, context, details["app_name"])
        await progress.edit_text(tr(update, context, "complete"), parse_mode="HTML")
    except (httpx.HTTPError, RuntimeError, TelegramError) as error:
        if not delivered:
            stats.record(
                context.bot_data, update.effective_user.id,
                **result, seconds=seconds or time.monotonic() - started, ok=False,
            )
        message = str(error) if isinstance(error, RuntimeError) else tr(update, context, "network")
        await progress.edit_text(
            tr(update, context, "failed", error=display(message, 500)),
            parse_mode="HTML",
        )
    finally:
        context.user_data.clear()
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """The /cancel command."""
    await drop_buttons(update, context)
    context.user_data.clear()
    await reply(update, menu_text(update, context), menu_keyboard(update, context))
    return ConversationHandler.END


async def set_descriptions(app: Application) -> None:
    """Fill Telegram's "What can this bot do?" card."""
    try:
        await app.bot.set_my_description(TEXTS["en"]["description"])
        for code in LANGUAGES:
            if code != "en":
                await app.bot.set_my_description(TEXTS[code]["description"], language_code=code)
    except TelegramError as error:
        print(f"Could not set the bot description: {error}")


async def set_admin_commands(app: Application) -> None:
    """List /admin in the command menu of the admin's chat only."""
    admin_id = os.getenv("ADMIN_ID", "").strip()
    if not admin_id:
        return
    commands = [
        BotCommand("start", "Main menu"),
        BotCommand("cancel", "Cancel the current step"),
        BotCommand("admin", "Admin panel"),
        BotCommand("promoads", "Broadcast a post"),
    ]
    try:
        await app.bot.set_my_commands(commands, scope=BotCommandScopeChat(int(admin_id)))
    except TelegramError as error:  # e.g. the admin has not sent /start yet
        print(f"Could not set the admin commands: {error}")


async def setup(app: Application) -> None:
    await set_descriptions(app)
    await set_admin_commands(app)


def build_app(builder) -> Application:
    app = builder.post_init(setup).build()
    skip_button = r"^flow:skip$"

    # Each group sees every update: banned users are stopped first, then the
    # admin panel takes its own input.
    app.add_handler(TypeHandler(Update, admin.ban_gate), group=-4)
    app.add_handler(TypeHandler(Update, admin.handle), group=-3)
    # Ahead of the channel gate, so every user is recorded and the admin's post
    # never reaches the build steps.
    app.add_handler(TypeHandler(Update, broadcast.handle), group=-2)
    app.add_handler(TypeHandler(Update, require_channel), group=-1)
    app.add_handler(CallbackQueryHandler(info, pattern=r"^info:(how|builds|global|limits|language)$"))
    app.add_handler(
        CallbackQueryHandler(set_language, pattern=rf"^lang:({'|'.join(LANGUAGES)})$")
    )
    app.add_handler(
        ConversationHandler(
            name="apk_build_conversation",
            persistent=True,
            entry_points=[
                CommandHandler("start", start),
                CallbackQueryHandler(choose_source, pattern=r"^src:(html|url|php)$"),
                CallbackQueryHandler(go_menu, pattern=r"^nav:menu$"),
                CallbackQueryHandler(new_build, pattern=r"^nav:new$"),
                MessageHandler(filters.Regex("^" + re.escape(LEGACY_NEW_BUTTON) + "$"), start),
            ],
            states={
                NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, app_name)],
                PACKAGE: [
                    CommandHandler("skip", skip_package),
                    CallbackQueryHandler(skip_package, pattern=skip_button),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, package_name),
                ],
                SOURCE: [
                    MessageHandler(
                        (filters.Document.ALL | filters.TEXT) & ~filters.COMMAND,
                        receive_source,
                    ),
                ],
                PHP_CONSENT: [CallbackQueryHandler(php_consent, pattern=r"^flow:consent$")],
                ICON: [
                    CommandHandler("skip", skip_icon),
                    CallbackQueryHandler(skip_icon, pattern=skip_button),
                    MessageHandler(
                        (filters.Document.ALL | filters.PHOTO | filters.TEXT)
                        & ~filters.COMMAND,
                        receive_icon,
                    ),
                ],
                CUSTOMIZE: [
                    CommandHandler("skip", skip_customize),
                    CallbackQueryHandler(skip_customize, pattern=skip_button),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, receive_customize),
                ],
            },
            fallbacks=[CommandHandler("cancel", cancel)],
            allow_reentry=True,
        )
    )
    app.add_handler(CallbackQueryHandler(stale_button, pattern=r"^flow:"))
    return app


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set the TELEGRAM_BOT_TOKEN environment variable before starting the bot.")

    allowed = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()
    if allowed and not allowed.isdecimal():
        raise SystemExit("ALLOWED_TELEGRAM_USER_ID must be a numeric Telegram user ID.")

    admin = os.getenv("ADMIN_ID", "").strip()
    if admin and not admin.isdecimal():
        raise SystemExit("ADMIN_ID must be a numeric Telegram user ID.")
    if not required_channel():
        print("CHANNEL_JOIN is not set: users are not asked to join a channel.")
    if not admin:
        print("ADMIN_ID is not set: no new-user notifications.")

    # Attach a Railway volume to keep the broadcast list, languages and build
    # history across redeploys.
    data_dir = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or ".")
    persistence = PicklePersistence(
        data_dir / "bot_data.pickle",
        store_data=PersistenceInput(chat_data=False, user_data=False, callback_data=False),
        update_interval=10,
    )
    app = build_app(Application.builder().token(token).persistence(persistence))

    print("Bot is running. Press Ctrl+C to stop.")
    print(f"API: {API_URL}")
    print(f"Docs: {DOCS_URL}")
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
