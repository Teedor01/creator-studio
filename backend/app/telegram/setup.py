from __future__ import annotations

import asyncio
import sys

from ..config import get_settings
from .bot import TelegramBot


async def main(base: str) -> int:
    st = get_settings()
    if not (st.bot_token and st.webhook_secret and st.telegram_mini_app_url):
        print("Set TELEGRAM_BOT_TOKEN, TELEGRAM_WEBHOOK_SECRET and TELEGRAM_MINI_APP_URL first.")
        return 2
    bot = TelegramBot(st.bot_token, st.telegram_api_base)
    try:
        await bot.set_webhook(base.rstrip("/") + "/api/telegram/webhook", st.webhook_secret)
        await bot.set_commands()
        await bot.set_menu_button(st.telegram_mini_app_url)
    finally:
        await bot.aclose()
    print("Webhook, commands and menu button registered.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].startswith("https://"):
        print("usage: python -m app.telegram.setup https://your-domain.example")
        sys.exit(2)
    sys.exit(asyncio.run(main(sys.argv[1])))
