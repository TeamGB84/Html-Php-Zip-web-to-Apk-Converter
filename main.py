#!/usr/bin/env python3
"""APK CreatorX Telegram bot example (Version 3.3.0).

Requirements: Python 3.10+ and python-telegram-bot 21/22 with httpx.

Set TELEGRAM_BOT_TOKEN in the environment. Optionally set
ALLOWED_TELEGRAM_USER_ID to your numeric Telegram user ID to restrict access.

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
from urllib.parse import urlsplit

import httpx
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

API_URL = "https://api.apkcreatorx.cv/api/v1/build"
DOCS_URL = "https://docs.apkcreatorx.cv/"
STATUS_URL = "https://status.apkcreatorx.cv/"
WEBSITE_URL = "https://apkcreatorx.cv/"

# Telegram bots can download files up to about 20 MB, so keep a safe margin.
# The CreatorX API itself accepts HTML/ZIP/PHP sources up to 32 MiB.
MAX_SOURCE = 16 * 1024 * 1024
MAX_ICON = 12 * 1024 * 1024

NAME, PACKAGE, SOURCE, PHP_CONSENT, ICON, CUSTOMIZE = range(6)

MAX_HISTORY = 5

SKIP_BUTTON = "⏭ Skip"
CANCEL_BUTTON = "✕ Cancel"
NEW_BUTTON = "＋ New build"
CONSENT_BUTTON = "✅ I consent"
DECLINE_BUTTON = "✕ No, cancel"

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


TEXTS = {
    "en": {
        "welcome": (
            "◆ <b>APK CreatorX</b>  · <i>HTML to APK Studio</i>\n"
            "━━━━━━━━━━━━━━━━\n\n"
            "👋 Welcome, {user}!\n"
            "📱 <b>Turn any website into a real Android app.</b>\n"
            "Send a link, HTML, ZIP or <b>PHP file</b> — get a signed <b>APK</b> right here.\n\n"
            "<blockquote expandable>✦ <b>What you get</b>\n"
            "├ Signed APK, ready to install &amp; share\n"
            "├ Your own app name, package ID &amp; icon\n"
            "├ Website, HTML, ZIP &amp; <b>PHP to APK</b>\n"
            "└ No coding, no PC, no hosting needed</blockquote>\n\n"
            "<blockquote>⚡ <b>How it works</b>\n"
            "<b>1.</b> Choose a source   <b>2.</b> Name your app\n"
            "<b>3.</b> Package &amp; icon <i>(optional)</i>   <b>4.</b> Build 🚀</blockquote>\n\n"
            "👇 <b>Start building:</b>"
        ),
        "how": (
            "✨ <b>How it works</b>\n\n"
            "<b>1.</b> Tap HTML, Link or PHP to APK and send your source.\n"
            "<b>2.</b> Send the app name.\n"
            "<b>3.</b> Send a package ID and icon, or skip them.\n"
            "<b>4.</b> Change settings or skip, and your APK arrives in this chat."
        ),
        "limits": (
            "📏 <b>Limits &amp; Notes</b>\n\n"
            "• HTML, ZIP or PHP file: up to 16 MiB\n"
            "• Icon: PNG or JPEG, up to 12 MiB\n"
            "• ZIP needs <code>index.html</code> or <code>index.php</code> at the root "
            "or inside one folder\n"
            "• PHP files are sent to the owner Telegram backup before building\n"
            "• PHP apps: no SQLite, persistent storage or file uploads"
        ),
        "builds": "📊 <b>My Builds</b>",
        "no_builds": "No builds yet.",
        "builds_note": "<i>The list resets when the bot restarts.</i>",
        "choose_language": "🌐 Choose your language:",
        "src_html": (
            "📁 <b>HTML to APK</b>\nSend your <code>.html</code> or <code>.zip</code> file "
            "(up to 16 MiB)."
        ),
        "src_url": "🌐 <b>Link to APK</b>\nSend your website link.",
        "src_php": "🐘 <b>PHP to APK</b>\nSend your <code>.php</code> file (up to 16 MiB).",
        "bad_html": "Send an .html, .htm or .zip file.",
        "bad_url": "Send a website link (http or https) without a username or password.",
        "bad_php": "Send a .php file.",
        "bad_size": "The file must be nonempty and no larger than 16 MiB.",
        "download_failed": "Could not download it from Telegram. Please try again.",
        "consent": (
            "<b>PHP consent</b>\n"
            "With your consent, your PHP file is sent to the owner Telegram "
            "backup before building. SQLite, persistent storage, and PHP "
            "file uploads are unsupported.\n\n"
            "Tap <b>I consent</b> to continue."
        ),
        "name": "✏️ <b>App name</b>\nSend the name you want on your app.",
        "bad_name": "Enter a valid app name: up to 80 characters.",
        "package": (
            "📦 <b>Package ID</b> <i>(optional)</i>\n"
            "Send your app ID, for example <code>com.myapp</code>, or tap Skip."
        ),
        "bad_package": "Invalid package name. Try com.myapp or tap Skip.",
        "icon": "🖼 <b>App icon</b> <i>(optional)</i>\nSend a PNG or JPEG image, or tap Skip.",
        "bad_icon": "Send a PNG or JPEG icon, or tap Skip.",
        "icon_size": "The icon must be nonempty and no larger than 12 MiB.",
        "customize": (
            "⚙️ <b>Customize</b> <i>(optional)</i>\n"
            "Tap Skip to build now, or send one setting per line:\n\n"
            "<code>version_name=1.2.0\n"
            "version_code=7\n"
            "rotation=portrait\n"
            "fullscreen=false</code>\n\n"
            "All fields: {docs}"
        ),
        "fix_settings": "Fix it, or tap Skip for defaults.",
        "building": (
            "⏳ <b>Building your APK</b>\n\n"
            "<b>App:</b> {name}\n<b>Package:</b> {package}\n<b>Source:</b> {source}\n\n"
            "Your request may wait in the shared queue. Please keep this chat open."
        ),
        "automatic": "Automatic",
        "ready": "✅ Your APK is ready.",
        "complete": "✅ <b>Build complete</b>\nYour APK has been sent below.",
        "failed": "⚠️ <b>Build failed</b>\n{error}\n\nSend /start to try again.",
        "network": "Network error. Please try again.",
        "cancelled": "Build cancelled.",
    },
    "bn": {
        "welcome": (
            "◆ <b>APK CreatorX</b>  · <i>HTML to APK Studio</i>\n"
            "━━━━━━━━━━━━━━━━\n\n"
            "👋 স্বাগতম, {user}!\n"
            "📱 <b>যেকোনো ওয়েবসাইটকে আসল Android অ্যাপ বানান।</b>\n"
            "লিংক, HTML, ZIP বা <b>PHP ফাইল</b> পাঠান — এখানেই signed <b>APK</b> পাবেন।\n\n"
            "<blockquote expandable>✦ <b>যা পাবেন</b>\n"
            "├ Signed APK, ইনস্টল ও শেয়ারের জন্য তৈরি\n"
            "├ নিজের অ্যাপের নাম, package ID ও আইকন\n"
            "├ Website, HTML, ZIP ও <b>PHP থেকে APK</b>\n"
            "└ কোডিং, পিসি বা হোস্টিং লাগবে না</blockquote>\n\n"
            "<blockquote>⚡ <b>যেভাবে কাজ করে</b>\n"
            "<b>1.</b> সোর্স বাছুন   <b>2.</b> অ্যাপের নাম দিন\n"
            "<b>3.</b> Package ও আইকন <i>(ঐচ্ছিক)</i>   <b>4.</b> Build 🚀</blockquote>\n\n"
            "👇 <b>শুরু করুন:</b>"
        ),
        "how": (
            "✨ <b>যেভাবে কাজ করে</b>\n\n"
            "<b>1.</b> HTML, Link বা PHP to APK চাপুন এবং সোর্স পাঠান।\n"
            "<b>2.</b> অ্যাপের নাম পাঠান।\n"
            "<b>3.</b> Package ID ও আইকন দিন, অথবা Skip করুন।\n"
            "<b>4.</b> সেটিং বদলান বা Skip করুন, APK এই চ্যাটেই চলে আসবে।"
        ),
        "limits": (
            "📏 <b>সীমা ও নোট</b>\n\n"
            "• HTML, ZIP বা PHP ফাইল: সর্বোচ্চ 16 MiB\n"
            "• আইকন: PNG বা JPEG, সর্বোচ্চ 12 MiB\n"
            "• ZIP-এর মূল অংশে বা একটি ফোল্ডারের ভেতরে <code>index.html</code> বা "
            "<code>index.php</code> থাকতে হবে\n"
            "• PHP ফাইল build-এর আগে মালিকের Telegram backup-এ পাঠানো হয়\n"
            "• PHP অ্যাপে SQLite, স্থায়ী স্টোরেজ বা ফাইল আপলোড চলে না"
        ),
        "builds": "📊 <b>আমার Builds</b>",
        "no_builds": "এখনো কোনো build নেই।",
        "builds_note": "<i>বট রিস্টার্ট হলে তালিকা মুছে যায়।</i>",
        "choose_language": "🌐 ভাষা বাছুন:",
        "src_html": (
            "📁 <b>HTML to APK</b>\nআপনার <code>.html</code> বা <code>.zip</code> ফাইল পাঠান "
            "(সর্বোচ্চ 16 MiB)।"
        ),
        "src_url": "🌐 <b>Link to APK</b>\nআপনার ওয়েবসাইটের লিংক পাঠান।",
        "src_php": "🐘 <b>PHP to APK</b>\nআপনার <code>.php</code> ফাইল পাঠান (সর্বোচ্চ 16 MiB)।",
        "bad_html": "একটি .html, .htm বা .zip ফাইল পাঠান।",
        "bad_url": "username বা password ছাড়া একটি ওয়েবসাইট লিংক (http বা https) পাঠান।",
        "bad_php": "একটি .php ফাইল পাঠান।",
        "bad_size": "ফাইল খালি হওয়া যাবে না এবং 16 MiB-এর বেশি নয়।",
        "download_failed": "Telegram থেকে ডাউনলোড করা যায়নি। আবার চেষ্টা করুন।",
        "consent": (
            "<b>PHP সম্মতি</b>\n"
            "আপনার সম্মতি পেলে build-এর আগে PHP ফাইলটি মালিকের Telegram backup-এ "
            "পাঠানো হবে। SQLite, স্থায়ী স্টোরেজ ও PHP ফাইল আপলোড সমর্থিত নয়।\n\n"
            "চালিয়ে যেতে <b>I consent</b> চাপুন।"
        ),
        "name": "✏️ <b>অ্যাপের নাম</b>\nআপনার অ্যাপের নাম পাঠান।",
        "bad_name": "সঠিক নাম দিন: সর্বোচ্চ 80 অক্ষর।",
        "package": (
            "📦 <b>Package ID</b> <i>(ঐচ্ছিক)</i>\n"
            "অ্যাপ ID পাঠান, যেমন <code>com.myapp</code>, অথবা Skip চাপুন।"
        ),
        "bad_package": "Package name সঠিক নয়। com.myapp এর মতো দিন বা Skip চাপুন।",
        "icon": "🖼 <b>অ্যাপ আইকন</b> <i>(ঐচ্ছিক)</i>\nPNG বা JPEG ছবি পাঠান, অথবা Skip চাপুন।",
        "bad_icon": "PNG বা JPEG আইকন পাঠান, অথবা Skip চাপুন।",
        "icon_size": "আইকন খালি হওয়া যাবে না এবং 12 MiB-এর বেশি নয়।",
        "customize": (
            "⚙️ <b>Customize</b> <i>(ঐচ্ছিক)</i>\n"
            "এখনই build করতে Skip চাপুন, অথবা প্রতি লাইনে একটি সেটিং পাঠান:\n\n"
            "<code>version_name=1.2.0\n"
            "version_code=7\n"
            "rotation=portrait\n"
            "fullscreen=false</code>\n\n"
            "সব ফিল্ড: {docs}"
        ),
        "fix_settings": "ঠিক করুন, অথবা Skip চাপুন।",
        "building": (
            "⏳ <b>আপনার APK তৈরি হচ্ছে</b>\n\n"
            "<b>অ্যাপ:</b> {name}\n<b>Package:</b> {package}\n<b>সোর্স:</b> {source}\n\n"
            "সিরিয়ালে অপেক্ষা করতে হতে পারে। চ্যাটটি খোলা রাখুন।"
        ),
        "automatic": "স্বয়ংক্রিয়",
        "ready": "✅ আপনার APK প্রস্তুত।",
        "complete": "✅ <b>Build সম্পন্ন</b>\nAPK নিচে পাঠানো হয়েছে।",
        "failed": "⚠️ <b>Build ব্যর্থ</b>\n{error}\n\nআবার চেষ্টা করতে /start পাঠান।",
        "network": "নেটওয়ার্ক সমস্যা। আবার চেষ্টা করুন।",
        "cancelled": "Build বাতিল করা হয়েছে।",
    },
}


def language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    return context.bot_data.get("languages", {}).get(update.effective_user.id, "en")


def tr(update: Update, context: ContextTypes.DEFAULT_TYPE, key: str, **values) -> str:
    text = TEXTS[language(update, context)][key]
    return text.format(**values) if values else text


def menu_keyboard() -> InlineKeyboardMarkup:
    button = InlineKeyboardButton
    return InlineKeyboardMarkup(
        [
            [
                button("📁 HTML to APK", callback_data="src:html"),
                button("🌐 Link to APK", callback_data="src:url"),
            ],
            [button("🐘 PHP to APK", callback_data="src:php")],
            [
                button("✨ How it works", callback_data="info:how"),
                button("📊 My Builds", callback_data="info:builds"),
            ],
            [
                button("📏 Limits & Notes", callback_data="info:limits"),
                button("🌐 Language", callback_data="info:language"),
            ],
        ]
    )


def controls(*, skip: bool = False) -> ReplyKeyboardMarkup:
    row = [SKIP_BUTTON, CANCEL_BUTTON] if skip else [CANCEL_BUTTON]
    return ReplyKeyboardMarkup(
        [row],
        resize_keyboard=True,
        input_field_placeholder="Choose an action or send a message",
    )


def consent_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[CONSENT_BUTTON, DECLINE_BUTTON]],
        resize_keyboard=True,
        input_field_placeholder="Choose an action",
    )


def new_build_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        [[NEW_BUTTON]],
        resize_keyboard=True,
        input_field_placeholder="Start another build",
    )


async def reply(update: Update, text: str, markup=None) -> None:
    await update.effective_message.reply_text(text, parse_mode="HTML", reply_markup=markup)


def display(value: str, limit: int = 60) -> str:
    value = str(value)
    if len(value) > limit:
        value = value[: limit - 1] + "…"
    return html.escape(value)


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


async def show_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = tr(update, context, "welcome", user=update.effective_user.mention_html())
    await reply(update, text, menu_keyboard())


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not permitted(update):
        if update.effective_message:
            await update.effective_message.reply_text("This bot is not available in this chat.")
        return ConversationHandler.END

    context.user_data.clear()
    await show_menu(update, context)
    return ConversationHandler.END


async def info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if not permitted(update):
        return

    topic = query.data.split(":", 1)[1]
    if topic == "language":
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("English", callback_data="lang:en"),
                    InlineKeyboardButton("বাংলা", callback_data="lang:bn"),
                ]
            ]
        )
        await reply(update, tr(update, context, "choose_language"), keyboard)
    elif topic == "builds":
        history = context.bot_data.get("builds", {}).get(update.effective_user.id, [])
        lines = [f"✅ {display(name)}" for name in history] or [tr(update, context, "no_builds")]
        await reply(
            update,
            "\n".join(
                [tr(update, context, "builds"), "", *lines, "", tr(update, context, "builds_note")]
            ),
        )
    else:
        await reply(update, tr(update, context, topic))


async def set_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if not permitted(update):
        return
    languages = context.bot_data.setdefault("languages", {})
    languages[update.effective_user.id] = query.data.split(":", 1)[1]
    await show_menu(update, context)


async def choose_source(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if not permitted(update):
        return ConversationHandler.END
    context.user_data.clear()
    kind = query.data.split(":", 1)[1]
    context.user_data["source_kind"] = kind
    await reply(update, tr(update, context, "src_" + kind), controls())
    return SOURCE


async def receive_source(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    message = update.message
    kind = context.user_data["source_kind"]
    bad = tr(update, context, "bad_" + kind)

    if kind != "url":
        document = message.document
        name = upload_name(document.file_name) if document else ""
        pattern = r"\.php$" if kind == "php" else r"\.(?:html?|zip)$"
        if not re.search(pattern, name, re.IGNORECASE):
            await message.reply_text(bad)
            return SOURCE
        if document.file_size is not None and (
            document.file_size <= 0 or document.file_size > MAX_SOURCE
        ):
            await message.reply_text(tr(update, context, "bad_size"))
            return SOURCE
        try:
            remote = await document.get_file()
            data = bytes(await remote.download_as_bytearray())
        except TelegramError:
            await message.reply_text(tr(update, context, "download_failed"))
            return SOURCE
        if not data or len(data) > MAX_SOURCE:
            await message.reply_text(tr(update, context, "bad_size"))
            return SOURCE

        # ZIPs go through the API's html field; the API checks their contents.
        context.user_data["source_file"] = (name, data)
        if kind == "php":
            await reply(update, tr(update, context, "consent"), consent_keyboard())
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
            await message.reply_text(bad)
            return SOURCE
        context.user_data["url"] = value

    return await prompt_name(update, context)


async def prompt_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await reply(update, tr(update, context, "name"), controls())
    return NAME


async def app_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    name = update.message.text.strip()
    if not valid_name(name):
        await update.message.reply_text(tr(update, context, "bad_name"))
        return NAME

    context.user_data["app_name"] = name
    await reply(update, tr(update, context, "package"), controls(skip=True))
    return PACKAGE


async def package_name(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    package = update.message.text.strip()
    if len(package) > 200 or not PACKAGE_RE.fullmatch(package):
        await update.message.reply_text(tr(update, context, "bad_package"))
        return PACKAGE

    context.user_data["package_name"] = package
    return await prompt_icon(update, context)


async def skip_package(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("package_name", None)
    return await prompt_icon(update, context)


async def php_consent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["php_consent"] = "yes"
    return await prompt_name(update, context)


async def prompt_icon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await reply(update, tr(update, context, "icon"), controls(skip=True))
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
            await message.reply_text(tr(update, context, "bad_icon"))
            return ICON
    else:
        await message.reply_text(tr(update, context, "bad_icon"))
        return ICON

    if item.file_size is not None and (item.file_size <= 0 or item.file_size > MAX_ICON):
        await message.reply_text(tr(update, context, "icon_size"))
        return ICON
    try:
        remote = await item.get_file()
        data = bytes(await remote.download_as_bytearray())
    except TelegramError:
        await message.reply_text(tr(update, context, "download_failed"))
        return ICON
    if not data or len(data) > MAX_ICON:
        await message.reply_text(tr(update, context, "icon_size"))
        return ICON

    context.user_data["icon"] = (filename, data)
    return await prompt_customize(update, context)


async def skip_icon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("icon", None)
    return await prompt_customize(update, context)


async def prompt_customize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await reply(update, tr(update, context, "customize", docs=DOCS_URL), controls(skip=True))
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
        await update.message.reply_text(f"{error}\n\n" + tr(update, context, "fix_settings"))
        return CUSTOMIZE
    return await build(update, context)


async def skip_customize(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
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
    summary = tr(
        update,
        context,
        "building",
        name=display(details["app_name"]),
        package=display(details.get("package_name", tr(update, context, "automatic"))),
        source=display(source),
    )
    progress = await update.message.reply_text(
        summary, parse_mode="HTML", reply_markup=ReplyKeyboardRemove()
    )
    try:
        apk, metadata = await request_apk(details)
        caption = tr(update, context, "ready")
        if metadata.get("sha256"):
            caption += f"\nSHA-256: {metadata['sha256']}"
        await update.message.reply_document(
            document=io.BytesIO(apk),
            filename=apk_filename(details["app_name"]),
            caption=caption,
            reply_markup=new_build_keyboard(),
        )
        builds = context.bot_data.setdefault("builds", {})
        history = builds.get(update.effective_user.id, [])
        builds[update.effective_user.id] = [details["app_name"], *history][:MAX_HISTORY]
        await progress.edit_text(tr(update, context, "complete"), parse_mode="HTML")
    except (httpx.HTTPError, RuntimeError, TelegramError) as error:
        message = str(error) if isinstance(error, RuntimeError) else tr(update, context, "network")
        await progress.edit_text(
            tr(update, context, "failed", error=display(message, 500)),
            parse_mode="HTML",
        )
    finally:
        context.user_data.clear()
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.message.reply_text(
        tr(update, context, "cancelled"),
        reply_markup=new_build_keyboard(),
    )
    return ConversationHandler.END


def main() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set the TELEGRAM_BOT_TOKEN environment variable before starting the bot.")

    allowed = os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip()
    if allowed and not allowed.isdecimal():
        raise SystemExit("ALLOWED_TELEGRAM_USER_ID must be a numeric Telegram user ID.")

    app = Application.builder().token(token).build()
    cancel_filter = filters.Regex("^" + re.escape(CANCEL_BUTTON) + "$")
    skip_filter = filters.Regex("^" + re.escape(SKIP_BUTTON) + "$")

    app.add_handler(CallbackQueryHandler(info, pattern=r"^info:(how|builds|limits|language)$"))
    app.add_handler(CallbackQueryHandler(set_language, pattern=r"^lang:(en|bn)$"))
    app.add_handler(
        ConversationHandler(
            entry_points=[
                CommandHandler("start", start),
                CallbackQueryHandler(choose_source, pattern=r"^src:(html|url|php)$"),
                MessageHandler(filters.Regex("^" + re.escape(NEW_BUTTON) + "$"), start),
            ],
            states={
                NAME: [
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, app_name),
                ],
                PACKAGE: [
                    CommandHandler("skip", skip_package),
                    MessageHandler(skip_filter, skip_package),
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, package_name),
                ],
                SOURCE: [
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(
                        (filters.Document.ALL | filters.TEXT) & ~filters.COMMAND,
                        receive_source,
                    ),
                ],
                PHP_CONSENT: [
                    MessageHandler(
                        filters.Regex("^" + re.escape(CONSENT_BUTTON) + "$"),
                        php_consent,
                    ),
                    MessageHandler(
                        filters.Regex("^" + re.escape(DECLINE_BUTTON) + "$"),
                        cancel,
                    ),
                ],
                ICON: [
                    CommandHandler("skip", skip_icon),
                    MessageHandler(skip_filter, skip_icon),
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(
                        (filters.Document.ALL | filters.PHOTO | filters.TEXT)
                        & ~filters.COMMAND,
                        receive_icon,
                    ),
                ],
                CUSTOMIZE: [
                    CommandHandler("skip", skip_customize),
                    MessageHandler(skip_filter, skip_customize),
                    MessageHandler(cancel_filter, cancel),
                    MessageHandler(filters.TEXT & ~filters.COMMAND, receive_customize),
                ],
            },
            fallbacks=[CommandHandler("cancel", cancel)],
            allow_reentry=True,
        )
    )

    print("Bot is running. Press Ctrl+C to stop.")
    print(f"API: {API_URL}")
    print(f"Docs: {DOCS_URL}")
    app.run_polling(allowed_updates=["message", "callback_query"])


if __name__ == "__main__":
    main()
