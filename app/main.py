import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from app.database import init_db, SessionLocal, Setting
from app.bot_manager import bot_manager
from app.monitor import monitor_loop
from app.routers import auth, users, settings, containers, audit, servers, server_logs, ssh_keys, system

logging.basicConfig(level=logging.INFO)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    db = SessionLocal()
    token_setting = db.query(Setting).filter_by(key="bot_token").first()
    token = token_setting.value if token_setting and token_setting.value else None
    db.close()
    if token:
        await bot_manager.start(token)
    monitor_task = asyncio.create_task(monitor_loop(bot_manager))
    yield
    monitor_task.cancel()
    await bot_manager.stop()

app = FastAPI(lifespan=lifespan, title="Server Manager")

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(settings.router)
app.include_router(containers.router)
app.include_router(audit.router)
app.include_router(servers.router)
app.include_router(server_logs.router)
app.include_router(ssh_keys.router)
app.include_router(system.router)

app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/api/health")
async def health():
    return {"status": "ok"}

@app.get("/")
async def root():
    return FileResponse("app/static/index.html")
