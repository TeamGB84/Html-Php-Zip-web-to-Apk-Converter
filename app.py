import os
import tempfile
import secrets

from fastapi import FastAPI, Request, HTTPException
from redis.asyncio import Redis
from telegram import Update
from telegram.ext import (
    Application,
    PicklePersistence,
    PersistenceInput,
)

from main import build_app

app = FastAPI()

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
REDIS_URL = os.environ["REDIS_URL"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]

redis = Redis.from_url(REDIS_URL)

STATE_KEY = "apkcreatorx:bot_state"


@app.get("/")
async def home():
    return {
        "status": "online",
        "service": "APK CreatorX Bot"
    }


@app.post("/webhook")
async def webhook(request: Request):
    secret = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token", ""
    )

    if not secrets.compare_digest(secret, WEBHOOK_SECRET):
        raise HTTPException(status_code=403)

    payload = await request.json()

    async with redis.lock(
        "apkcreatorx:processing",
        timeout=360,
        blocking_timeout=5
    ):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "bot_data.pickle")

            saved = await redis.get(STATE_KEY)

            if saved:
                with open(path, "wb") as f:
                    f.write(saved)

            persistence = PicklePersistence(
                filepath=path,
                store_data=PersistenceInput(
                    bot_data=True,
                    user_data=True,
                    chat_data=False,
                    callback_data=False
                )
            )

            bot = build_app(
                Application.builder()
                .token(TOKEN)
                .persistence(persistence)
            )

            async with bot:
                update = Update.de_json(payload, bot.bot)

                await bot.process_update(update)
                await bot.update_persistence()
                await persistence.flush()

                if os.path.exists(path):
                    with open(path, "rb") as f:
                        await redis.set(STATE_KEY, f.read())

    return {"ok": True}
