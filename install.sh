#!/data/data/com.termux/files/usr/bin/bash
# C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\install.sh
# Cai dat & chay nhanh 1 lenh tu GitHub cho Termux Cloudphone (UGPhone / Redfinger)
# Tu dong them rj_heartbeat.lua vao thu muc Autoexecute cua Delta & cai Place ID 8304191830

set -e

main() {
    local INSTALL_DIR="/sdcard/Download/roblox-rejoin"
    local BIN_DIR="${PREFIX:-/data/data/com.termux/files/usr}/bin"
    local DEFAULT_PLACE_ID="8304191830"
    local DEFAULT_REPO_RAW="https://raw.githubusercontent.com/Kiencuong987/tool-rejoin/main"
    local REPO_RAW_URL="${REPO_RAW_URL:-$DEFAULT_REPO_RAW}"
    local PLACE_OVERRIDE=""
    local POST_ACTION="menu" # menu | start | run | none

    while [ $# -gt 0 ]; do
        case "$1" in
            --start|--bg)
                POST_ACTION="start"
                shift
                ;;
            --run)
                POST_ACTION="run"
                shift
                ;;
            --menu)
                POST_ACTION="menu"
                shift
                ;;
            --no-run|--install-only)
                POST_ACTION="none"
                shift
                ;;
            --place)
                PLACE_OVERRIDE="${2:-}"
                shift 2
                ;;
            --repo)
                REPO_RAW_URL="${2:-$DEFAULT_REPO_RAW}"
                shift 2
                ;;
            http://*|https://*)
                REPO_RAW_URL="$1"
                shift
                ;;
            *)
                shift
                ;;
        esac
    done

    local TARGET_PLACE="${PLACE_OVERRIDE:-$DEFAULT_PLACE_ID}"

    echo "=========================================="
    echo "  CAI DAT ROBLOX REJOIN TOOL (TERMUX)"
    echo "  Game ID: $TARGET_PLACE | Delta Auto-HB"
    echo "=========================================="

    find_su() {
        if [ "$(id -u)" = "0" ]; then
            echo "direct"
            return 0
        fi
        local p
        for p in "$(command -v su 2>/dev/null || true)" /system/bin/su /system/xbin/su /sbin/su /su/bin/su /data/adb/magisk/su /data/adb/ksu/bin/su /data/adb/ap/bin/su; do
            if [ -n "$p" ] && [ -x "$p" ]; then
                if env -u LD_PRELOAD -u LD_LIBRARY_PATH "$p" -c "id" </dev/null 2>/dev/null | grep -q "uid=0"; then
                    echo "$p"
                    return 0
                fi
            fi
        done
        return 1
    }

    local SU_BIN
    SU_BIN="$(find_su || true)"

    run_root() {
        if [ "$SU_BIN" = "direct" ]; then
            env -u LD_PRELOAD -u LD_LIBRARY_PATH /system/bin/sh -c "$*" </dev/null
        elif [ -n "$SU_BIN" ]; then
            env -u LD_PRELOAD -u LD_LIBRARY_PATH "$SU_BIN" -c "$*" </dev/null
        else
            return 1
        fi
    }

    echo "[1/5] Kiem tra goi python, tmux, curl..."
    local NEED_PKGS=""
    command -v python >/dev/null 2>&1 || NEED_PKGS="$NEED_PKGS python"
    command -v tmux >/dev/null 2>&1 || NEED_PKGS="$NEED_PKGS tmux"
    command -v curl >/dev/null 2>&1 || NEED_PKGS="$NEED_PKGS curl"
    if [ -n "$NEED_PKGS" ]; then
        echo "  -> Dang cai:$NEED_PKGS"
        DEBIAN_FRONTEND=noninteractive pkg update -y -o Dpkg::Options::="--force-confold" </dev/null || true
        DEBIAN_FRONTEND=noninteractive pkg install -y -o Dpkg::Options::="--force-confold" $NEED_PKGS </dev/null
    else
        echo "  -> Da co san python, tmux, curl (bo qua buoc cai goi)."
    fi

    echo "[2/5] Cap quyen bo nho & chuan bi thu muc..."
    if ! mkdir -p "$INSTALL_DIR" 2>/dev/null || [ ! -w "$INSTALL_DIR" ]; then
        run_root "pm grant com.termux android.permission.READ_EXTERNAL_STORAGE" 2>/dev/null || true
        run_root "pm grant com.termux android.permission.WRITE_EXTERNAL_STORAGE" 2>/dev/null || true
        run_root "appops set com.termux MANAGE_EXTERNAL_STORAGE allow" 2>/dev/null || true
        mkdir -p "$INSTALL_DIR" 2>/dev/null || true
    fi

    if [ ! -d "$INSTALL_DIR" ] || [ ! -w "$INSTALL_DIR" ]; then
        echo "  [WARN] Chua co quyen ghi /sdcard/Download. Chay 'termux-setup-storage' de mo khoa /sdcard."
        INSTALL_DIR="$HOME/roblox-rejoin"
        mkdir -p "$INSTALL_DIR"
        echo "  -> Tam cai vao: $INSTALL_DIR"
    fi

    local SCRIPT_DIR=""
    if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
        SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    fi

    if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/rejoin_tool.py" ]; then
        if [ "$SCRIPT_DIR" != "$INSTALL_DIR" ]; then
            echo "[3/5] Copy tep tu thu muc cuc bo -> $INSTALL_DIR..."
            cp -f "$SCRIPT_DIR/rejoin_tool.py" "$INSTALL_DIR/rejoin_tool.py"
            [ -f "$SCRIPT_DIR/heartbeat.lua" ] && cp -f "$SCRIPT_DIR/heartbeat.lua" "$INSTALL_DIR/heartbeat.lua"
            [ ! -f "$INSTALL_DIR/config.json" ] && [ -f "$SCRIPT_DIR/config.json" ] && cp -f "$SCRIPT_DIR/config.json" "$INSTALL_DIR/config.json"
        else
            echo "[3/5] Tep da nam san trong $INSTALL_DIR."
        fi
    else
        local BASE="${REPO_RAW_URL%/}"
        local TS
        TS="$(date +%s)"
        echo "[3/5] Tai song song tu GitHub ($BASE)..."

        curl -fsSL --retry 3 --connect-timeout 10 -H "Cache-Control: no-cache" \
            "$BASE/rejoin_tool.py?t=$TS" -o "$INSTALL_DIR/rejoin_tool.py.tmp" </dev/null &
        local PID1=$!

        curl -fsSL --retry 3 --connect-timeout 10 -H "Cache-Control: no-cache" \
            "$BASE/heartbeat.lua?t=$TS" -o "$INSTALL_DIR/heartbeat.lua.tmp" </dev/null &
        local PID2=$!

        local PID3=""
        if [ ! -f "$INSTALL_DIR/config.json" ]; then
            curl -fsSL --retry 3 --connect-timeout 10 -H "Cache-Control: no-cache" \
                "$BASE/config.json?t=$TS" -o "$INSTALL_DIR/config.json.tmp" </dev/null &
            PID3=$!
        fi

        wait "$PID1"
        wait "$PID2"
        mv -f "$INSTALL_DIR/rejoin_tool.py.tmp" "$INSTALL_DIR/rejoin_tool.py"
        mv -f "$INSTALL_DIR/heartbeat.lua.tmp" "$INSTALL_DIR/heartbeat.lua"
        if [ -n "$PID3" ]; then
            if wait "$PID3" 2>/dev/null && [ -s "$INSTALL_DIR/config.json.tmp" ]; then
                mv -f "$INSTALL_DIR/config.json.tmp" "$INSTALL_DIR/config.json"
            else
                rm -f "$INSTALL_DIR/config.json.tmp"
            fi
        fi
    fi

    chmod 755 "$INSTALL_DIR/rejoin_tool.py"

    # Khoi tao config.json & dam bao place_id (nang cap tu 1234567890 -> 8304191830, giu nguyen VIP link neu co)
    if [ -n "$PLACE_OVERRIDE" ]; then
        PYTHONDONTWRITEBYTECODE=1 python "$INSTALL_DIR/rejoin_tool.py" --place "$PLACE_OVERRIDE" -c "$INSTALL_DIR/config.json" </dev/null >/dev/null 2>&1 || true
    else
        PYTHONDONTWRITEBYTECODE=1 python -c "import sys; sys.path.insert(0, '$INSTALL_DIR'); import rejoin_tool as rt; p='$INSTALL_DIR/config.json'; cfg=rt.ensure_default_config(p); rt.save_config(p, cfg)" </dev/null >/dev/null 2>&1 || true
    fi

    echo "[4/5] Tao lenh tat 'rj' & tu dong chen heartbeat vao Delta Autoexecute..."
    cat > "$BIN_DIR/rj" << EOF
