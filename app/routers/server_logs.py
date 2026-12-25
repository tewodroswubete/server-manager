from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from app.auth import get_current_admin
from app.routers.containers import _verify_token_query
import asyncio, subprocess, os, json, threading

router = APIRouter()

LOG_SOURCES = {
    "syslog":  ["/host/var/log/syslog", "/host/var/log/messages"],
    "auth":    ["/host/var/log/auth.log", "/host/var/log/secure"],
    "kern":    ["/host/var/log/kern.log"],
    "dmesg":   ["/host/var/log/dmesg"],
}

def resolve_log_path(source: str):
    for p in LOG_SOURCES.get(source, []):
        if os.path.exists(p):
            return p
    return None

@router.get("/api/server-logs")
async def get_server_logs(source: str = "syslog", lines: int = 100, _=Depends(get_current_admin)):
    path = resolve_log_path(source)
    if not path:
        return {"error": f"Log '{source}' not available on this server", "lines": []}
    try:
        result = subprocess.run(
            ["tail", "-n", str(min(lines, 2000)), path],
            capture_output=True, text=True, timeout=10
        )
        log_lines = [l for l in result.stdout.splitlines() if l.strip()]
        return {"source": source, "path": path, "lines": log_lines}
    except Exception as e:
        return {"error": str(e), "lines": []}

@router.get("/api/server-logs/stream")
async def stream_server_log(source: str = "syslog", token: str = Query(...)):
    if not _verify_token_query(token):
        async def deny():
            yield 'data: {"error":"Unauthorized"}\n\n'
        return StreamingResponse(deny(), media_type="text/event-stream")

    path = resolve_log_path(source)

    async def event_generator():
        if not path:
            yield f"data: {json.dumps('[ERROR] Log source not found on this server')}\n\n"
            return

        loop = asyncio.get_event_loop()
        q: asyncio.Queue = asyncio.Queue()

        def producer():
            try:
                proc = subprocess.Popen(
                    ["tail", "-f", "-n", "50", path],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
                for line in proc.stdout:
                    text = line.decode("utf-8", errors="replace").rstrip()
                    if text:
                        loop.call_soon_threadsafe(q.put_nowait, text)
            except Exception as e:
                loop.call_soon_threadsafe(q.put_nowait, f"[ERROR] {e}")
            loop.call_soon_threadsafe(q.put_nowait, None)

        threading.Thread(target=producer, daemon=True).start()

        try:
            while True:
                item = await asyncio.wait_for(q.get(), timeout=30.0)
                if item is None:
                    break
                yield f"data: {json.dumps(item)}\n\n"
        except asyncio.TimeoutError:
            yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}
    )
