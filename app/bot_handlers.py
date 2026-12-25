import json
import logging
import datetime
import os
import docker
import psutil
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
from app.database import SessionLocal, TelegramUser, AuditLog, Setting
from app.routers.ssh_keys import read_all_keys, write_all_keys, _parse_line

logger = logging.getLogger(__name__)

SERVER_URL = os.environ.get('SERVER_URL', '').rstrip('/')

def get_server_name() -> str:
    return get_setting_val("server_name") or "Server Manager"

ROLE_HIERARCHY = ["viewer", "developer", "devops", "admin", "superadmin"]
ROLE_EMOJI = {"superadmin": "👑", "admin": "🔑", "devops": "🛠", "developer": "💻", "viewer": "👁"}

def has_permission(role: str, required: str) -> bool:
    if role not in ROLE_HIERARCHY or required not in ROLE_HIERARCHY:
        return False
    return ROLE_HIERARCHY.index(role) >= ROLE_HIERARCHY.index(required)

def get_docker_client():
    try:
        return docker.from_env()
    except Exception:
        return None

def get_setting_val(key: str, default=None):
    db = SessionLocal()
    try:
        s = db.query(Setting).filter_by(key=key).first()
        return s.value if s and s.value else default
    finally:
        db.close()

def set_setting_val(key: str, value: str):
    db = SessionLocal()
    try:
        s = db.query(Setting).filter_by(key=key).first()
        if s:
            s.value = value
        else:
            db.add(Setting(key=key, value=value))
        db.commit()
    finally:
        db.close()

def get_or_create_user(telegram_user) -> TelegramUser:
    db = SessionLocal()
    try:
        user = db.query(TelegramUser).filter_by(telegram_id=str(telegram_user.id)).first()
        is_new = False
        if not user:
            is_new = True
            user = TelegramUser(
                telegram_id=str(telegram_user.id),
                first_name=telegram_user.first_name or "",
                last_name=telegram_user.last_name,
                username=telegram_user.username,
                role="viewer"
            )
            db.add(user)
        else:
            user.last_seen = datetime.datetime.utcnow()
            user.first_name = telegram_user.first_name or ""
            user.last_name = telegram_user.last_name
            user.username = telegram_user.username
        db.commit()
        db.refresh(user)
        user._is_new = is_new
        return user
    finally:
        db.close()

def log_audit(telegram_id, username, action, target=None, details=None):
    db = SessionLocal()
    try:
        db.add(AuditLog(telegram_id=str(telegram_id), username=username or "", action=action, target=target, details=details))
        db.commit()
    finally:
        db.close()

def get_main_keyboard(role: str) -> InlineKeyboardMarkup:
    buttons = []
    buttons.append([
        InlineKeyboardButton("📦 Containers", callback_data="container_list"),
        InlineKeyboardButton("📊 Stats", callback_data="show_stats")
    ])
    if has_permission(role, "devops"):
        buttons.append([InlineKeyboardButton("📋 Logs", callback_data="logs_menu")])
    if has_permission(role, "superadmin"):
        buttons.append([
            InlineKeyboardButton("👥 Users", callback_data="users_list"),
            InlineKeyboardButton("⚙️ Settings", callback_data="settings_menu")
        ])
        buttons.append([InlineKeyboardButton("🔐 SSH Keys", callback_data="ssh_keys_list")])
    buttons.append([InlineKeyboardButton("🔔 My Alerts", callback_data="my_alerts")])
    return InlineKeyboardMarkup(buttons)

