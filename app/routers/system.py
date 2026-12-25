from fastapi import APIRouter, Depends
from app.auth import get_current_admin
import asyncio, subprocess, os, logging, docker as docker_sdk

router = APIRouter()
logger = logging.getLogger(__name__)

REPO_PATH = "/host/repo"
CONTAINER_NAME = "server_manager"

def _read_version(path: str) -> str:
    try:
        with open(path) as f:
            return f.read().strip()
    except Exception:
        return "unknown"

def _git(cmd: list) -> str:
    try:
        r = subprocess.run(["git", "-C", REPO_PATH] + cmd,
                           capture_output=True, text=True, timeout=15)
        return r.stdout.strip()
    except Exception:
        return ""

@router.get("/api/system/info")
async def system_info(_=Depends(get_current_admin)):
    version = _read_version(os.path.join(REPO_PATH, "VERSION")) or _read_version("/app/VERSION")
    local_hash = _git(["rev-parse", "--short", "HEAD"])
    update_available = False
    remote_hash = ""
    try:
        subprocess.run(
            ["git", "-C", REPO_PATH, "fetch", "origin", "main"],
            capture_output=True, text=True, timeout=15
        )
        full_local  = _git(["rev-parse", "HEAD"])
        full_remote = _git(["rev-parse", "origin/main"])
        if full_local and full_remote:
            update_available = full_local != full_remote
            remote_hash = full_remote[:7]
    except Exception:
        pass
    return {
        "version": version,
        "commit": local_hash,
        "update_available": update_available,
        "remote_commit": remote_hash,
    }

@router.post("/api/system/update")
async def system_update(_=Depends(get_current_admin)):
    asyncio.create_task(_perform_update())
    return {"ok": True, "message": "Update started — server will restart in ~20 seconds."}

async def _perform_update():
    await asyncio.sleep(2)
    try:
        # 1. Pull latest code (updates /app/app live via volume mount)
        result = subprocess.run(
            ["git", "-C", REPO_PATH, "pull", "--ff-only"],
            capture_output=True, text=True, timeout=60
        )
        logger.info(f"git pull: {result.stdout.strip() or result.stderr.strip()}")

        # 2. Restart the container.
        # Docker daemon receives the restart command before our process is killed,
        # then handles the restart independently. The updated files in /app/app
        # (from the host volume mount) are picked up on restart.
        client = docker_sdk.from_env()
        container = client.containers.get(CONTAINER_NAME)
        container.restart(timeout=5)
        logger.info("restart command sent to Docker daemon")
    except Exception as e:
        logger.error(f"Update failed: {e}")
