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

# ── Progress bar helper ─────────────────────────────────────
progress_bar() {
    local pct=$1 label=$2
    local filled=$(( pct / 5 ))
    local empty=$(( 20 - filled ))
    local bar=""
    for ((i=0; i<filled; i++)); do bar+="█"; done
    for ((i=0; i<empty; i++)); do bar+="░"; done
    printf "\r  ${YELLOW}[%s] %3d%%${NC}  %s          " "$bar" "$pct" "$label"
}

# ── Build Docker image with live step progress ──────────────
echo -e "${YELLOW}  Building Docker image...${NC}"
echo ""

# Count buildable steps in Dockerfile for percentage calc
TOTAL=$(grep -cE "^(FROM|RUN|COPY|WORKDIR|EXPOSE)" Dockerfile 2>/dev/null || echo 7)
step=0

# Stream build output, parse step lines, show progress bar
while IFS= read -r line; do
    # Match lines like "#4 [2/5] RUN apt-get ..."
    if echo "$line" | grep -qE "^\#[0-9]+ \[[0-9]+/[0-9]+\]"; then
        step=$(( step + 1 ))
        pct=$(( step * 100 / TOTAL ))
        [ $pct -gt 95 ] && pct=95
        desc=$(echo "$line" | sed 's/^#[0-9]* //' | cut -c1-45)
        progress_bar "$pct" "$desc"
    # Show pip install sub-steps so it doesn't look frozen
    elif echo "$line" | grep -qiE "^#[0-9]+ [0-9]+\.[0-9]+ (Collecting|Installing|Downloading)"; then
        pkg=$(echo "$line" | grep -oiE "(Collecting|Installing|Downloading) [a-zA-Z0-9_-]+" | head -1)
        printf "\r  ${YELLOW}[████████████████░░░░]  %s...          ${NC}" "$pkg"
    # Catch errors immediately
    elif echo "$line" | grep -qiE "^error|failed to|exit code"; then
        echo ""
        echo -e "${RED}  ✗ $line${NC}"
    fi
done < <(docker compose build --progress=plain 2>&1)

progress_bar 100 "Image ready"
echo ""
echo -e "${GREEN}  ✓ Build complete${NC}"
echo ""

# ── Start service ───────────────────────────────────────────
printf "  ${YELLOW}Starting service...${NC}"
docker compose up -d >/dev/null 2>&1
echo -e "\r${GREEN}  ✓ Container started   ${NC}"

# ── Health check with live countdown ───────────────────────
echo ""
READY=0
for i in $(seq 1 30); do
    pct=$(( i * 100 / 30 ))
    filled=$(( pct / 5 ))
    bar=""; for ((j=0;j<filled;j++)); do bar+="█"; done
    empty=""; for ((j=filled;j<20;j++)); do empty+="░"; done
    printf "\r  ${CYAN}[%s%s] Waiting for service to be ready... (%ds)${NC}   " "$bar" "$empty" $(( (30 - i) * 2 ))
    if curl -sf "http://localhost:${PORT}/api/health" >/dev/null 2>&1; then
        READY=1; break
    fi
    sleep 2
done
echo ""

if [ "$READY" -eq 0 ]; then
    echo -e "${RED}  ✗ Service did not start. Check logs: docker logs server_manager${NC}"
    exit 1
fi
echo -e "${GREEN}  ✓ Service is ready${NC}"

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