# ─── /start ───────────────────────────────────────────────────────────────────
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tg_user = update.effective_user
    db_user = get_or_create_user(tg_user)
    is_new = getattr(db_user, '_is_new', False)

    if is_new:
        db = SessionLocal()
        try:
            superadmins = db.query(TelegramUser).filter_by(role="superadmin", is_active=True).all()
            name = f"{tg_user.first_name or ''} {tg_user.last_name or ''}".strip()
            handle = f"@{tg_user.username}" if tg_user.username else f"ID:{tg_user.id}"
            for sa in superadmins:
                try:
                    await context.bot.send_message(
                        chat_id=sa.telegram_id,
                        text=(f"🖥️ *{get_server_name()}* — New user joined\n\n"
                              f"👤 {name} ({handle})\n"
                              f"Telegram ID: `{tg_user.id}`\n\nRole: *Viewer* (default)\n"
                              f"Change at: {SERVER_URL or 'the dashboard'}"),
                        parse_mode="Markdown"
                    )
                except Exception:
                    pass
        finally:
            db.close()

    role = db_user.role
    emoji = ROLE_EMOJI.get(role, "👤")
    text = (f"🖥️ *{get_server_name()}*\n\n"
            f"Welcome, *{tg_user.first_name or 'there'}*! {emoji}\n"
            f"Role: *{role.capitalize()}*\n\nWhat would you like to do?")
    await update.message.reply_text(text, reply_markup=get_main_keyboard(role), parse_mode="Markdown")

async def main_menu_back(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    role = db_user.role
    emoji = ROLE_EMOJI.get(role, "👤")
    text = (f"🖥️ *{get_server_name()}*\n\n"
            f"Welcome, *{update.effective_user.first_name or 'there'}*! {emoji}\n"
            f"Role: *{role.capitalize()}*\n\nWhat would you like to do?")
    await query.edit_message_text(text, reply_markup=get_main_keyboard(role), parse_mode="Markdown")

# ─── CONTAINERS ───────────────────────────────────────────────────────────────
async def show_containers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    client = get_docker_client()
    if not client:
        await query.edit_message_text("❌ Cannot connect to Docker.")
        return
    try:
        containers = client.containers.list(all=True)
        assigned = json.loads(db_user.assigned_containers or "[]")
        buttons = []
        for c in containers:
            if db_user.role == "developer" and assigned and c.name not in assigned:
                continue
            icon = "🟢" if c.status == "running" else "🔴"
            buttons.append([InlineKeyboardButton(f"{icon} {c.name}", callback_data=f"container_action_{c.name}")])
        buttons.append([InlineKeyboardButton("🔙 Main Menu", callback_data="main_menu")])
        await query.edit_message_text("📦 *Containers:*", reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")
    except Exception as e:
        await query.edit_message_text(f"❌ Error: {e}")

async def container_action_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    container_name = query.data[len("container_action_"):]
    client = get_docker_client()
    try:
        c = client.containers.get(container_name)
        status = c.status
        icon = "🟢" if status == "running" else "🔴"
    except Exception:
        await query.edit_message_text("❌ Container not found.")
        return

    buttons = []
    if has_permission(db_user.role, "devops"):
        row = []
        if status != "running":
            row.append(InlineKeyboardButton("▶ Start", callback_data=f"c_start_{container_name}"))
        if status == "running":
            row.append(InlineKeyboardButton("⏹ Stop", callback_data=f"c_stop_ask_{container_name}"))
        row.append(InlineKeyboardButton("🔄 Restart", callback_data=f"c_restart_{container_name}"))
        if row:
            buttons.append(row)
        buttons.append([InlineKeyboardButton("📋 Logs", callback_data=f"c_logs_{container_name}")])
    buttons.append([InlineKeyboardButton("🔙 Back", callback_data="container_list")])

    await query.edit_message_text(
        f"{icon} *{container_name}*\nStatus: `{status}`",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

async def container_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "devops"):
        await query.answer("⛔ No permission.", show_alert=True); return
    name = query.data[len("c_start_"):]
    try:
        get_docker_client().containers.get(name).start()
        log_audit(db_user.telegram_id, db_user.username, "start_container", name)
        await query.edit_message_text(f"▶ *{name}* started successfully.", parse_mode="Markdown")
    except Exception as e:
        await query.edit_message_text(f"❌ Error: {e}")

async def container_stop_ask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "devops"):
        await query.answer("⛔ No permission.", show_alert=True); return
    name = query.data[len("c_stop_ask_"):]
    buttons = [[
        InlineKeyboardButton("✅ Yes, Stop", callback_data=f"c_stop_confirm_{name}"),
        InlineKeyboardButton("❌ Cancel", callback_data=f"container_action_{name}")
    ]]
    await query.edit_message_text(f"⚠️ Stop *{name}*?\nThis will stop the container.", reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")

async def container_stop_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    name = query.data[len("c_stop_confirm_"):]
    try:
        get_docker_client().containers.get(name).stop()
        log_audit(db_user.telegram_id, db_user.username, "stop_container", name)
        await query.edit_message_text(f"⏹ *{name}* stopped.", parse_mode="Markdown")
    except Exception as e:
        await query.edit_message_text(f"❌ Error: {e}")

async def container_restart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "devops"):
        await query.answer("⛔ No permission.", show_alert=True); return
    name = query.data[len("c_restart_"):]
    try:
        get_docker_client().containers.get(name).restart()
        log_audit(db_user.telegram_id, db_user.username, "restart_container", name)
        await query.edit_message_text(f"🔄 *{name}* restarted.", parse_mode="Markdown")
    except Exception as e:
        await query.edit_message_text(f"❌ Error: {e}")

async def container_logs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "devops"):
        await query.answer("⛔ No permission.", show_alert=True); return
    name = query.data[len("c_logs_"):]
    try:
        c = get_docker_client().containers.get(name)
        logs = c.logs(tail=50).decode("utf-8", errors="replace")
        if len(logs) > 3800:
            logs = "...(truncated)\n" + logs[-3800:]
        text = f"📋 *{name}* — last 50 lines:\n```\n{logs}\n```"
        buttons = [[InlineKeyboardButton("🔙 Back", callback_data=f"container_action_{name}")]]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")
    except Exception as e:
        await query.edit_message_text(f"❌ Error: {e}")

