# 🖥️ Server Manager

A self-hosted DevOps dashboard + Telegram bot for managing Docker containers on any Linux server.

## Features

- 📊 **Dashboard** — real-time CPU, memory, disk stats
- 🐳 **Container management** — start / stop / restart / logs (with live streaming)
- 🤖 **Telegram bot** — manage containers and receive alerts from your phone
- 👥 **User roles** — Superadmin, Admin, DevOps, Developer, Viewer
- 🔔 **Alerts** — CPU, memory, disk threshold notifications via Telegram
- 📋 **Audit log** — every action tracked

## Requirements

- Linux server
- [Docker](https://docs.docker.com/engine/install/)
- [Docker Compose](https://docs.docker.com/compose/install/)

## Install (3 steps)

```bash
# 1. Clone
git clone https://github.com/YOUR_USERNAME/server-manager.git
cd server-manager

# 2. Run setup
bash setup.sh

# 3. Open dashboard → Settings → paste your Telegram bot token
```

The setup script will ask for:
- **Port** (default: `2030`)
- **Admin username** (default: `admin`)
- **Admin password** (default: `admin`)

Just press `Enter` to accept defaults.

## Telegram Bot Setup

1. Create a bot: Telegram → **@BotFather** → `/newbot` → copy the token
2. Open the dashboard → **Settings** → paste the token → **Save**
3. Get your Telegram ID from **@userinfobot** → paste as Super Admin ID → **Save**
4. Start the bot: Telegram → `/start` on your bot

## Default Login

| Field    | Value   |
|----------|---------|
| Username | `admin` |
| Password | `admin` |

Change these during setup or in the dashboard after login.

## Useful Commands

```bash
# View logs
docker logs server_manager -f

# Restart
docker compose restart

# Stop
docker compose down

# Update
git pull && docker compose build && docker compose up -d
```

## Roles

| Role       | Dashboard | Start/Stop | Alerts |
|------------|-----------|------------|--------|
| Superadmin | ✅ Full    | ✅         | ✅     |
| Admin      | ✅ Full    | ✅         | ✅     |
| DevOps     | ✅         | ✅         | ✅     |
| Developer  | ✅ Read    | ❌         | ✅     |
| Viewer     | ✅ Read    | ❌         | ❌     |

## License

MIT
