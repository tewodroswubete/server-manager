import asyncio
import logging
import docker
import psutil
from app.database import SessionLocal, Setting
from app.bot_handlers import send_alert_to_all

logger = logging.getLogger(__name__)

container_states = {}

def get_setting(key: str, default=None):
    db = SessionLocal()
    try:
        s = db.query(Setting).filter_by(key=key).first()
        return s.value if s and s.value else default
    finally:
        db.close()

async def monitor_loop(bot_manager):
    global container_states
    alert_sent = {"cpu": False, "mem": False, "disk": False}

    while True:
        try:
            await asyncio.sleep(30)

            if not bot_manager.is_running:
                continue

            bot = bot_manager._app.bot

            try:
                client = docker.from_env()
                containers = client.containers.list(all=True)
                for c in containers:
                    name = c.name
                    status = c.status
                    prev = container_states.get(name)
                    if prev and prev == "running" and status in ("exited", "dead", "stopped"):
                        await send_alert_to_all(bot, "container_down",
                            f"🚨 *Container Down*\n`{name}` changed from running → `{status}`")
                    elif prev and prev in ("exited", "dead", "stopped") and status == "running":
                        await send_alert_to_all(bot, "container_up",
                            f"✅ *Container Up*\n`{name}` is now running")
                    container_states[name] = status
            except Exception as e:
                logger.error(f"Docker monitor error: {e}")

            try:
                cpu_threshold = float(get_setting("alert_cpu_threshold", "85"))
                mem_threshold = float(get_setting("alert_mem_threshold", "90"))
                disk_threshold = float(get_setting("alert_disk_threshold", "10"))

                cpu = psutil.cpu_percent(interval=1)
                mem = psutil.virtual_memory().percent
                disk_free_pct = 100 - psutil.disk_usage('/').percent

                if cpu > cpu_threshold and not alert_sent["cpu"]:
                    await send_alert_to_all(bot, "high_cpu",
                        f"⚠️ *High CPU*\nCPU usage: `{cpu:.1f}%` (threshold: {cpu_threshold}%)")
                    alert_sent["cpu"] = True
                elif cpu <= cpu_threshold:
                    alert_sent["cpu"] = False

                if mem > mem_threshold and not alert_sent["mem"]:
                    await send_alert_to_all(bot, "high_mem",
                        f"⚠️ *High Memory*\nRAM usage: `{mem:.1f}%` (threshold: {mem_threshold}%)")
                    alert_sent["mem"] = True
                elif mem <= mem_threshold:
                    alert_sent["mem"] = False

                if disk_free_pct < disk_threshold and not alert_sent["disk"]:
                    await send_alert_to_all(bot, "low_disk",
                        f"⚠️ *Low Disk Space*\nFree disk: `{disk_free_pct:.1f}%` (threshold: {disk_threshold}%)")
                    alert_sent["disk"] = True
                elif disk_free_pct >= disk_threshold:
                    alert_sent["disk"] = False

            except Exception as e:
                logger.error(f"Resource monitor error: {e}")

        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Monitor loop error: {e}")