#!/data/data/com.termux/files/usr/bin/bash
cd "$INSTALL_DIR" || exit 1
exec python rejoin_tool.py "\$@"
EOF
    chmod 755 "$BIN_DIR/rj"

    # Tu dong quet clone/acc + dong bo rj_heartbeat.lua vao /sdcard/Delta/Autoexecute (va cac clone Delta khac)
    PYTHONDONTWRITEBYTECODE=1 python "$INSTALL_DIR/rejoin_tool.py" --init -c "$INSTALL_DIR/config.json" </dev/null || true
    PYTHONDONTWRITEBYTECODE=1 python "$INSTALL_DIR/rejoin_tool.py" --sync-hb -c "$INSTALL_DIR/config.json" </dev/null || true

    echo "[5/5] Hoan tat cai dat!"
    echo ""
    echo "=========================================="
    echo "  CAI DAT THANH CONG!"
    if [ -n "$SU_BIN" ]; then
        echo "  - Quyen Root   : OK ($SU_BIN)"
    else
        echo "  - Quyen Root   : CHUA BAT (khuyen bat Root trong cai dat Cloudphone)"
    fi
    echo "  - Game ID      : $TARGET_PLACE"
    echo "  - Thu muc tool : $INSTALL_DIR"
    echo "  - Delta HB     : /sdcard/Delta/Autoexecute/rj_heartbeat.lua"
    echo "  - Lenh nhanh   : rj | rj start | rj status | rj stop | rj update"
    echo "=========================================="

    case "$POST_ACTION" in
        start)
            echo "-> Dang tu dong bat chay ngam 24/7 trong tmux..."
            exec "$BIN_DIR/rj" start
            ;;
        run)
            echo "-> Dang chay truc tiep..."
            if [ -e /dev/tty ]; then
                exec "$BIN_DIR/rj" run </dev/tty
            else
                exec "$BIN_DIR/rj" run
            fi
            ;;
        menu)
            if [ -e /dev/tty ]; then
                echo "-> Dang mo menu dieu khien (rj)..."
                exec "$BIN_DIR/rj" </dev/tty
            fi
            ;;
        none)
            ;;
    esac
}

main "$@"
