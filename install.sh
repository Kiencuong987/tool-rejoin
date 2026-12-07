#!/data/data/com.termux/files/usr/bin/bash
# C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\install.sh
# Cai dat 1 lenh cho Roblox Multi-Clone Rejoin Tool tren Termux (Android 10 Root / Cloudphone)

set -e

INSTALL_DIR="/sdcard/Download/roblox-rejoin"
BIN_DIR="${PREFIX:-/data/data/com.termux/files/usr}/bin"
DEFAULT_REPO_RAW="https://raw.githubusercontent.com/Kiencuong987/tool-rejoin/main"
REPO_RAW_URL="${1:-${REPO_RAW_URL:-$DEFAULT_REPO_RAW}}"

echo "=========================================="
echo "  CAI DAT ROBLOX REJOIN TOOL (OPEN-SOURCE)"
echo "=========================================="

run_root() {
    if [ "$(id -u)" = "0" ]; then
        sh -c "$*"
    else
        su -c "$*"
    fi
}

echo "[1/4] Cai dat Python, tmux, curl..."
yes | pkg update || true
yes | pkg install -y python tmux curl

echo "[2/4] Cap quyen bo nho va tao thu muc $INSTALL_DIR..."
if ! mkdir -p "$INSTALL_DIR" 2>/dev/null || [ ! -w "$INSTALL_DIR" ]; then
    run_root "pm grant com.termux android.permission.READ_EXTERNAL_STORAGE" 2>/dev/null || true
    run_root "pm grant com.termux android.permission.WRITE_EXTERNAL_STORAGE" 2>/dev/null || true
    mkdir -p "$INSTALL_DIR" 2>/dev/null || true
fi

if [ ! -d "$INSTALL_DIR" ] || [ ! -w "$INSTALL_DIR" ]; then
    echo "[LOI] Termux chua co quyen ghi vao /sdcard/Download."
    echo "Hay chay lenh: termux-setup-storage  (chon Allow/Cho phep) roi chay lai lenh cai dat."
    exit 1
fi

SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/rejoin_tool.py" ]; then
    if [ "$SCRIPT_DIR" != "$INSTALL_DIR" ]; then
        echo "[3/4] Copy toan bo tep tu thu muc cuc bo ($SCRIPT_DIR) -> $INSTALL_DIR..."
        cp -f "$SCRIPT_DIR/rejoin_tool.py" "$INSTALL_DIR/rejoin_tool.py"
        if [ -f "$SCRIPT_DIR/heartbeat.lua" ]; then
            cp -f "$SCRIPT_DIR/heartbeat.lua" "$INSTALL_DIR/heartbeat.lua"
        fi
        if [ ! -f "$INSTALL_DIR/config.json" ] && [ -f "$SCRIPT_DIR/config.json" ]; then
            cp -f "$SCRIPT_DIR/config.json" "$INSTALL_DIR/config.json"
        fi
    else
        echo "[3/4] Tep da nam san trong $INSTALL_DIR."
    fi
elif [ -n "$REPO_RAW_URL" ]; then
    BASE="${REPO_RAW_URL%/}"
    echo "[3/4] Tai toan bo tep vao $INSTALL_DIR tu ($BASE)..."
    curl -fsSL "$BASE/rejoin_tool.py" -o "$INSTALL_DIR/rejoin_tool.py"
    curl -fsSL "$BASE/heartbeat.lua" -o "$INSTALL_DIR/heartbeat.lua"
    if [ ! -f "$INSTALL_DIR/config.json" ]; then
        curl -fsSL "$BASE/config.json" -o "$INSTALL_DIR/config.json"
    fi
else
    echo "[LOI] Khong tim thay nguon tai tep."
    exit 1
fi

echo "[4/4] Tao lenh tat 'rj'..."
cat > "$BIN_DIR/rj" << 'EOF'
#!/data/data/com.termux/files/usr/bin/bash
cd "/sdcard/Download/roblox-rejoin" || exit 1
exec python rejoin_tool.py "$@"
EOF
chmod 755 "$BIN_DIR/rj"

echo ""
echo "=========================================="
echo "  CAI DAT THANH CONG!"
echo "  - Thu muc tool: /sdcard/Download/roblox-rejoin"
echo "    (gom rejoin_tool.py, config.json, heartbeat.lua, rejoin.log)"
echo "  - Go lenh: rj  (de mo menu dieu khien)"
echo "=========================================="
