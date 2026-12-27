"""/promoads: the admin-only broadcast to every user of the bot.

The admin sends /promoads, then the post (anything Telegram can carry), checks it,
and taps Send. Posts are copied, so they arrive as the bot's own message;
forwarded posts are forwarded, so they keep their "Forwarded from" line.
"""

import asyncio
import os
from datetime import timedelta
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import ApplicationHandlerStop, ContextTypes

# Telegram allows a bot about 30 messages a second across all chats.
DELAY = 0.05

BUTTONS_HELP = (
    "Send the buttons, one row per line:\n\n"
    "Visit website - https://example.com\n"
    "Channel - https://t.me/yourchannel | Support - https://t.me/yourname\n\n"
    "Use | to put two buttons side by side."
)


def is_admin(update: Update) -> bool:
    admin = os.getenv("ADMIN_ID", "").strip()
    return (
        bool(admin)
        and update.effective_user is not None
        and str(update.effective_user.id) == admin
        and update.effective_chat is not None
        and update.effective_chat.type == "private"
    )


def remember(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Keep the ID of everyone who talks to the bot, so broadcasts can reach them."""
    user, chat = update.effective_user, update.effective_chat
    if user is None or chat is None or chat.type != "private":
        return
    context.bot_data.setdefault("subscribers", set()).add(user.id)
    context.bot_data.setdefault("blocked", set()).discard(user.id)


def recipients(bot_data: dict, admin_id: int) -> list[int]:
    # The other three stores cover users saved before broadcasts existed.
    everyone = set(bot_data.get("subscribers", ()))
    for key in ("users", "languages", "verified"):
        everyone.update(bot_data.get(key, ()))
    excluded = set(bot_data.get("blocked", ())) | set(bot_data.get("banned", ()))
    return sorted(everyone - excluded - {admin_id})


def parse_buttons(text: str) -> InlineKeyboardMarkup:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        row = []
        for item in line.split("|"):
            label, separator, url = item.strip().partition(" - ")
            label, url = label.strip(), url.strip()
            if "://" not in url:
                url = "https://" + url
            parsed = urlsplit(url)
            web = parsed.scheme in ("http", "https") and "." in (parsed.hostname or "")
            if not separator or not label or not (web or parsed.scheme == "tg") or " " in url:
                raise ValueError(f"Not a button: {item.strip()}")
            row.append(InlineKeyboardButton(label, url=url))
        rows.append(row)
    if not rows:
        raise ValueError("No buttons found.")
    return InlineKeyboardMarkup(rows)


async def deliver(bot, chat_id: int, draft: dict) -> None:
    source, ids = draft["chat_id"], sorted(draft["ids"])
    if len(ids) > 1:  # an album stays one album
        send = bot.forward_messages if draft["forwarded"] else bot.copy_messages
        await send(chat_id, source, ids)
    elif draft["forwarded"]:
        await bot.forward_message(chat_id, source, ids[0])
    else:
        # copyMessage drops inline buttons unless they are passed again.
        await bot.copy_message(chat_id, source, ids[0], reply_markup=draft["markup"])


def panel(context: ContextTypes.DEFAULT_TYPE, draft: dict, admin_id: int):
    total = len(recipients(context.bot_data, admin_id))
    rows = [[InlineKeyboardButton(f"📣 Send to {total} users", callback_data="promo:send")]]
    # A forwarded post or an album cannot be given new buttons.
    if not draft["forwarded"] and not draft["album"]:
        rows.append([InlineKeyboardButton("🔘 Add / replace buttons", callback_data="promo:buttons")])
    rows.append([InlineKeyboardButton("✖️ Cancel", callback_data="promo:cancel")])
    return "Your post is ready. Send it?", InlineKeyboardMarkup(rows)


async def broadcast(context: ContextTypes.DEFAULT_TYPE, admin_id: int, draft: dict, users: list) -> None:
    sent = blocked = failed = 0
    try:
        for user_id in users:
            try:
                try:
                    await deliver(context.bot, user_id, draft)
                except RetryAfter as error:
                    wait = error.retry_after
                    if isinstance(wait, timedelta):
                        wait = wait.total_seconds()
                    await asyncio.sleep(wait + 1)
                    await deliver(context.bot, user_id, draft)
                sent += 1
            except Forbidden:  # blocked the bot or deleted the account
                context.bot_data.setdefault("blocked", set()).add(user_id)
                blocked += 1
            except TelegramError as error:
                print(f"Broadcast to {user_id} failed: {error}")
                failed += 1
            await asyncio.sleep(DELAY * len(draft["ids"]))
    finally:
        context.bot_data.pop("broadcasting", None)
    await context.bot.send_message(
        admin_id,
        f"✅ Broadcast finished.\nDelivered: {sent}\nBlocked the bot: {blocked}\nFailed: {failed}",
    )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    admin_id = update.effective_user.id
    draft = context.user_data.get("promo")
    action = query.data.split(":", 1)[1]

    if action == "cancel":
        context.user_data.pop("promo", None)
        await query.answer()
        await query.edit_message_text("Broadcast cancelled.")
    elif not draft or not draft["ids"] or query.message.message_id != draft["panel_id"]:
        await query.answer("This draft has expired. Send /promoads again.", show_alert=True)
    elif action == "buttons":
        draft["await_buttons"] = True
        await query.answer()
        await query.message.reply_text(BUTTONS_HELP, disable_web_page_preview=True)
    elif context.bot_data.get("broadcasting"):
        await query.answer("A broadcast is still running. Try again when it finishes.", show_alert=True)
    else:
        users = recipients(context.bot_data, admin_id)
        context.user_data.pop("promo")
        await query.answer()
        if not users:
            await query.edit_message_text("There are no users to send to yet.")
            return
        context.bot_data["broadcasting"] = True
        await query.edit_message_text(f"📤 Sending to {len(users)} users…")
        # In the background, so the bot keeps answering everyone meanwhile.
        context.application.create_task(broadcast(context, admin_id, draft, users))


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    admin_id = update.effective_user.id
    draft = context.user_data["promo"]

    if draft.get("await_buttons"):
        try:
            markup = parse_buttons(message.text or "")
            # Preview first: Telegram rejects bad links here, before anyone gets them.
            await deliver(context.bot, admin_id, {**draft, "markup": markup})
        except (ValueError, BadRequest) as error:
            await message.reply_text(f"{error}\n\n{BUTTONS_HELP}", disable_web_page_preview=True)
            return
        draft.update(markup=markup, await_buttons=False)
    elif draft["ids"]:
        if draft["album"] and message.media_group_id == draft["album"]:
            draft["ids"].append(message.message_id)
        elif not message.media_group_id or message.media_group_id != draft["album"]:
            await message.reply_text(
                "One post per broadcast, so this message is not included. "
                "Send /promoads to start over."
            )
        return
    else:
        draft.update(
            chat_id=message.chat_id,
            ids=[message.message_id],
            album=message.media_group_id,
            forwarded=message.forward_origin is not None,
            markup=message.reply_markup,
        )

    text, keyboard = panel(context, draft, admin_id)
    sent = await message.reply_text(text, reply_markup=keyboard)
    draft["panel_id"] = sent.message_id


async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every other handler; stops the update when the broadcast used it."""
    remember(update, context)
    if not is_admin(update):
        return  # for everyone else /promoads does not exist

    query, message = update.callback_query, update.message
    if query:
        if not (query.data or "").startswith("promo:"):
            return
        await on_button(update, context)
    elif message:
        text = message.text or ""
        # A forwarded "/promoads" is content, not a command.
        command = (
            text.split()[0].split("@")[0].lower()
            if text.startswith("/") and message.forward_origin is None
            else ""
        )
        if command == "/promoads":
            context.user_data["promo"] = {"ids": []}
            await message.reply_text(
                "📣 Send me the post to broadcast: text, link, photo, file or any other "
                "message, with or without a caption. Forwarded messages work too.\n\n"
                "/cancel to stop."
            )
        elif "promo" not in context.user_data:
            return
        elif command == "/cancel":
            context.user_data.pop("promo")
            await message.reply_text("Broadcast cancelled.")
        elif command:
            context.user_data.pop("promo")  # any other command leaves the draft
            return
        else:
            await on_message(update, context)
    else:
        return
    raise ApplicationHandlerStop
