import asyncio
import logging

logger = logging.getLogger(__name__)

class BotManager:
    def __init__(self):
        self._app = None
        self._token = None

    async def start(self, token: str):
        if not token:
            logger.info("No bot token configured, bot not started")
            return
        if self._app:
            await self.stop()
        self._token = token
        try:
            from app.bot_handlers import setup_handlers
            from telegram.ext import Application
            self._app = Application.builder().token(token).build()
            setup_handlers(self._app)
            await self._app.initialize()
            await self._app.start()
            await self._app.updater.start_polling(drop_pending_updates=True)
            logger.info("Bot started successfully")
        except Exception as e:
            logger.error(f"Bot start failed: {e}")
            self._app = None

    async def stop(self):
        if self._app:
            try:
                await self._app.updater.stop()
                await self._app.stop()
                await self._app.shutdown()
            except Exception as e:
                logger.error(f"Bot stop error: {e}")
            self._app = None

    async def restart(self, new_token: str):
        await self.stop()
        await self.start(new_token)

    @property
    def is_running(self):
        return self._app is not None

bot_manager = BotManager()