async def logs_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "devops"):
        await query.answer("⛔ No permission.", show_alert=True); return
    client = get_docker_client()
    if not client:
        await query.edit_message_text("❌ Cannot connect to Docker."); return
    containers = client.containers.list(all=True)
    buttons = []
    for c in containers:
        icon = "🟢" if c.status == "running" else "🔴"
        buttons.append([InlineKeyboardButton(f"{icon} {c.name}", callback_data=f"c_logs_{c.name}")])
    buttons.append([InlineKeyboardButton("🔙 Main Menu", callback_data="main_menu")])
    await query.edit_message_text("📋 *Select container for logs:*", reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")

# ─── STATS ────────────────────────────────────────────────────────────────────
async def show_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    cpu = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage('/')
    client = get_docker_client()
    running = stopped = 0
    if client:
        for c in client.containers.list(all=True):
            if c.status == "running": running += 1
            else: stopped += 1
    text = (
        f"📊 *{get_server_name()} — Stats*\n\n"
        f"🖥 CPU:  `{cpu:.1f}%`\n"
        f"💾 RAM:  `{mem.percent:.1f}%` ({mem.used//1024**3}GB / {mem.total//1024**3}GB)\n"
        f"💽 Disk: `{disk.percent:.1f}%` used — {disk.free//1024**3}GB free\n\n"
        f"📦 Containers: 🟢 {running} running  🔴 {stopped} stopped"
    )
    buttons = [[InlineKeyboardButton("🔄 Refresh", callback_data="show_stats"),
                InlineKeyboardButton("🔙 Main Menu", callback_data="main_menu")]]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")

# ─── ALERTS ───────────────────────────────────────────────────────────────────
ALERT_GROUPS = [
    ("📡 System Monitor", [
        ("container_down",      "Container Down",       False),
        ("container_up",        "Container Up",         False),
        ("high_cpu",            "High CPU",             False),
        ("high_mem",            "High Memory",          False),
        ("low_disk",            "Low Disk Space",       False),
    ]),
    ("📦 Container Actions", [
        ("container_started",   "Container Started",    False),
        ("container_stopped",   "Container Stopped",    False),
        ("container_restarted", "Container Restarted",  False),
    ]),
    ("🔐 Security & Admin", [
        ("ssh_key_added",         "SSH Key Added",        True),
        ("ssh_key_removed",       "SSH Key Removed",      True),
        ("ssh_key_toggled",       "SSH Key Block/Unblock",True),
        ("admin_login",           "Admin Login",          True),
        ("admin_profile_changed", "Admin Profile Changed",True),
        ("settings_changed",      "Settings Changed",     True),
    ]),
]

async def my_alerts(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    is_superadmin = has_permission(db_user.role, "superadmin")
    subscribed = json.loads(db_user.notify_events or "[]")
    buttons = []
    for group_label, events in ALERT_GROUPS:
        group_btns = []
        for ev, label, superadmin_only in events:
            if superadmin_only and not is_superadmin:
                continue
            is_on = ev in subscribed
            group_btns.append(InlineKeyboardButton(
                f"{'✅' if is_on else '❌'} {label}",
                callback_data=f"alert_toggle_{ev}"
            ))
        if group_btns:
            buttons.append([InlineKeyboardButton(f"── {group_label} ──", callback_data="noop")])
            for btn in group_btns:
                buttons.append([btn])
    buttons.append([InlineKeyboardButton("🔙 Main Menu", callback_data="main_menu")])
    text = "🔔 *Notification Settings*\nTap to toggle each alert:"
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")

async def alert_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    event = query.data[len("alert_toggle_"):]
    db = SessionLocal()
    try:
        u = db.query(TelegramUser).filter_by(telegram_id=str(update.effective_user.id)).first()
        events = json.loads(u.notify_events or "[]")
        if event in events:
            events.remove(event)
        else:
            events.append(event)
        u.notify_events = json.dumps(events)
        db.commit()
    finally:
        db.close()
    await my_alerts(update, context)

# ─── USERS (superadmin only) ──────────────────────────────────────────────────
async def users_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    db = SessionLocal()
    try:
        users = db.query(TelegramUser).order_by(TelegramUser.joined_at.desc()).all()
        buttons = []
        for u in users:
            emoji = ROLE_EMOJI.get(u.role, "👤")
            active_icon = "✅" if u.is_active else "🚫"
            name = f"{u.first_name or ''} {u.last_name or ''}".strip() or u.telegram_id
            handle = f"@{u.username}" if u.username else u.telegram_id
            buttons.append([InlineKeyboardButton(
                f"{active_icon} {emoji} {name} ({handle})",
                callback_data=f"user_detail_{u.telegram_id}"
            )])
        buttons.append([InlineKeyboardButton("🔙 Main Menu", callback_data="main_menu")])
        count = len(users)
        await query.edit_message_text(
            f"👥 *Users* ({count} total)\nTap a user to manage:",
            reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
        )
    finally:
        db.close()

async def user_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    tg_id = query.data[len("user_detail_"):]
    db = SessionLocal()
    try:
        u = db.query(TelegramUser).filter_by(telegram_id=tg_id).first()
        if not u:
            await query.edit_message_text("❌ User not found."); return
        name = f"{u.first_name or ''} {u.last_name or ''}".strip() or "Unknown"
        handle = f"@{u.username}" if u.username else "no username"
        emoji = ROLE_EMOJI.get(u.role, "👤")
        status = "✅ Active" if u.is_active else "🚫 Banned"
        text = (
            f"👤 *User Details*\n\n"
            f"Name: *{name}*\n"
            f"Handle: `{handle}`\n"
            f"Telegram ID: `{tg_id}`\n"
            f"Role: {emoji} *{u.role.capitalize()}*\n"
            f"Status: {status}\n"
            f"Joined: {str(u.joined_at)[:16]}\n"
            f"Last seen: {str(u.last_seen)[:16]}"
        )
        buttons = [
            [InlineKeyboardButton("👑 Superadmin", callback_data=f"user_role_{tg_id}_superadmin"),
             InlineKeyboardButton("🔑 Admin", callback_data=f"user_role_{tg_id}_admin")],
            [InlineKeyboardButton("🛠 DevOps", callback_data=f"user_role_{tg_id}_devops"),
             InlineKeyboardButton("💻 Developer", callback_data=f"user_role_{tg_id}_developer")],
            [InlineKeyboardButton("👁 Viewer", callback_data=f"user_role_{tg_id}_viewer")],
            [InlineKeyboardButton(
                "🚫 Ban User" if u.is_active else "✅ Unban User",
                callback_data=f"user_toggle_active_{tg_id}"
            )],
            [InlineKeyboardButton("🔙 Back to Users", callback_data="users_list")]
        ]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")
    finally:
        db.close()

async def user_set_role(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    parts = query.data[len("user_role_"):].rsplit("_", 1)
    tg_id, new_role = parts[0], parts[1]
    db = SessionLocal()
    try:
        u = db.query(TelegramUser).filter_by(telegram_id=tg_id).first()
        if not u:
            await query.edit_message_text("❌ User not found."); return
        old_role = u.role
        u.role = new_role
        db.commit()
        log_audit(db_user.telegram_id, db_user.username, "change_role", tg_id, f"{old_role} → {new_role}")
        await query.answer(f"✅ Role changed to {new_role}", show_alert=True)
        # Notify the user about their role change
        emoji = ROLE_EMOJI.get(new_role, "👤")
        try:
            await context.bot.send_message(
                chat_id=tg_id,
                text=f"🔔 Your role has been updated to {emoji} *{new_role.capitalize()}*\n\nSend /start to refresh your menu.",
                parse_mode="Markdown"
            )
        except Exception:
            pass
    finally:
        db.close()
    # Refresh user detail view
    query.data = f"user_detail_{tg_id}"
    await user_detail(update, context)

async def user_toggle_active(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    tg_id = query.data[len("user_toggle_active_"):]
    db = SessionLocal()
    try:
        u = db.query(TelegramUser).filter_by(telegram_id=tg_id).first()
        if not u:
            await query.edit_message_text("❌ User not found."); return
        u.is_active = not u.is_active
        db.commit()
        action = "unban_user" if u.is_active else "ban_user"
        log_audit(db_user.telegram_id, db_user.username, action, tg_id)
        status = "unbanned ✅" if u.is_active else "banned 🚫"
        await query.answer(f"User {status}", show_alert=True)
    finally:
        db.close()
    # Refresh user detail view
    query.data = f"user_detail_{tg_id}"
    await user_detail(update, context)

# ─── SETTINGS (superadmin only) ───────────────────────────────────────────────
async def settings_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return

    cpu_t = get_setting_val("alert_cpu_threshold", "85")
    mem_t = get_setting_val("alert_mem_threshold", "90")
    disk_t = get_setting_val("alert_disk_threshold", "10")
    token = get_setting_val("bot_token", "")
    token_display = f"`{token[:8]}...{token[-4:]}`" if token and len(token) > 12 else "❌ Not set"

    text = (
        f"⚙️ *Bot Settings*\n\n"
        f"🤖 Bot Token: {token_display}\n\n"
        f"🔔 *Alert Thresholds:*\n"
        f"🖥 CPU:  `>{cpu_t}%`\n"
        f"💾 RAM:  `>{mem_t}%`\n"
        f"💽 Disk: `<{disk_t}%` free\n"
    )

    buttons = [
        [InlineKeyboardButton("🖥 CPU Threshold", callback_data="settings_cpu"),
         InlineKeyboardButton("💾 RAM Threshold", callback_data="settings_mem")],
        [InlineKeyboardButton("💽 Disk Threshold", callback_data="settings_disk")],
        [InlineKeyboardButton("🔄 Restart Bot", callback_data="settings_restart_bot")],
        [InlineKeyboardButton("🔙 Main Menu", callback_data="main_menu")]
    ]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")

async def settings_cpu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    current = get_setting_val("alert_cpu_threshold", "85")
    buttons = [
        [InlineKeyboardButton("70%", callback_data="settings_set_cpu_70"),
         InlineKeyboardButton("75%", callback_data="settings_set_cpu_75"),
         InlineKeyboardButton("80%", callback_data="settings_set_cpu_80")],
        [InlineKeyboardButton("85%", callback_data="settings_set_cpu_85"),
         InlineKeyboardButton("90%", callback_data="settings_set_cpu_90"),
         InlineKeyboardButton("95%", callback_data="settings_set_cpu_95")],
        [InlineKeyboardButton("🔙 Back", callback_data="settings_menu")]
    ]
    await query.edit_message_text(
        f"🖥 *CPU Alert Threshold*\nCurrent: `{current}%`\nSelect new threshold:",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

async def settings_mem(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    current = get_setting_val("alert_mem_threshold", "90")
    buttons = [
        [InlineKeyboardButton("70%", callback_data="settings_set_mem_70"),
         InlineKeyboardButton("75%", callback_data="settings_set_mem_75"),
         InlineKeyboardButton("80%", callback_data="settings_set_mem_80")],
        [InlineKeyboardButton("85%", callback_data="settings_set_mem_85"),
         InlineKeyboardButton("90%", callback_data="settings_set_mem_90"),
         InlineKeyboardButton("95%", callback_data="settings_set_mem_95")],
        [InlineKeyboardButton("🔙 Back", callback_data="settings_menu")]
    ]
    await query.edit_message_text(
        f"💾 *RAM Alert Threshold*\nCurrent: `{current}%`\nSelect new threshold:",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

async def settings_disk(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    current = get_setting_val("alert_disk_threshold", "10")
    buttons = [
        [InlineKeyboardButton("5%", callback_data="settings_set_disk_5"),
         InlineKeyboardButton("10%", callback_data="settings_set_disk_10"),
         InlineKeyboardButton("15%", callback_data="settings_set_disk_15")],
        [InlineKeyboardButton("20%", callback_data="settings_set_disk_20"),
         InlineKeyboardButton("25%", callback_data="settings_set_disk_25"),
         InlineKeyboardButton("30%", callback_data="settings_set_disk_30")],
        [InlineKeyboardButton("🔙 Back", callback_data="settings_menu")]
    ]
    await query.edit_message_text(
        f"💽 *Disk Free Alert Threshold*\nCurrent: `<{current}%` free\nAlert when free disk drops below:",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

async def settings_set_threshold(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    # pattern: settings_set_{cpu|mem|disk}_{value}
    parts = query.data[len("settings_set_"):].rsplit("_", 1)
    metric, value = parts[0], parts[1]
    key_map = {"cpu": "alert_cpu_threshold", "mem": "alert_mem_threshold", "disk": "alert_disk_threshold"}
    key = key_map.get(metric)
    if key:
        set_setting_val(key, value)
        log_audit(db_user.telegram_id, db_user.username, f"set_{metric}_threshold", value)
        await query.answer(f"✅ {metric.upper()} threshold set to {value}%", show_alert=True)
    # Go back to settings menu
    query.data = "settings_menu"
    await settings_menu(update, context)

async def settings_restart_bot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("🔄 Restarting bot...", show_alert=True)
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    token = get_setting_val("bot_token")
    if not token:
        await query.edit_message_text("❌ No bot token configured. Set it in the dashboard.")
        return
    log_audit(db_user.telegram_id, db_user.username, "restart_bot")
    from app.main import bot_manager
    import asyncio
    asyncio.create_task(bot_manager.restart(token))
    await query.edit_message_text(
        "🔄 *Bot restarting...*\nSend /start in a few seconds to reconnect.",
        parse_mode="Markdown"
    )

# ─── SSH KEYS (superadmin only) ───────────────────────────────────────────────
def _fmt_key_label(k: dict) -> str:
    label = k.get("comment") or "(no label)"
    ktype = k.get("type", "")
    icon = "🟢" if k.get("enabled") else "🔴"
    return f"{icon} {label} [{ktype}]"

async def ssh_keys_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    keys = read_all_keys()
    buttons = []
    for k in keys:
        buttons.append([InlineKeyboardButton(_fmt_key_label(k), callback_data=f"ssh_key_detail_{k['id']}")])
    buttons.append([InlineKeyboardButton("➕ Add New Key", callback_data="ssh_key_add_start")])
    buttons.append([InlineKeyboardButton("🔙 Main Menu", callback_data="main_menu")])
    total = len(keys)
    active = sum(1 for k in keys if k["enabled"])
    await query.edit_message_text(
        f"🔐 *SSH Authorized Keys*\n{total} key(s) — {active} active\n\nTap a key to manage:",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

async def ssh_key_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    key_id = query.data[len("ssh_key_detail_"):]
    keys = read_all_keys()
    k = next((x for x in keys if x["id"] == key_id), None)
    if not k:
        await query.edit_message_text("❌ Key not found."); return
    status = "🟢 Active" if k["enabled"] else "🔴 Disabled"
    text = (
        f"🔐 *SSH Key Details*\n\n"
        f"Label: *{k['comment'] or '(no label)'}*\n"
        f"Type: `{k['type']}`\n"
        f"Key: `{k['key_preview']}`\n"
        f"Status: {status}"
    )
    toggle_label = "🔴 Block Access" if k["enabled"] else "🟢 Allow Access"
    buttons = [
        [InlineKeyboardButton(toggle_label, callback_data=f"ssh_key_toggle_{key_id}")],
        [InlineKeyboardButton("🗑 Remove Key", callback_data=f"ssh_key_remove_ask_{key_id}")],
        [InlineKeyboardButton("🔙 Back to Keys", callback_data="ssh_keys_list")],
    ]
    await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown")

async def ssh_key_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    key_id = query.data[len("ssh_key_toggle_"):]
    keys = read_all_keys()
    for k in keys:
        if k["id"] == key_id:
            k["enabled"] = not k["enabled"]
            new_state = k["enabled"]
            break
    else:
        await query.answer("Key not found.", show_alert=True); return
    write_all_keys(keys)
    log_audit(db_user.telegram_id, db_user.username, "ssh_key_toggle", key_id,
              f"{'enabled' if new_state else 'disabled'}")
    await query.answer(f"Key {'enabled ✅' if new_state else 'disabled 🔴'}", show_alert=True)
    query.data = f"ssh_key_detail_{key_id}"
    await ssh_key_detail(update, context)

async def ssh_key_remove_ask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    key_id = query.data[len("ssh_key_remove_ask_"):]
    keys = read_all_keys()
    k = next((x for x in keys if x["id"] == key_id), None)
    label = k["comment"] or k["key_preview"] if k else key_id
    buttons = [[
        InlineKeyboardButton("✅ Yes, Remove", callback_data=f"ssh_key_remove_confirm_{key_id}"),
        InlineKeyboardButton("❌ Cancel", callback_data=f"ssh_key_detail_{key_id}")
    ]]
    await query.edit_message_text(
        f"⚠️ Remove SSH key *{label}*?\nThe user will lose server access immediately.",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

async def ssh_key_remove_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    key_id = query.data[len("ssh_key_remove_confirm_"):]
    keys = read_all_keys()
    new_keys = [k for k in keys if k["id"] != key_id]
    write_all_keys(new_keys)
    log_audit(db_user.telegram_id, db_user.username, "ssh_key_remove", key_id)
    await query.answer("Key removed.", show_alert=True)
    query.data = "ssh_keys_list"
    await ssh_keys_list(update, context)

async def ssh_key_add_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        await query.answer("⛔ Superadmin only.", show_alert=True); return
    context.user_data["awaiting_ssh_key"] = True
    buttons = [[InlineKeyboardButton("❌ Cancel", callback_data="ssh_key_add_cancel")]]
    await query.edit_message_text(
        "🔐 *Add SSH Key*\n\nPlease send the full SSH public key as a text message.\n\n"
        "_Example:_ `ssh-ed25519 AAAAC3Nza... user@host`",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

async def ssh_key_add_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data.pop("awaiting_ssh_key", None)
    query.data = "ssh_keys_list"
    await ssh_keys_list(update, context)

async def handle_ssh_key_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("awaiting_ssh_key"):
        return
    db_user = get_or_create_user(update.effective_user)
    if not has_permission(db_user.role, "superadmin"):
        return
    context.user_data.pop("awaiting_ssh_key", None)
    raw = (update.message.text or "").strip()
    p = _parse_line(raw)
    if not p:
        await update.message.reply_text(
            "❌ Invalid SSH public key format.\n\nExpected: `ssh-ed25519 AAAA... comment`",
            parse_mode="Markdown"
        )
        return
    keys = read_all_keys()
    if any(k["id"] == p["id"] for k in keys):
        await update.message.reply_text("⚠️ This key already exists in authorized_keys.")
        return
    keys.append({
        "id": p["id"],
        "type": p["key_type"],
        "comment": p["comment"],
        "key_preview": p["key_b64"][:24] + "..." + p["key_b64"][-8:],
        "full_key": p["full_key"],
        "enabled": True,
    })
    write_all_keys(keys)
    log_audit(db_user.telegram_id, db_user.username, "ssh_key_add", p["id"], p["comment"])
    buttons = [[InlineKeyboardButton("🔐 Back to SSH Keys", callback_data="ssh_keys_list")]]
    await update.message.reply_text(
        f"✅ SSH key added successfully!\n\nType: `{p['key_type']}`\nLabel: `{p['comment'] or '(none)'}`",
        reply_markup=InlineKeyboardMarkup(buttons), parse_mode="Markdown"
    )

# ─── HANDLER REGISTRATION ─────────────────────────────────────────────────────
def setup_handlers(app: Application):
    app.add_handler(CommandHandler("start", cmd_start))

    # Main nav
    app.add_handler(CallbackQueryHandler(main_menu_back, pattern="^main_menu$"))

    # Containers
    app.add_handler(CallbackQueryHandler(show_containers, pattern="^container_list$"))
    app.add_handler(CallbackQueryHandler(container_action_menu, pattern="^container_action_"))
    app.add_handler(CallbackQueryHandler(container_start, pattern="^c_start_"))
    app.add_handler(CallbackQueryHandler(container_stop_ask, pattern="^c_stop_ask_"))
    app.add_handler(CallbackQueryHandler(container_stop_confirm, pattern="^c_stop_confirm_"))
    app.add_handler(CallbackQueryHandler(container_restart, pattern="^c_restart_"))
    app.add_handler(CallbackQueryHandler(container_logs, pattern="^c_logs_"))
    app.add_handler(CallbackQueryHandler(logs_menu, pattern="^logs_menu$"))

    # Stats
    app.add_handler(CallbackQueryHandler(show_stats, pattern="^show_stats$"))

    # Alerts
    app.add_handler(CallbackQueryHandler(my_alerts, pattern="^my_alerts$"))
    app.add_handler(CallbackQueryHandler(alert_toggle, pattern="^alert_toggle_"))

    # Users (superadmin)
    app.add_handler(CallbackQueryHandler(users_list, pattern="^users_list$"))
    app.add_handler(CallbackQueryHandler(user_detail, pattern="^user_detail_"))
    app.add_handler(CallbackQueryHandler(user_set_role, pattern="^user_role_"))
    app.add_handler(CallbackQueryHandler(user_toggle_active, pattern="^user_toggle_active_"))

    # Settings (superadmin)
    app.add_handler(CallbackQueryHandler(settings_menu, pattern="^settings_menu$"))
    app.add_handler(CallbackQueryHandler(settings_cpu, pattern="^settings_cpu$"))
    app.add_handler(CallbackQueryHandler(settings_mem, pattern="^settings_mem$"))
    app.add_handler(CallbackQueryHandler(settings_disk, pattern="^settings_disk$"))
    app.add_handler(CallbackQueryHandler(settings_set_threshold, pattern="^settings_set_"))
    app.add_handler(CallbackQueryHandler(settings_restart_bot, pattern="^settings_restart_bot$"))

    # Noop (section headers in alerts)
    app.add_handler(CallbackQueryHandler(lambda u, c: u.callback_query.answer(), pattern="^noop$"))

    # SSH Keys (superadmin)
    app.add_handler(CallbackQueryHandler(ssh_keys_list, pattern="^ssh_keys_list$"))
    app.add_handler(CallbackQueryHandler(ssh_key_detail, pattern="^ssh_key_detail_"))
    app.add_handler(CallbackQueryHandler(ssh_key_toggle, pattern="^ssh_key_toggle_"))
    app.add_handler(CallbackQueryHandler(ssh_key_remove_ask, pattern="^ssh_key_remove_ask_"))
    app.add_handler(CallbackQueryHandler(ssh_key_remove_confirm, pattern="^ssh_key_remove_confirm_"))
    app.add_handler(CallbackQueryHandler(ssh_key_add_start, pattern="^ssh_key_add_start$"))
    app.add_handler(CallbackQueryHandler(ssh_key_add_cancel, pattern="^ssh_key_add_cancel$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_ssh_key_message))

async def send_alert_to_all(bot, event_type: str, message: str):
    db = SessionLocal()
    try:
        users = db.query(TelegramUser).filter_by(is_active=True).all()
        for user in users:
            events = json.loads(user.notify_events or "[]")
            if event_type in events:
                try:
                    await bot.send_message(chat_id=user.telegram_id, text=message, parse_mode="Markdown")
                except Exception:
                    pass
    finally:
        db.close()
