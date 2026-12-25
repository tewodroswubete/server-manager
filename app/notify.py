import json
import asyncio
import logging
from app.database import SessionLocal, TelegramUser

logger = logging.getLogger(__name__)

# These events are only sent to superadmin users regardless of who subscribed
SUPERADMIN_ONLY = {
    "ssh_key_added", "ssh_key_removed", "ssh_key_toggled",
    "admin_login", "admin_profile_changed", "settings_changed",
}

async def _send(bot, event_type: str, message: str):
    db = SessionLocal()
    try:
        users = db.query(TelegramUser).filter_by(is_active=True).all()
        for user in users:
            if event_type in SUPERADMIN_ONLY and user.role != "superadmin":
                continue
            subscribed = json.loads(user.notify_events or "[]")
            if event_type in subscribed:
                try:
                    await bot.send_message(chat_id=user.telegram_id, text=message, parse_mode="Markdown")
                except Exception:
                    pass
    finally:
        db.close()

def fire_event(event_type: str, message: str):
    """Schedule a notification without blocking the caller."""
    try:
        from app.main import bot_manager
        if not bot_manager.is_running or not bot_manager._app:
            return
        bot = bot_manager._app.bot
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.create_task(_send(bot, event_type, message))
    except Exception as e:
        logger.debug(f"fire_event error: {e}")
