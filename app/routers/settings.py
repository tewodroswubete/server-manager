from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.database import get_db, Setting
from app.auth import get_current_admin
from app.notify import fire_event

router = APIRouter()

@router.get("/api/settings")
async def get_settings(db: Session = Depends(get_db), _=Depends(get_current_admin)):
    settings = db.query(Setting).all()
    return {s.key: s.value for s in settings}

@router.put("/api/settings")
async def update_settings(data: dict, db: Session = Depends(get_db), _=Depends(get_current_admin)):
    for k, v in data.items():
        s = db.query(Setting).filter_by(key=k).first()
        if s:
            s.value = v
        else:
            db.add(Setting(key=k, value=v))
    db.commit()
    fire_event("settings_changed", "⚙️ *Settings Updated*\nDashboard settings were changed by the admin.")
    return {"ok": True}

@router.post("/api/settings/restart-bot")
async def restart_bot(db: Session = Depends(get_db), _=Depends(get_current_admin)):
    from app.main import bot_manager
    token_setting = db.query(Setting).filter_by(key="bot_token").first()
    token = token_setting.value if token_setting else None
    if not token:
        return {"ok": False, "error": "No bot token configured"}
    import asyncio
    asyncio.create_task(bot_manager.restart(token))
    return {"ok": True, "message": "Bot restarting..."}

@router.get("/api/settings/bot-status")
async def bot_status(_=Depends(get_current_admin)):
    from app.main import bot_manager
    return {"running": bot_manager.is_running}
