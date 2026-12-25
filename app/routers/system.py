from fastapi import APIRouter, Depends
from app.auth import get_current_admin
import asyncio, subprocess, os, logging, docker as docker_sdk

router = APIRouter()
logger = logging.getLogger(__name__)

REPO_PATH = "/host/repo"
IMAGE_NAME = "tewodroswubet/server-manager:latest"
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
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip()
    except Exception:
        return ""

@router.get("/api/system/info")
async def system_info(_=Depends(get_current_admin)):
    # Version from the host repo (live) or baked-in fallback
    version = _read_version(os.path.join(REPO_PATH, "VERSION")) or _read_version("/app/VERSION")
    local_hash  = _git(["rev-parse", "--short", "HEAD"])
    remote_hash = ""
    update_available = False
    try:
        fetch = subprocess.run(
            ["git", "-C", REPO_PATH, "fetch", "origin", "main", "--dry-run"],
            capture_output=True, text=True, timeout=10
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
    return {"ok": True, "message": "Update started — server will restart in ~15 seconds."}

async def _perform_update():
    await asyncio.sleep(2)
    try:
        # 1. Git pull to update static files and VERSION
        subprocess.run(["git", "-C", REPO_PATH, "pull", "--ff-only"],
                       capture_output=True, text=True, timeout=60)
        logger.info("git pull done")

        # 2. Pull new Docker image
        client = docker_sdk.from_env()
        client.images.pull(IMAGE_NAME)
        logger.info("docker pull done")

        # 3. Recreate container with new image using low-level API
        api = docker_sdk.APIClient(base_url="unix:///var/run/docker.sock")
        info = api.inspect_container(CONTAINER_NAME)
        api.stop(CONTAINER_NAME, timeout=10)
        api.remove_container(CONTAINER_NAME)
        new_c = api.create_container(
            image=IMAGE_NAME,
            name=CONTAINER_NAME,
            environment=info["Config"]["Env"],
            host_config=info["HostConfig"],
            labels=info["Config"].get("Labels"),
        )
        api.start(new_c["Id"])
        logger.info("container recreated with new image")
    except Exception as e:
        logger.error(f"Update failed: {e}")
