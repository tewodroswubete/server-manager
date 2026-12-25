from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from app.auth import get_current_admin, SECRET_KEY, ALGORITHM
from app.database import get_db, AuditLog
from app.notify import fire_event
from jose import JWTError, jwt
import docker, psutil, datetime, asyncio, threading, json

router = APIRouter()

def _write_audit(db: Session, action: str, target: str):
    db.add(AuditLog(
        telegram_id="dashboard", username="admin",
        action=action, target=target, details="via dashboard",
        timestamp=datetime.datetime.utcnow()
    ))
    db.commit()

def _verify_token_query(token: str) -> bool:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload.get("sub") is not None
    except JWTError:
        return False

@router.get("/api/containers")
async def list_containers(_=Depends(get_current_admin)):
    try:
        client = docker.from_env()
        result = []
        for c in client.containers.list(all=True):
            try:
                image = c.image.tags[0] if c.image.tags else "unknown"
            except Exception:
                image = "unknown"
            result.append({"name": c.name, "status": c.status, "image": image, "id": c.short_id})
        return result
    except Exception as e:
        return {"error": str(e)}

@router.get("/api/stats")
async def get_stats(_=Depends(get_current_admin)):
    cpu = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage('/')
    return {
        "cpu": cpu,
        "mem_percent": mem.percent,
        "mem_used_gb": round(mem.used / 1024**3, 1),
        "mem_total_gb": round(mem.total / 1024**3, 1),
        "disk_percent": disk.percent,
        "disk_used_gb": round(disk.used / 1024**3, 1),
        "disk_total_gb": round(disk.total / 1024**3, 1),
        "disk_free_gb": round(disk.free / 1024**3, 1)
    }

@router.get("/api/containers/{name}/logs")
async def container_logs(name: str, lines: int = 100, _=Depends(get_current_admin)):
    try:
        client = docker.from_env()
        c = client.containers.get(name)
        raw = c.logs(tail=lines, timestamps=True).decode("utf-8", errors="replace")
        return {"name": name, "status": c.status, "lines": [l for l in raw.splitlines() if l.strip()]}
    except Exception as e:
        return {"error": str(e)}

@router.get("/api/containers/{name}/logs/stream")
async def stream_logs(name: str, token: str = Query(...)):
    if not _verify_token_query(token):
        async def deny():
            yield "data: {\"error\": \"Unauthorized\"}\n\n"
        return StreamingResponse(deny(), media_type="text/event-stream")

    async def event_generator():
        loop = asyncio.get_event_loop()
        q: asyncio.Queue = asyncio.Queue()

        def producer():
            try:
                client = docker.from_env()
                c = client.containers.get(name)
                for line in c.logs(stream=True, follow=True, tail=50, timestamps=True):
                    text = line.decode("utf-8", errors="replace").rstrip()
                    if text:
                        loop.call_soon_threadsafe(q.put_nowait, text)
            except Exception as e:
                loop.call_soon_threadsafe(q.put_nowait, f"__ERROR__: {e}")
            loop.call_soon_threadsafe(q.put_nowait, None)

        t = threading.Thread(target=producer, daemon=True)
        t.start()

        try:
            while True:
                item = await asyncio.wait_for(q.get(), timeout=30.0)
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
                # keepalive comment every iteration
        except asyncio.TimeoutError:
            yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
    )

@router.post("/api/containers/{name}/start")
async def start_container(name: str, db: Session = Depends(get_db), _=Depends(get_current_admin)):
    try:
        docker.from_env().containers.get(name).start()
        _write_audit(db, "start_container", name)
        fire_event("container_started", f"▶️ *Container Started*\n`{name}` was started manually.")
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}

@router.post("/api/containers/{name}/stop")
async def stop_container(name: str, db: Session = Depends(get_db), _=Depends(get_current_admin)):
    try:
        docker.from_env().containers.get(name).stop()
        _write_audit(db, "stop_container", name)
        fire_event("container_stopped", f"⏹ *Container Stopped*\n`{name}` was stopped manually.")
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}

@router.post("/api/containers/{name}/restart")
async def restart_container(name: str, db: Session = Depends(get_db), _=Depends(get_current_admin)):
    try:
        docker.from_env().containers.get(name).restart()
        _write_audit(db, "restart_container", name)
        fire_event("container_restarted", f"🔄 *Container Restarted*\n`{name}` was restarted manually.")
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
