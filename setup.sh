#!/bin/bash
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'

echo ""
echo -e "${BOLD}${BLUE}╔════════════════════════════════════════╗${NC}"
echo -e "${BOLD}${BLUE}║      🖥️  Server Manager — Setup         ║${NC}"
echo -e "${BOLD}${BLUE}╚════════════════════════════════════════╝${NC}"
echo ""

# ── Check Docker ────────────────────────────────────────────
if ! command -v docker &>/dev/null; then
    echo -e "${RED}✗ Docker is not installed on this server.${NC}"
    echo -e "  Install it first: https://docs.docker.com/engine/install/"
    exit 1
fi
echo -e "${GREEN}✓ Docker found$(docker --version | grep -oP '[\d.]+ ')${NC}"

if ! docker compose version &>/dev/null 2>&1; then
    echo -e "${RED}✗ Docker Compose plugin is not installed.${NC}"
    echo -e "  Install it: https://docs.docker.com/compose/install/"
    exit 1
fi
echo -e "${GREEN}✓ Docker Compose found${NC}"
echo ""

# ── Port ────────────────────────────────────────────────────
while true; do
    read -p "$(echo -e "${CYAN}Dashboard port [default: 2030]: ${NC}")" PORT
    PORT=${PORT:-2030}
    if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
        echo -e "${RED}  Invalid port number. Try again.${NC}"; continue
    fi
    if ss -tlnp 2>/dev/null | grep -q ":${PORT} "; then
        echo -e "${RED}  ✗ Port ${PORT} is already in use. Choose another.${NC}"; continue
    fi
    echo -e "${GREEN}  ✓ Port ${PORT} is free${NC}"
    break
done

# ── Admin credentials ───────────────────────────────────────
read -p "$(echo -e "${CYAN}Admin username [default: admin]: ${NC}")" ADMIN_USER
ADMIN_USER=${ADMIN_USER:-admin}

read -s -p "$(echo -e "${CYAN}Admin password [default: admin]: ${NC}")" ADMIN_PASS
echo ""
ADMIN_PASS=${ADMIN_PASS:-admin}

# ── Write .env ──────────────────────────────────────────────
cat > .env <<EOF
PORT=${PORT}
ADMIN_USER=${ADMIN_USER}
ADMIN_PASS=${ADMIN_PASS}
EOF

echo ""
echo -e "${YELLOW}  Building Docker image...${NC}"
docker compose build --quiet

echo -e "${YELLOW}  Starting service...${NC}"
docker compose up -d

# ── Health check ────────────────────────────────────────────
echo -e "${YELLOW}  Waiting for service to be ready...${NC}"
READY=0
for i in $(seq 1 30); do
    if curl -sf "http://localhost:${PORT}/api/health" >/dev/null 2>&1; then
        READY=1; break
    fi
    sleep 2
done

if [ "$READY" -eq 0 ]; then
    echo -e "${RED}  Service did not start in time. Check logs with: docker logs server_manager${NC}"
    exit 1
fi

# ── Get server IP ───────────────────────────────────────────
SERVER_IP=$(curl -s --max-time 5 ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')

echo ""
echo -e "${GREEN}${BOLD}╔════════════════════════════════════════╗${NC}"
echo -e "${GREEN}${BOLD}║          ✅  Setup Complete!            ║${NC}"
echo -e "${GREEN}${BOLD}╚════════════════════════════════════════╝${NC}"
echo ""
echo -e "  📊  Dashboard → ${BOLD}http://${SERVER_IP}:${PORT}${NC}"
echo -e "  🔑  Username  → ${BOLD}${ADMIN_USER}${NC}"
echo -e "  🔑  Password  → ${BOLD}${ADMIN_PASS}${NC}"
echo ""
echo -e "${YELLOW}${BOLD}  ── Configure Telegram Bot (3 steps) ──────${NC}"
echo -e "  1. Open the dashboard and log in"
echo -e "  2. Go to ${BOLD}Settings${NC} → paste your bot token"
echo -e "     (create a bot: Telegram → @BotFather → /newbot)"
echo -e "  3. Enter your Telegram ID as Super Admin"
echo -e "     (get your ID: Telegram → @userinfobot)"
echo -e "  4. Click ${BOLD}Save${NC} — bot starts automatically"
echo ""
echo -e "  Your bot: https://t.me/<your_bot_username>"
echo ""
