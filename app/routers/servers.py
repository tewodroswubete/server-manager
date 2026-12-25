from fastapi import APIRouter, Depends
from app.auth import get_current_admin

router = APIRouter()
