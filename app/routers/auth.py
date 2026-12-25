from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional
from app.database import get_db, AdminUser, pwd_context
from app.auth import verify_password, create_access_token, get_current_admin
from app.notify import fire_event

router = APIRouter()

class LoginRequest(BaseModel):
    username: str
    password: str

class ProfileRequest(BaseModel):
    current_password: str
    new_username: Optional[str] = None
    new_password: Optional[str] = None

@router.post("/api/auth/login")
async def login(data: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(AdminUser).filter_by(username=data.username, is_active=True).first()
    if not user or not verify_password(data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    token = create_access_token({"sub": user.username})
    fire_event("admin_login", f"🔐 *Admin Login*\nUser `{user.username}` logged into the dashboard.")
    return {"access_token": token, "token_type": "bearer"}

@router.get("/api/auth/me")
async def get_me(current_user: AdminUser = Depends(get_current_admin)):
    return {"username": current_user.username}

@router.put("/api/auth/profile")
async def update_profile(data: ProfileRequest, db: Session = Depends(get_db), current_user: AdminUser = Depends(get_current_admin)):
    if not verify_password(data.current_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    username_changed = False
    if data.new_username and data.new_username.strip() and data.new_username.strip() != current_user.username:
        new_username = data.new_username.strip()
        if db.query(AdminUser).filter_by(username=new_username).first():
            raise HTTPException(status_code=400, detail="Username already taken")
        current_user.username = new_username
        username_changed = True

    if data.new_password:
        if len(data.new_password) < 4:
            raise HTTPException(status_code=400, detail="Password must be at least 4 characters")
        current_user.hashed_password = pwd_context.hash(data.new_password)

    db.commit()
    changes = []
    if username_changed: changes.append("username")
    if data.new_password: changes.append("password")
    fire_event("admin_profile_changed", f"👤 *Admin Profile Changed*\nUpdated: {', '.join(changes)}")
    new_token = create_access_token({"sub": current_user.username}) if username_changed else None
    return {"ok": True, "username_changed": username_changed, "new_token": new_token}
