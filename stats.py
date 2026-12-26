"""The My Builds and Global Stats screens."""

import asyncio
import html
import time
from datetime import datetime, timezone

import httpx

from texts import TEXTS

STATUS_API = "https://api.apkcreatorx.cv/api/status"
WEBSITE_URL = "https://apkcreatorx.cv/"
# The API's Cloudflare Worker creation time, as published by status.apkcreatorx.cv.
CREATED = datetime(2026, 11, 6, 4, 39, 5, tzinfo=timezone.utc).timestamp()

LOG_SIZE = 5
NUMBERS = "❶❷❸❹❺"
SOURCES = {"url": "🌐 Link", "html": "📁 HTML", "zip": "🗜 ZIP", "php": "🐘 PHP"}
EVENTS = {"success": "✅", "started": "🔨", "queued": "🕓", "failed": "❌", "cancelled": "🚫", "expired": "⌛"}


def when(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%d %b %Y, %H:%M")


def size(count: int) -> str:
    return f"{count / 1024:.1f} KB" if count < 1024 * 1024 else f"{count / 1024 / 1024:.1f} MB"


def stars(done: int, total: int) -> str:
    if not total:
        return "—"
    percent = round(done * 100 / total)
    filled = min(5, percent // 20)
    return "⭐" * filled + "☆" * (5 - filled) + f"  <b>{percent}%</b>"


def row(icon: str, label: str, value) -> str:
    return f"{icon} <b>{label}</b>   {value}"


def section(title: str, lines: list[str]) -> str:
    return f"{title}\n<blockquote expandable>" + "\n".join(lines) + "</blockquote>"


def profile(bot_data: dict, user_id: int) -> dict:
    """The stored record for one user, created on first contact."""
    return bot_data.setdefault("users", {}).setdefault(
        user_id,
        {"since": time.time(), "total": 0, "completed": 0, "failed": 0,
         "max_speed": None, "fastest": None, "log": []},
    )


def record(bot_data: dict, user_id: int, *, name: str, kind: str, filename: str,
           seconds: float, bytes_: int = 0, ok: bool) -> None:
    user = profile(bot_data, user_id)
    user["total"] += 1
    user["completed" if ok else "failed"] += 1
    if ok:
        speed = bytes_ / 1024 / 1024 / max(seconds, 0.001)
        user["max_speed"] = max(speed, user["max_speed"] or 0)
        user["fastest"] = min(seconds, user["fastest"] or seconds)
    entry = {"name": name, "kind": kind, "filename": filename, "seconds": seconds,
             "bytes": bytes_, "ok": ok, "at": time.time()}
    user["log"] = [entry, *user["log"]][:LOG_SIZE]


def my_builds(code: str, user, data: dict) -> list[str]:
    """Blocks of the My Builds card; `user` is the Telegram user."""
    t = TEXTS[code]
    log = data["log"]
    last = log[0] if log else None
    username = f"@{html.escape(user.username)}" if user.username else "—"
    fastest = f"{data['fastest']:.1f}s" if data["fastest"] is not None else "—"
    speed = f"{data['max_speed']:.2f} MB/s" if data["max_speed"] is not None else "—"

    info = section(f"👤 <b>{t['user_info']}</b>", [
        row("👤", t["name"], user.mention_html()),
        row("🔗", t["username"], username),
        row("🆔", t["user_id"], f"<code>{user.id}</code>"),
        row("📅", t["member_since"], when(data["since"])),
    ])
    numbers = section(f"📈 <b>{t['statistics']}</b>", [
        row("🚀", t["total_builds"], data["total"]),
        row("✅", t["completed"], data["completed"]),
        row("❌", t["failed_count"], data["failed"]),
        row("🏆", t["rating"], stars(data["completed"], data["total"])),
        row("⚡", t["max_speed"], speed),
        row("⏱", t["fastest"], fastest),
        row("🏷", t["last_app"], html.escape(last["name"][:40]) if last else "—"),
        row("🕐", t["last_build"], when(last["at"]) if last else "—"),
    ])
    if not log:
        return [info, numbers, f"<i>{t['no_builds']}</i>"]

    entries = []
    for number, item in zip(NUMBERS, log):
        mark, state = ("✨", t["done"]) if item["ok"] else ("⚠️", t["failed_state"])
        details = [SOURCES[item["kind"]]]
        if item["ok"]:
            details.append(size(item["bytes"]))
        details += [f"{item['seconds']:.1f}s", when(item["at"])]
        entries.append(
            f"{number} {mark} <b>{html.escape(item['name'][:40])}</b> <i>{state}</i>\n"
            f"     <i>{' · '.join(details)}</i>\n"
            f"     <code>{html.escape(item['filename'][:60])}</code>"
        )
    live = section(f"🧾 <b>{t['live_log']}</b> <i>({t['latest'].format(n=len(log))})</i>", entries)
    return [info, numbers, live, f"<i>{t['builds_footer']}</i>"]


async def fetch_global() -> dict:
    """Live server numbers, ping and website reachability. Raises on a bad status reply."""
    async with httpx.AsyncClient(timeout=8.0) as client:

        async def status():
            response = await client.get(STATUS_API)
            response.raise_for_status()
            return response.json()

        async def ping():
            try:
                started = time.monotonic()
                (await client.get(f"{STATUS_API}/ping")).raise_for_status()
                return round((time.monotonic() - started) * 1000)
            except httpx.HTTPError:
                return None

        async def website():
            try:
                return (await client.get(WEBSITE_URL, follow_redirects=True)).is_success
            except httpx.HTTPError:
                return False

        data = await status()
        data["ping"], data["website"] = await asyncio.gather(ping(), website())
    return data


def global_stats(code: str, data: dict) -> list[str]:
    """Blocks of the Global Stats card. Raises KeyError/TypeError on unexpected data."""
    t = TEXTS[code]
    metrics, queue, now = data["metrics"], data["queue"], data["serverTime"] / 1000
    recent = [e for e in metrics.get("recent", []) if e.get("event") in EVENTS]
    last_api = next(
        (e for e in reversed(recent)
         if e["event"] == "success" and e.get("source") == "api" and "durationMs" in e),
        None,
    )

    overview = section(f"📊 <b>{t['overview']}</b>", [
        row("🎂", t["site_age"], t["days"].format(n=max(0, int((now - CREATED) // 86400)))),
        row("📅", t["worker_created"], when(CREATED)),
        row("🛰", t["tracking_since"], when(metrics["since"] / 1000)),
        row("🚀", t["submitted"], f"{metrics['submitted']:,}"),
        row("✅", t["successful"], f"{metrics['success']:,}"),
        row("❌", t["failed_count"], f"{metrics['failed']:,}"),
        row("🚫", t["cancelled"], f"{metrics['cancelled']:,}"),
        row("🏆", t["rating"], stars(metrics["success"], metrics["submitted"])),
    ])
    health = section(f"💚 <b>{t['health']}</b>", [
        row("🌐", t["website"], t["reachable"] if data["website"] else t["unreachable"]),
        row("📡", t["api_ping"], f"{data['ping']} ms" if data["ping"] is not None else "—"),
        row("⏳", t["queue_label"],
            (t["active"] if queue["active"] else t["idle"]) + " · " + t["waiting"].format(n=queue["waiting"])),
        row("⚡", t["last_api"], f"{last_api['durationMs'] / 1000:.2f} s" if last_api else "—"),
        row("🕐", t["updated"], when(now)),
    ])
    entries = []
    for event in reversed(recent[-10:]):
        line = f"{EVENTS[event['event']]} <b>{event['event']}</b> · {'API' if event.get('source') == 'api' else 'Web'}"
        if "durationMs" in event:
            line += f" · {event['durationMs'] / 1000:.2f}s"
        entries.append(f"{line}\n     <i>{when(event['at'] / 1000)}</i>")

    blocks = [f"<i>{t['global_intro']}</i>", overview, health]
    if entries:
        title = f"🧾 <b>{t['recent']}</b> <i>({t['latest'].format(n=len(entries))})</i>"
        blocks.append(section(title, entries))
    return [*blocks, f"<i>{t['global_note']}</i>"]
