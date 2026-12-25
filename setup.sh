#!/bin/bash
set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
BLUE='\033[0;34m'; CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'

# Returns IPv4 if available, else IPv6 in brackets for a valid URL host
get_server_ip() {
    local ip4
    ip4=$(curl -s -4 --max-time 5 ifconfig.me 2>/dev/null || curl -s -4 --max-time 4 icanhazip.com 2>/dev/null)
    if [ -n "$ip4" ]; then
        echo "$ip4"
        return
    fi
    local ip6
    ip6=$(curl -s -6 --max-time 5 ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')
    # Wrap IPv6 in brackets so the URL is valid: http://[::1]:2030
    echo "[${ip6}]"
}

echo ""
echo -e "${BOLD}${BLUE}╔════════════════════════════════════════╗${NC}"
echo -e "${BOLD}${BLUE}║      🖥️  Server Manager — Setup         ║${NC}"
echo -e "${BOLD}${BLUE}╚════════════════════════════════════════╝${NC}"
echo ""

# ── Check Docker ─────────────────────────────────────────────
if ! command -v docker &>/dev/null; then
    echo -e "${RED}✗ Docker is not installed on this server.${NC}"
    echo -e "  Install it first: https://docs.docker.com/engine/install/"
    exit 1
fi
echo -e "${GREEN}✓ Docker found${NC}"

if ! docker compose version &>/dev/null 2>&1; then
    echo -e "${RED}✗ Docker Compose plugin is not installed.${NC}"
    echo -e "  Install it: https://docs.docker.com/compose/install/"
    exit 1
fi
echo -e "${GREEN}✓ Docker Compose found${NC}"
echo ""

# ── Already fully running? ────────────────────────────────────
if [ -f ".env" ] && [ "$(docker inspect -f '{{.State.Status}}' server_manager 2>/dev/null)" = "running" ]; then
    source .env
    if curl -sf "http://localhost:${PORT}/api/health" >/dev/null 2>&1; then
        SERVER_IP=$(get_server_ip)
        SERVER_URL="http://${SERVER_IP}:${PORT}"
        grep -v "^SERVER_URL=" .env > /tmp/.env_sm_tmp 2>/dev/null && mv /tmp/.env_sm_tmp .env
        echo "SERVER_URL=${SERVER_URL}" >> .env
        echo -e "${GREEN}✓ Server Manager is already running!${NC}"
        echo ""
        echo -e "  📊  Dashboard → ${BOLD}${SERVER_URL}${NC}"
        echo -e "  🔑  Username  → ${BOLD}${ADMIN_USER}${NC}"
        echo ""
        read -p "$(echo -e "${CYAN}  Restart the service? [y/N]: ${NC}")" DO_RESTART
        if [[ "$DO_RESTART" =~ ^[Yy]$ ]]; then
            printf "  ${YELLOW}Restarting...${NC}"
            docker compose up -d >/dev/null 2>&1
            echo -e "\r${GREEN}  ✓ Restarted successfully       ${NC}"
            echo ""
            echo -e "  📊  ${BOLD}${SERVER_URL}${NC}"
        fi
        echo ""
        exit 0
    fi
fi

# ── Progress bar helper ───────────────────────────────────────
progress_bar() {
    local pct=$1 label=$2
    local filled=$(( pct / 5 )) bar="" empty_bar=""
    for ((i=0; i<filled; i++)); do bar+="█"; done
    for ((i=filled; i<20; i++)); do empty_bar+="░"; done
    printf "\r  ${YELLOW}[%s%s] %3d%%${NC}  %s          " "$bar" "$empty_bar" "$pct" "$label"
}

# ════════════════════════════════════════════════════════════
# STEP 1 — Config (.env)
# ════════════════════════════════════════════════════════════
if [ -f ".env" ]; then
    # Load existing values
    source .env
    echo -e "${GREEN}✓ Existing config found:${NC}"
    echo -e "  Port: ${BOLD}${PORT}${NC}  |  User: ${BOLD}${ADMIN_USER}${NC}"
    read -p "$(echo -e "${CYAN}  Keep this config? [Y/n]: ${NC}")" KEEP
    KEEP=${KEEP:-Y}
    if [[ "$KEEP" =~ ^[Nn]$ ]]; then
        rm -f .env
    else
        echo -e "${GREEN}  ✓ Using existing config${NC}"
    fi
fi

if [ ! -f ".env" ]; then
    # Port
    while true; do
        read -p "$(echo -e "${CYAN}Dashboard port [default: 2030]: ${NC}")" PORT
        PORT=${PORT:-2030}
        if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
            echo -e "${RED}  Invalid port. Try again.${NC}"; continue
        fi
        # Allow port if it's already used by our own container (resume case)
        CONTAINER_PORT=$(docker inspect server_manager 2>/dev/null | grep -o '"HostPort": "[0-9]*"' | head -1 | grep -o '[0-9]*' || true)
        if ss -tlnp 2>/dev/null | grep -q ":${PORT} " && [ "$CONTAINER_PORT" != "$PORT" ]; then
            echo -e "${RED}  ✗ Port ${PORT} is already in use. Choose another.${NC}"; continue
        fi
        echo -e "${GREEN}  ✓ Port ${PORT} is free${NC}"
        break
    done

    # Admin credentials
    read -p "$(echo -e "${CYAN}Admin username [default: admin]: ${NC}")" ADMIN_USER
    ADMIN_USER=${ADMIN_USER:-admin}
    read -s -p "$(echo -e "${CYAN}Admin password [default: admin]: ${NC}")" ADMIN_PASS
    echo ""
    ADMIN_PASS=${ADMIN_PASS:-admin}

    cat > .env <<EOF
PORT=${PORT}
ADMIN_USER=${ADMIN_USER}
ADMIN_PASS=${ADMIN_PASS}
EOF
    echo -e "${GREEN}  ✓ Config saved${NC}"
fi

echo ""

# ════════════════════════════════════════════════════════════
# STEP 2 — Build Docker image
# ════════════════════════════════════════════════════════════
DOCKER_IMAGE="tewodroswubet/server-manager:latest"
IMAGE_ID=$(docker images -q "$DOCKER_IMAGE" 2>/dev/null || true)

if [ -n "$IMAGE_ID" ]; then
    echo -e "${GREEN}✓ Docker image already pulled — skipping download${NC}"
else
    echo -e "${YELLOW}  Pulling image from Docker Hub...${NC}"
    echo ""

    while IFS= read -r line; do
        if echo "$line" | grep -qE "Pull complete|Already exists|Pulling from|Digest|Status"; then
            printf "\r  ${YELLOW}%-60s${NC}" "$line"
        fi
        if echo "$line" | grep -qE "^[a-f0-9]+: (Pulling|Waiting|Verifying|Download)"; then
            id=$(echo "$line" | cut -d: -f1)
            status=$(echo "$line" | cut -d' ' -f2-)
            printf "\r  ${YELLOW}Layer %-12s %s${NC}          " "$id" "$status"
        fi
    done < <(docker pull "$DOCKER_IMAGE" 2>&1)

    echo ""
    echo -e "${GREEN}  ✓ Image downloaded${NC}"
fi

# Update docker-compose to use the Hub image instead of building
sed -i "s|build: \.|image: ${DOCKER_IMAGE}|g" docker-compose.yml 2>/dev/null || true

echo ""

# ════════════════════════════════════════════════════════════
# STEP 3 — Start container
# ════════════════════════════════════════════════════════════
CONTAINER_STATUS=$(docker inspect -f '{{.State.Status}}' server_manager 2>/dev/null || echo "none")

if [ "$CONTAINER_STATUS" = "running" ]; then
    echo -e "${GREEN}✓ Container already running — skipping start${NC}"
elif [ "$CONTAINER_STATUS" = "exited" ] || [ "$CONTAINER_STATUS" = "created" ]; then
    printf "  ${YELLOW}Resuming stopped container...${NC}"
    docker compose up -d >/dev/null 2>&1
    echo -e "\r${GREEN}  ✓ Container restarted       ${NC}"
else
    printf "  ${YELLOW}Starting container...${NC}"
    docker compose up -d >/dev/null 2>&1
    echo -e "\r${GREEN}  ✓ Container started         ${NC}"
fi

echo ""

# ════════════════════════════════════════════════════════════
# STEP 4 — Health check
# ════════════════════════════════════════════════════════════
# Quick check first — maybe already healthy (resume case)
if curl -sf "http://localhost:${PORT}/api/health" >/dev/null 2>&1; then
    echo -e "${GREEN}✓ Service already healthy — setup complete${NC}"
else
    READY=0
    for i in $(seq 1 30); do
        pct=$(( i * 100 / 30 ))
        filled=$(( pct / 5 ))
        bar=""; for ((j=0;j<filled;j++)); do bar+="█"; done
        empty_bar=""; for ((j=filled;j<20;j++)); do empty_bar+="░"; done
        printf "\r  ${CYAN}[%s%s] Waiting for service... (%ds)${NC}   " \
            "$bar" "$empty_bar" $(( (30 - i) * 2 ))
        if curl -sf "http://localhost:${PORT}/api/health" >/dev/null 2>&1; then
            READY=1; break
        fi
        sleep 2
    done
    echo ""
    if [ "$READY" -eq 0 ]; then
        echo -e "${RED}  ✗ Service did not start. Check: docker logs server_manager${NC}"
        exit 1
    fi
    echo -e "${GREEN}  ✓ Service is ready${NC}"
fi

# ── Get server IP & persist URL ───────────────────────────────
SERVER_IP=$(get_server_ip)
SERVER_URL="http://${SERVER_IP}:${PORT}"
# Write/update SERVER_URL in .env so the container knows its own address
grep -v "^SERVER_URL=" .env > /tmp/.env_sm_tmp 2>/dev/null && mv /tmp/.env_sm_tmp .env
echo "SERVER_URL=${SERVER_URL}" >> .env
# Restart container to pick up the new env var (fast — image is already pulled)
docker compose up -d >/dev/null 2>&1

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
