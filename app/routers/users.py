from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db, TelegramUser
from app.auth import get_current_admin
import json

router = APIRouter()

@router.get("/api/users")
async def list_users(db: Session = Depends(get_db), _=Depends(get_current_admin)):
    users = db.query(TelegramUser).order_by(TelegramUser.joined_at.desc()).all()
    return [{
        "id": u.id, "telegram_id": u.telegram_id, "first_name": u.first_name,
        "last_name": u.last_name, "username": u.username, "role": u.role,
        "is_active": u.is_active, "joined_at": str(u.joined_at), "last_seen": str(u.last_seen),
        "notify_events": json.loads(u.notify_events or "[]"),
        "assigned_containers": json.loads(u.assigned_containers or "[]")
    } for u in users]

@router.put("/api/users/{user_id}")
async def update_user(user_id: int, data: dict, db: Session = Depends(get_db), _=Depends(get_current_admin)):
    user = db.query(TelegramUser).filter_by(id=user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    allowed = ["role", "is_active", "assigned_servers", "assigned_containers", "notify_events"]
    for k, v in data.items():
        if k in allowed:
            if k in ["assigned_servers", "assigned_containers", "notify_events"]:
                setattr(user, k, json.dumps(v) if isinstance(v, list) else v)
            else:
                setattr(user, k, v)
    db.commit()
    return {"ok": True}

@router.delete("/api/users/{user_id}")
async def delete_user(user_id: int, db: Session = Depends(get_db), _=Depends(get_current_admin)):
    user = db.query(TelegramUser).filter_by(id=user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    db.delete(user)
    db.commit()
    return {"ok": True}
