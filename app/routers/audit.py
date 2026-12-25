from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.database import get_db, AuditLog
from app.auth import get_current_admin

router = APIRouter()

@router.get("/api/audit")
async def get_audit(limit: int = 100, db: Session = Depends(get_db), _=Depends(get_current_admin)):
    logs = db.query(AuditLog).order_by(AuditLog.timestamp.desc()).limit(limit).all()
    return [{"id": l.id, "telegram_id": l.telegram_id, "username": l.username,
             "action": l.action, "target": l.target, "details": l.details,
             "timestamp": str(l.timestamp)} for l in logs]
