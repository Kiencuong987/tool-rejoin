#!/data/data/com.termux/files/usr/bin/bash
# C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\install.sh
# Cai dat 1 lenh cho Roblox Multi-Clone Rejoin Tool tren Termux (Android 10 Root / Cloudphone)

set -e

INSTALL_DIR="$HOME/roblox-rejoin"
BIN_DIR="${PREFIX:-/data/data/com.termux/files/usr}/bin"
REPO_RAW_URL="${1:-${REPO_RAW_URL:-}}"

echo "=========================================="
echo "  CAI DAT ROBLOX REJOIN TOOL (OPEN-SOURCE)"
echo "=========================================="

echo "[1/4] Cai dat Python va tmux..."
yes | pkg update || true
yes | pkg install -y python tmux curl

echo "[2/4] Tao thu muc $INSTALL_DIR..."
mkdir -p "$INSTALL_DIR"

SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/rejoin_tool.py" ]; then
    echo "[3/4] Copy file tu thu muc cuc bo ($SCRIPT_DIR)..."
    cp -f "$SCRIPT_DIR/rejoin_tool.py" "$INSTALL_DIR/rejoin_tool.py"
    if [ -f "$SCRIPT_DIR/heartbeat.lua" ]; then
        cp -f "$SCRIPT_DIR/heartbeat.lua" "$INSTALL_DIR/heartbeat.lua"
    fi
    if [ ! -f "$INSTALL_DIR/config.json" ] && [ -f "$SCRIPT_DIR/config.json" ]; then
        cp -f "$SCRIPT_DIR/config.json" "$INSTALL_DIR/config.json"
    fi
elif [ -n "$REPO_RAW_URL" ]; then
    BASE="${REPO_RAW_URL%/}"
    echo "[3/4] Tai file tu repo cua ban ($BASE)..."
    curl -fsSL "$BASE/rejoin_tool.py" -o "$INSTALL_DIR/rejoin_tool.py"
    curl -fsSL "$BASE/heartbeat.lua" -o "$INSTALL_DIR/heartbeat.lua"
    if [ ! -f "$INSTALL_DIR/config.json" ]; then
        curl -fsSL "$BASE/config.json" -o "$INSTALL_DIR/config.json"
    fi
else
    echo "[LOI] Khong tim thay rejoin_tool.py cuc bo va chua truyen REPO_RAW_URL."
    echo "Cach 1 (cuc bo): bash /sdcard/roblox-rejoin/install.sh"
    echo "Cach 2 (GitHub): bash install.sh https://raw.githubusercontent.com/<USER>/<REPO>/main"
    exit 1
fi

chmod 755 "$INSTALL_DIR/rejoin_tool.py"

if [ -d "/sdcard/Download" ] && [ -f "$INSTALL_DIR/heartbeat.lua" ]; then
    cp -f "$INSTALL_DIR/heartbeat.lua" "/sdcard/Download/heartbeat.lua" 2>/dev/null || true
fi

echo "[4/4] Tao lenh tat 'rj'..."
cat > "$BIN_DIR/rj" << 'EOF'
#!/data/data/com.termux/files/usr/bin/bash
cd "$HOME/roblox-rejoin" || exit 1
exec python rejoin_tool.py "$@"
EOF
chmod 755 "$BIN_DIR/rj"

echo ""
echo "=========================================="
echo "  CAI DAT THANH CONG!"
echo "  - Go lenh: rj  (de mo menu dieu khien)"
echo "  - File Lua: ~/roblox-rejoin/heartbeat.lua"
echo "    (va /sdcard/Download/heartbeat.lua neu da cap quyen storage)"
echo "=========================================="
