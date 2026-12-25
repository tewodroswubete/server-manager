import os
from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker
from passlib.context import CryptContext
import datetime

SQLALCHEMY_DATABASE_URL = "sqlite:////data/server_manager.db"
engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

class AdminUser(Base):
    __tablename__ = "admin_users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    is_active = Column(Boolean, default=True)

class TelegramUser(Base):
    __tablename__ = "telegram_users"
    id = Column(Integer, primary_key=True, index=True)
    telegram_id = Column(String, unique=True, index=True)
    first_name = Column(String)
    last_name = Column(String, nullable=True)
    username = Column(String, nullable=True)
    role = Column(String, default="viewer")
    is_active = Column(Boolean, default=True)
    assigned_servers = Column(Text, default="[]")
    assigned_containers = Column(Text, default="[]")
    notify_events = Column(Text, default='["container_down","container_up","high_cpu","high_mem","low_disk"]')
    joined_at = Column(DateTime, default=datetime.datetime.utcnow)
    last_seen = Column(DateTime, default=datetime.datetime.utcnow)

class Server(Base):
    __tablename__ = "servers"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    host = Column(String)
    ssh_port = Column(Integer, default=22)
    ssh_user = Column(String, default="root")
    ssh_password = Column(String, nullable=True)
    ssh_key = Column(Text, nullable=True)
    is_local = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

class Setting(Base):
    __tablename__ = "settings"
    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, unique=True, index=True)
    value = Column(Text, nullable=True)

class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True, index=True)
    telegram_id = Column(String, nullable=True)
    username = Column(String, nullable=True)
    action = Column(String)
    target = Column(String, nullable=True)
    details = Column(Text, nullable=True)
    timestamp = Column(DateTime, default=datetime.datetime.utcnow)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    admin_user = os.environ.get("ADMIN_USER", "admin")
    admin_pass = os.environ.get("ADMIN_PASS", "admin")
    if not db.query(AdminUser).first():
        db.add(AdminUser(username=admin_user, hashed_password=pwd_context.hash(admin_pass), is_active=True))
    if not db.query(Server).filter_by(is_local=True).first():
        db.add(Server(name="Local", host="localhost", is_local=True, is_active=True))
    for key in ["bot_token", "super_admin_telegram_id", "alert_cpu_threshold", "alert_mem_threshold", "alert_disk_threshold", "server_name"]:
        if not db.query(Setting).filter_by(key=key).first():
            defaults = {"alert_cpu_threshold": "85", "alert_mem_threshold": "90", "alert_disk_threshold": "10"}
            db.add(Setting(key=key, value=defaults.get(key)))
    db.commit()
    db.close()
