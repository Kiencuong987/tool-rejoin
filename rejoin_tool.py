#!/usr/bin/env python3
# C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\rejoin_tool.py
"""Roblox Auto-Rejoin Tool for Termux on UGPhone Cloudphone (Single & Multi-Clone)."""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


DEFAULT_PLACE_ID = "8304191830"
DEFAULT_REPO_RAW_URL = "https://raw.githubusercontent.com/Kiencuong987/tool-rejoin/main"
TMUX_SESSION = "rj_bg"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

_LOG_FILE_PATH = ""
_ROOT_CACHE: tuple[bool, str] | None = None
_UNIVERSE_CACHE: dict[str, str] = {}

PRESENCE_LABELS = {
    0: "Offline",
    1: "Online/Lobby",
    2: "InGame",
    3: "InStudio",
}

FATAL_LOG_PATTERNS = (
    ("Error 277", re.compile(r"(?:error\s*code[:=\s]*277|lost connection to the game server)", re.I)),
    ("Error 267", re.compile(r"(?:error\s*code[:=\s]*267|you were kicked from this experience)", re.I)),
    ("Error 278", re.compile(r"(?:error\s*code[:=\s]*278|idled for 20 minutes)", re.I)),
    ("Error 279", re.compile(r"(?:error\s*code[:=\s]*279|failed to connect to the game)", re.I)),
    ("Error 268", re.compile(r"(?:error\s*code[:=\s]*268|kicked due to unexpected client behavior)", re.I)),
    ("Error 273", re.compile(r"(?:error\s*code[:=\s]*273|same account launched experience from different device)", re.I)),
    ("Error 272", re.compile(r"(?:error\s*code[:=\s]*272|disconnected due to security)", re.I)),
)

TELEPORT_LOG_PATTERN = re.compile(
    r"(?:TeleportService|TeleportClient|TeleportStarted|RequestServerTeleport|TeleportToPlaceInstance|StartTeleport|doTeleport|TeleportImpl)",
    re.I,
)

RECONNECT_LOG_PATTERN = re.compile(
    r"(?:Connection accepted from|GameJoinLoadTime|NotifyGameJoinSuccess|DataModelLoading|Client:Connect)",
    re.I,
)


def default_config_dict(place_id: str = DEFAULT_PLACE_ID) -> dict:
    return {
        "port": 8765,
        "detection_mode": "auto",
        "check_interval_sec": 10,
        "presence_check_sec": 25,
        "presence_offline_strikes": 4,
        "heartbeat_timeout_sec": 120,
        "grace_period_sec": 100,
        "teleport_grace_sec": 150,
        "stuck_wave_timeout_sec": 240,
        "strict_place_check": False,
        "launch_stagger_sec": 15,
        "open_app_wait_sec": 10,
        "stop_wait_sec": 2.0,
        "status_print_sec": 30,
        "auto_restart_min": 0,
        "clear_cache_on_rejoin": True,
        "optimize_ugphone": True,
        "keep_screen_on": False,
        "log_file": "rejoin.log",
        "discord_webhook": "",
        "auto_join_on_start": True,
        "force_rejoin_on_start": False,
        "auto_detect_identity": True,
        "auto_discover_clones": True,
        "auto_sync_delta_heartbeat": True,
        "login_with_cookie_on_start": False,
        "verbose_ping": False,
        "repo_raw_url": DEFAULT_REPO_RAW_URL,
        "defaults": {
            "place_id": str(place_id or DEFAULT_PLACE_ID),
            "private_server_code": "",
            "join_url": "",
        },
        "accounts": [],
    }


def resolve_tool_path(path_value: str, base_dir: str = "") -> str:
    root = base_dir or BASE_DIR
    if not path_value:
        return ""
    if os.path.isabs(path_value):
        return path_value
    return os.path.join(root, path_value)


def now_str() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(msg: str) -> None:
    line = f"[{now_str()}] {msg}"
    print(line, flush=True)
    if _LOG_FILE_PATH:
        try:
            if os.path.exists(_LOG_FILE_PATH) and os.path.getsize(_LOG_FILE_PATH) > 2 * 1024 * 1024:
                with open(_LOG_FILE_PATH, "w", encoding="utf-8") as f:
                    f.write(f"[{now_str()}] [LOG] Rotated log (>2MB)\n")
            with open(_LOG_FILE_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def _clean_android_env() -> dict[str, str]:
    """Strip Termux LD_PRELOAD/LD_LIBRARY_PATH so Android system binaries (su/am/pm) never break."""
    env = dict(os.environ)
    env.pop("LD_PRELOAD", None)
    env.pop("LD_LIBRARY_PATH", None)
    sys_paths = "/system/bin:/system/xbin:/vendor/bin:/sbin:/apex/com.android.runtime/bin"
    cur_path = env.get("PATH", "")
    env["PATH"] = f"{sys_paths}:{cur_path}" if cur_path else sys_paths
    return env


def detect_root_mode(force_refresh: bool = False) -> tuple[bool, str]:
    """Detect whether direct root or su binary is available on UGPhone."""
    global _ROOT_CACHE
    if _ROOT_CACHE is not None and not force_refresh:
        return _ROOT_CACHE

    if getattr(os, "geteuid", lambda: -1)() == 0:
        _ROOT_CACHE = (True, "sh")
        return _ROOT_CACHE

    candidates = []
    which_su = shutil.which("su")
    if which_su:
        candidates.append(which_su)
    for path in (
        "/system/bin/su",
        "/system/xbin/su",
        "/sbin/su",
        "/su/bin/su",
        "/data/adb/magisk/su",
        "/data/adb/ksu/bin/su",
        "/data/adb/ap/bin/su",
    ):
        if path not in candidates and os.path.exists(path):
            candidates.append(path)

    env = _clean_android_env()
    for su_bin in candidates:
        try:
            res = subprocess.run(
                [su_bin, "-c", "id"],
                capture_output=True,
                text=True,
                timeout=6,
                env=env,
            )
            if res.returncode == 0 and "uid=0" in res.stdout:
                _ROOT_CACHE = (True, su_bin)
                return _ROOT_CACHE
        except Exception:
            continue

    _ROOT_CACHE = (False, "")
    return _ROOT_CACHE


def run_root(cmd: str, timeout: int = 15) -> subprocess.CompletedProcess:
    """Execute a shell command as root with clean Android environment."""
    has_root, su_bin = detect_root_mode()
    env = _clean_android_env()
    if not has_root:
        return subprocess.CompletedProcess(
            args=["su", "-c", cmd],
            returncode=1,
            stdout="",
            stderr="khong co quyen root (hay bat Root trong cai dat UGPhone)",
        )
    argv = ["sh", "-c", cmd] if su_bin == "sh" else [su_bin, "-c", cmd]
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def run_android_shell(cmd: str, timeout: int = 15, prefer_root: bool = True) -> subprocess.CompletedProcess:
    """Run an Android command using root if available, else fallback to non-root /system/bin/sh."""
    has_root, _ = detect_root_mode()
    if prefer_root and has_root:
        return run_root(cmd, timeout=timeout)
    shell_bin = "/system/bin/sh" if os.path.exists("/system/bin/sh") else "sh"
    return subprocess.run(
        [shell_bin, "-c", cmd],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=_clean_android_env(),
    )


def is_internet_online(timeout: float = 4.0) -> bool:
    """Quick connectivity check before killing a running Roblox session."""
    for host, port in (("presence.roblox.com", 443), ("1.1.1.1", 443)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def send_discord_webhook(webhook_url: str, title: str, message: str, color: int = 0x5865F2) -> None:
    """Send non-blocking Discord webhook notification if configured."""
    url = (webhook_url or "").strip()
    if not url or not url.startswith("http"):
        return

    def _worker() -> None:
        payload = {
            "embeds": [
                {
                    "title": title,
                    "description": message,
                    "color": color,
                    "footer": {"text": f"UGPhone Rejoin | {datetime.now().strftime('%H:%M:%S %d/%m')}"},
                }
            ]
        }
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "UGPhone-Roblox-Rejoin/2.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6):
                pass
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


def fetch_universe_id(place_id: str) -> str:
    """Resolve Roblox PlaceId -> UniverseId so sub-place teleports stay recognized as in-game."""
    pid = str(place_id or "").strip()
    if not pid.isdigit():
        return ""
    if pid in _UNIVERSE_CACHE:
        return _UNIVERSE_CACHE[pid]

    url = f"https://apis.roblox.com/universes/v1/places/{pid}/universe"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                uid = str(data.get("universeId") or "").strip()
                if uid.isdigit():
                    _UNIVERSE_CACHE[pid] = uid
                    return uid
    except Exception:
        return ""
    return ""


def fetch_roblox_username_by_id(user_id: str) -> str:
    """Resolve numeric Roblox UserId to Username via public Roblox Users API."""
    if not user_id or not user_id.isdigit():
        return ""
    url = f"https://users.roblox.com/v1/users/{user_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return str(data.get("name") or "").strip()
    except Exception:
        return ""
    return ""


def fetch_roblox_id_by_username(username: str) -> str:
    """Resolve Roblox Username to numeric UserId via public Roblox Users API."""
    clean = str(username or "").strip()
    if not clean or clean.isdigit() or clean.startswith("Clone ") or "." in clean:
        return ""
    url = "https://users.roblox.com/v1/usernames/users"
    body = json.dumps({"usernames": [clean], "excludeBannedUsers": False}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                items = data.get("data") or []
                if items and items[0].get("id"):
                    return str(items[0]["id"]).strip()
    except Exception:
        return ""
    return ""


def fetch_authenticated_user_by_cookie(cookie: str) -> dict:
    """Validate a .ROBLOSECURITY cookie via Roblox API and return user_id/username."""
    clean = cookie.strip()
    if clean.lower().startswith(".roblosecurity="):
        clean = clean.split("=", 1)[1].strip()
    if not clean:
        return {}

    url = "https://users.roblox.com/v1/users/authenticated"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Cookie": f".ROBLOSECURITY={clean}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                uid = str(data.get("id") or "").strip()
                uname = str(data.get("name") or "").strip()
                dname = str(data.get("displayName") or "").strip()
                if uid and uname:
                    return {"user_id": uid, "username": uname, "display_name": dname}
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return {"error": "cookie het han hoac khong hop le (HTTP 401)"}
        return {"error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"error": str(exc)}
    return {}


def fetch_user_presences(user_ids: list[str], cookie: str = "") -> dict[str, dict] | None:
    """Query Roblox Presence API. Returns map {user_id: presence_dict}, or None on error."""
    int_ids = []
    for uid in user_ids:
        s = str(uid or "").strip()
        if s.isdigit():
            int_ids.append(int(s))
    if not int_ids:
        return {}

    url = "https://presence.roblox.com/v1/presence/users"
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36",
    }
    clean_ck = (cookie or "").strip()
    if clean_ck.lower().startswith(".roblosecurity="):
        clean_ck = clean_ck.split("=", 1)[1].strip()
    if clean_ck:
        headers["Cookie"] = f".ROBLOSECURITY={clean_ck}"

    body = json.dumps({"userIds": int_ids}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
            result: dict[str, dict] = {}
            for item in payload.get("userPresences", []):
                uid_str = str(item.get("userId") or "").strip()
                if uid_str:
                    result[uid_str] = item
            return result
    except Exception:
        return None


def scan_packages(filter_text: str = "") -> list[str]:
    """List third-party Android packages via pm list packages -3."""
    res = run_android_shell("pm list packages -3", timeout=20, prefer_root=True)
    if res.returncode != 0:
        raise RuntimeError(f"pm list packages failed: {res.stderr.strip()}")
    pkgs = []
    needle = filter_text.strip().lower()
    for line in res.stdout.splitlines():
        line = line.replace("\r", "").strip()
        if line.startswith("package:"):
            pkg = line[len("package:"):].strip()
            if not needle or needle in pkg.lower():
                pkgs.append(pkg)
    return sorted(pkgs)


def detect_roblox_packages() -> list[str]:
    """Detect Roblox Global, VNG, and custom-package Roblox clones (Android 10-14)."""
    has_root, _ = detect_root_mode()
    if not has_root:
        try:
            all_pkgs = scan_packages("roblox")
            return all_pkgs if all_pkgs else ["com.roblox.client"]
        except Exception:
            return ["com.roblox.client"]

    script = (
        'for p in $(pm list packages -3 | tr -d "\\r" | cut -d: -f2); do '
        'pl=$(echo "$p" | tr "A-Z" "a-z"); '
        'case "$pl" in *roblox*) echo "$p"; continue ;; esac; '
        'if [ -d "/data/data/$p/files/appData" ] || '
        'ls /data/data/"$p"/shared_prefs/*roblox* >/dev/null 2>&1 || '
        'ls /data/app/*"$p"*/lib/*/libroblox.so >/dev/null 2>&1 || '
        'ls /data/app/*/*"$p"*/lib/*/libroblox.so >/dev/null 2>&1; then '
        'echo "$p"; continue; fi; '
        'if dumpsys package "$p" 2>/dev/null | grep -qiE "ActivityProtocolLaunch|com\\.roblox\\.client"; then '
        'echo "$p"; fi; '
        'done'
    )
    res = run_root(script, timeout=45)
    if res.returncode != 0:
        raise RuntimeError(f"detect_roblox_packages failed: {res.stderr.strip()}")
    pkgs = [line.replace("\r", "").strip() for line in res.stdout.splitlines() if line.strip()]
    return sorted(set(pkgs))


def _find_webview_cookies_db(pkg: str) -> str:
    """Locate WebView Cookies SQLite DB across Android 10 (Default/Cookies) & 12+ (Default/Network/Cookies)."""
    q_pkg = shlex.quote(pkg)
    safe_cmd = (
        f'PKG={q_pkg}; '
        'for p in "/data/data/$PKG/app_webview/Default/Network/Cookies" '
        '"/data/data/$PKG/app_webview/Default/Cookies"; do '
        'if [ -f "$p" ]; then echo "$p"; break; fi; done'
    )
    res = run_root(safe_cmd, timeout=10)
    if res.returncode == 0:
        path = res.stdout.replace("\r", "").strip()
        if path:
            return path
    return ""


def _ensure_webview_cookies_db(pkg: str) -> tuple[bool, str]:
    """Ensure WebView Cookies SQLite DB exists, initializing app once if needed."""
    existing = _find_webview_cookies_db(pkg)
    if existing:
        return True, existing

    q_pkg = shlex.quote(pkg)
    run_root(f"monkey -p {q_pkg} -c android.intent.category.LAUNCHER 1", timeout=15)
    time.sleep(6)
    force_stop_package(pkg)
    time.sleep(1.2)

    existing2 = _find_webview_cookies_db(pkg)
    if existing2:
        return True, existing2
    return False, f"khong tim thay Cookies DB trong /data/data/{pkg}/app_webview/ (hay mo app 1 lan roi thu lai)"


def extract_cookie_from_package(pkg: str) -> str:
    """Read plaintext .ROBLOSECURITY cookie from WebView Cookies SQLite DB if available."""
    has_root, _ = detect_root_mode()
    if not has_root:
        return ""
    target_db = _find_webview_cookies_db(pkg)
    if not target_db:
        return ""

    target_dir = os.path.dirname(target_db)
    q_target_dir = shlex.quote(target_dir)
    q_target_db = shlex.quote(target_db)
    tmp_dir = tempfile.mkdtemp(prefix="rbx_rck_")
    local_db = os.path.join(tmp_dir, "Cookies")
    q_tmp_dir = shlex.quote(tmp_dir)
    q_local_db = shlex.quote(local_db)

    try:
        copy_cmd = (
            f"cp {q_target_db} {q_local_db} && "
            f"for s in -wal -shm -journal; do "
            f"[ -f {q_target_dir}/Cookies$s ] && cp {q_target_dir}/Cookies$s {q_tmp_dir}/Cookies$s; "
            f"done; chmod 666 {q_tmp_dir}/Cookies*"
        )
        res = run_root(copy_cmd, timeout=12)
        if res.returncode != 0 or not os.path.exists(local_db):
            return ""
        conn = sqlite3.connect(local_db)
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT value FROM cookies WHERE name = '.ROBLOSECURITY' "
                "AND host_key LIKE '%roblox.com%' ORDER BY last_access_utc DESC LIMIT 1"
            )
            row = cur.fetchone()
            if row and isinstance(row[0], str) and len(row[0].strip()) > 30:
                return row[0].strip()
        finally:
            conn.close()
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return ""


def inject_roblox_cookie(pkg: str, raw_cookie: str) -> tuple[bool, str]:
    """Inject .ROBLOSECURITY cookie into a Roblox WebView Cookies SQLite DB (Android 10-14)."""
    has_root, _ = detect_root_mode()
    if not has_root:
        return False, "can quyen root UGPhone de inject cookie"

    cookie = raw_cookie.strip()
    if cookie.lower().startswith(".roblosecurity="):
        cookie = cookie.split("=", 1)[1].strip()
    if not cookie:
        return False, "cookie rong"

    force_stop_package(pkg)
    time.sleep(0.8)

    ok_db, target_db_or_err = _ensure_webview_cookies_db(pkg)
    if not ok_db:
        return False, target_db_or_err

    target_db = target_db_or_err
    target_dir = os.path.dirname(target_db)
    q_pkg = shlex.quote(pkg)
    q_target_dir = shlex.quote(target_dir)
    q_target_db = shlex.quote(target_db)

    uid_res = run_root(f"stat -c '%u:%g' /data/data/{q_pkg}", timeout=10)
    uid_gid = uid_res.stdout.replace("\r", "").strip()
    if uid_res.returncode != 0 or ":" not in uid_gid:
        return False, f"khong lay duoc UID:GID cua {pkg}"

    tmp_dir = tempfile.mkdtemp(prefix="rbx_ck_")
    local_db = os.path.join(tmp_dir, "Cookies")
    q_tmp_dir = shlex.quote(tmp_dir)
    q_local_db = shlex.quote(local_db)

    try:
        copy_in_cmd = (
            f"cp {q_target_db} {q_local_db} && "
            f"for s in -wal -shm -journal; do "
            f"[ -f {q_target_dir}/Cookies$s ] && cp {q_target_dir}/Cookies$s {q_tmp_dir}/Cookies$s; "
            f"done; chmod 666 {q_tmp_dir}/Cookies*"
        )
        res_in = run_root(copy_in_cmd, timeout=15)
        if res_in.returncode != 0 or not os.path.exists(local_db):
            return False, f"khong copy duoc Cookies DB: {res_in.stderr.strip()}"

        conn = sqlite3.connect(local_db)
        try:
            cur = conn.cursor()
            cur.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            cur.execute("PRAGMA journal_mode=DELETE")

            cur.execute("PRAGMA table_info(cookies)")
            cols_info = cur.fetchall()
            if not cols_info:
                return False, "bang cookies trong DB khong ton tai"

            cur.execute("DELETE FROM cookies WHERE name = '.ROBLOSECURITY' AND host_key LIKE '%roblox.com%'")

            now_webkit = int((time.time() + 11644473600) * 1_000_000)
            exp_webkit = now_webkit + 365 * 24 * 3600 * 1_000_000

            candidate_values = {
                "creation_utc": now_webkit,
                "host_key": ".roblox.com",
                "top_frame_site_key": "",
                "name": ".ROBLOSECURITY",
                "value": cookie,
                "path": "/",
                "expires_utc": exp_webkit,
                "is_secure": 1,
                "is_httponly": 1,
                "last_access_utc": now_webkit,
                "has_expires": 1,
                "is_persistent": 1,
                "priority": 1,
                "encrypted_value": b"",
                "samesite": 0,
                "source_scheme": 2,
                "source_port": 443,
                "last_update_utc": now_webkit,
                "has_cross_site_ancestor": 0,
                "source_type": 0,
            }

            insert_cols = []
            insert_vals = []
            for row in cols_info:
                cname = row[1]
                ctype = (row[2] or "").upper()
                notnull = bool(row[3])
                default_val = row[4]
                if cname in candidate_values:
                    insert_cols.append(cname)
                    insert_vals.append(candidate_values[cname])
                elif notnull and default_val is None:
                    insert_cols.append(cname)
                    if "INT" in ctype:
                        insert_vals.append(0)
                    elif "BLOB" in ctype:
                        insert_vals.append(b"")
                    else:
                        insert_vals.append("")

            placeholders = ", ".join(["?"] * len(insert_cols))
            cols_sql = ", ".join(insert_cols)
            cur.execute(f"INSERT INTO cookies ({cols_sql}) VALUES ({placeholders})", insert_vals)
            conn.commit()
        finally:
            conn.close()

        q_uid_gid = shlex.quote(uid_gid)
        copy_out_cmd = (
            f"rm -f {q_target_dir}/Cookies-wal {q_target_dir}/Cookies-shm {q_target_dir}/Cookies-journal && "
            f"cp {q_local_db} {q_target_db} && "
            f"chown {q_uid_gid} {q_target_db} && "
            f"chmod 600 {q_target_db} && "
            f"(restorecon {q_target_db} >/dev/null 2>&1 || true)"
        )
        res_out = run_root(copy_out_cmd, timeout=15)
        if res_out.returncode != 0:
            return False, f"khong ghi lai duoc Cookies DB: {res_out.stderr.strip()}"

        return True, "ok"
    except Exception as exc:
        return False, str(exc)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _scan_json_for_identity(obj, found: dict) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if isinstance(v, (str, int)):
                sv = str(v).strip()
                if sv and sv not in ("-1", "0"):
                    if not found["user_id"] and kl in ("userid", "user_id", "loggedinuserid", "robloxuserid") and sv.isdigit():
                        found["user_id"] = sv
                    elif not found["username"] and kl in ("username", "user_name", "robloxusername", "playername") and not sv.isdigit():
                        found["username"] = sv
                    elif not found["display_name"] and kl in ("displayname", "display_name"):
                        found["display_name"] = sv
            elif isinstance(v, (dict, list)):
                _scan_json_for_identity(v, found)
    elif isinstance(obj, list):
        for item in obj:
            _scan_json_for_identity(item, found)


def extract_account_identity(pkg: str, resolve_api: bool = True) -> dict:
    """Read logged-in Roblox UserId, Username & optional runtime cookie from /data/data/<pkg>/."""
    found = {"user_id": "", "username": "", "display_name": "", "cookie": "", "source": ""}
    has_root, _ = detect_root_mode()
    if not has_root:
        return found

    q_pkg = shlex.quote(pkg)

    # 1) appStorage.json / local storage json files
    json_cmd = (
        f'for f in /data/data/{q_pkg}/files/appData/LocalStorage/*.json '
        f'/data/data/{q_pkg}/files/*.json; do '
        'if [ -f "$f" ]; then echo "===FILE:$f==="; cat "$f"; echo ""; fi; done'
    )
    res_json = run_root(json_cmd, timeout=15)
    if res_json.returncode == 0 and res_json.stdout.strip():
        for chunk in res_json.stdout.split("===FILE:"):
            if "===" not in chunk:
                continue
            fpath, content = chunk.split("===\n", 1) if "===\n" in chunk else chunk.split("===", 1)
            content = content.strip()
            if not content:
                continue
            try:
                parsed = json.loads(content)
                _scan_json_for_identity(parsed, found)
                if found["user_id"] or found["username"]:
                    found["source"] = found["source"] or os.path.basename(fpath.strip())
            except Exception:
                pass

    # 2) shared_prefs/*.xml
    if not found["user_id"] or not found["username"]:
        xml_cmd = (
            f'for f in /data/data/{q_pkg}/shared_prefs/*.xml; do '
            'if [ -f "$f" ]; then echo "===FILE:$f==="; cat "$f"; echo ""; fi; done'
        )
        res_xml = run_root(xml_cmd, timeout=15)
        if res_xml.returncode == 0 and res_xml.stdout.strip():
            for chunk in res_xml.stdout.split("===FILE:"):
                if "===" not in chunk:
                    continue
                fpath, content = chunk.split("===\n", 1) if "===\n" in chunk else chunk.split("===", 1)
                content = content.strip()
                if not content:
                    continue
                try:
                    root_el = ET.fromstring(content)
                    for child in root_el:
                        name_attr = (child.attrib.get("name") or "").lower()
                        val = (child.attrib.get("value") or child.text or "").strip()
                        if not val or val in ("-1", "0"):
                            continue
                        if not found["user_id"] and any(t in name_attr for t in ("userid", "user_id")) and val.isdigit():
                            found["user_id"] = val
                            found["source"] = found["source"] or os.path.basename(fpath.strip())
                        elif not found["username"] and any(t in name_attr for t in ("username", "user_name")) and not val.isdigit():
                            found["username"] = val
                            found["source"] = found["source"] or os.path.basename(fpath.strip())
                except Exception:
                    m_id = re.search(r'name="[^"]*user_?id[^"]*"[^>]*value="(\d+)"', content, re.I)
                    if m_id and not found["user_id"]:
                        found["user_id"] = m_id.group(1)
                    m_un = re.search(r'name="[^"]*user_?name[^"]*"[^>]*>([^<]+)<', content, re.I)
                    if m_un and not found["username"]:
                        found["username"] = m_un.group(1).strip()

    # 3) Plaintext WebView cookie (enables exact Presence rootPlaceId/universeId + identity fallback)
    cookie = extract_cookie_from_package(pkg)
    if cookie:
        found["cookie"] = cookie
        if resolve_api and (not found["user_id"] or not found["username"]):
            auth_info = fetch_authenticated_user_by_cookie(cookie)
            if auth_info.get("user_id") and not found["user_id"]:
                found["user_id"] = auth_info["user_id"]
                found["source"] = found["source"] or "CookiesDB"
            if auth_info.get("username") and not found["username"]:
                found["username"] = auth_info["username"]
                found["source"] = found["source"] or "CookiesDB"

    # 4) Resolve Username <-> UserId via public Users API if one half is missing
    if resolve_api and found["user_id"] and not found["username"]:
        api_name = fetch_roblox_username_by_id(found["user_id"])
        if api_name:
            found["username"] = api_name
    elif resolve_api and found["username"] and not found["user_id"]:
        api_uid = fetch_roblox_id_by_username(found["username"])
        if api_uid:
            found["user_id"] = api_uid

    return found


def is_package_running(pkg: str) -> bool:
    """Check whether any process for pkg is currently alive (returns True if non-root can't inspect)."""
    has_root, _ = detect_root_mode()
    if not has_root:
        return True
    res = run_root(f"pidof {shlex.quote(pkg)}", timeout=10)
    if res.returncode == 0 and res.stdout.strip():
        return True
    # Fallback via ps for ROMs where pidof truncates long package names
    res_ps = run_root(f"ps -A 2>/dev/null | grep -F {shlex.quote(pkg)} | grep -v grep", timeout=10)
    return res_ps.returncode == 0 and bool(res_ps.stdout.strip())


def get_package_rss_mb(pkg: str) -> int:
    """Return approximate resident memory (MB) of pkg via /proc/<pid>/status, or -1 if unavailable."""
    has_root, _ = detect_root_mode()
    if not has_root:
        return -1
    q_pkg = shlex.quote(pkg)
    cmd = (
        f'P=$(pidof {q_pkg} 2>/dev/null | awk \'{{print $1}}\'); '
        'if [ -n "$P" ] && [ -r "/proc/$P/status" ]; then '
        'awk \'/VmRSS:/ {print $2}\' "/proc/$P/status"; fi'
    )
    res = run_root(cmd, timeout=6)
    if res.returncode == 0:
        kb_str = res.stdout.replace("\r", "").strip()
        if kb_str.isdigit():
            return max(0, int(kb_str) // 1024)
    return -1


def clear_package_cache(pkg: str) -> None:
    """Safely trim Roblox cache directories without touching login/cookies/settings."""
    has_root, _ = detect_root_mode()
    if not has_root:
        return
    q_pkg = shlex.quote(pkg)
    run_root(
        f"rm -rf /data/data/{q_pkg}/cache/* /data/data/{q_pkg}/code_cache/* "
        f"/sdcard/Android/data/{q_pkg}/cache/* 2>/dev/null || true",
        timeout=15,
    )


def _find_delta_autoexecute_dirs(accounts: list[dict] | None = None, sdcard_root: str = "/sdcard") -> list[tuple[str, bool]]:
    """Discover Delta Autoexecute directories. Returns list of (dir_path, requires_root)."""
    found: list[tuple[str, bool]] = []
    seen: set[str] = set()

    def _add(path: str, needs_root: bool) -> None:
        norm = os.path.normpath(path)
        if norm not in seen:
            seen.add(norm)
            found.append((norm, needs_root))

    # 1) Standard Delta storage paths (/storage/emulated/0/Delta/Autoexecute -> /sdcard/Delta/Autoexecute)
    delta_base = os.path.join(sdcard_root, "Delta")
    if os.path.isdir(delta_base):
        auto_dir = os.path.join(delta_base, "Autoexecute")
        if not os.path.isdir(auto_dir):
            try:
                os.makedirs(auto_dir, exist_ok=True)
            except Exception:
                pass
        if os.path.isdir(auto_dir):
            _add(auto_dir, False)

    # 2) Any cloned Delta folders directly on /sdcard (e.g. Delta1, Delta2, DeltaX...)
    try:
        if os.path.isdir(sdcard_root):
            for entry in sorted(os.listdir(sdcard_root)):
                if not entry.lower().startswith("delta"):
                    continue
                cand_base = os.path.join(sdcard_root, entry)
                if not os.path.isdir(cand_base):
                    continue
                for sub in ("Autoexecute", "autoexecute", "AutoExecute"):
                    sub_path = os.path.join(cand_base, sub)
                    if os.path.isdir(sub_path):
                        _add(sub_path, False)
                        break
    except Exception:
        pass

    # 3) App-scoped Delta directories (for newer/cloned Delta builds under Android/data or /data/data)
    has_root, _ = detect_root_mode()
    if has_root:
        pkgs = [a["package"] for a in (accounts or []) if a.get("package")]
        search_globs = [
            "/sdcard/Delta*/Autoexecute",
            "/sdcard/Delta*/autoexecute",
            "/sdcard/Android/data/*/files/gloop/external/Autoexecute",
            "/sdcard/Android/data/*/files/Delta/Autoexecute",
        ]
        for pkg in pkgs:
            search_globs.append(f"/data/data/{pkg}/files/gloop/external/Autoexecute")
            search_globs.append(f"/data/data/{pkg}/files/Delta/Autoexecute")
        glob_str = " ".join(search_globs)
        res = run_root(f'for d in {glob_str}; do [ -d "$d" ] && echo "$d"; done', timeout=10)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                d = line.replace("\r", "").strip()
                if d:
                    _add(d, d.startswith("/data/"))

    return found


def sync_heartbeat_to_delta(
    port: int = 8765,
    accounts: list[dict] | None = None,
    base_dir: str = "",
    sdcard_root: str = "/sdcard",
) -> list[str]:
    """Automatically copy heartbeat.lua into Delta's Autoexecute folder(s) as rj_heartbeat.lua."""
    root_dir = base_dir or BASE_DIR
    src_candidates = [
        os.path.join(root_dir, "heartbeat.lua"),
        os.path.join(BASE_DIR, "heartbeat.lua"),
        "/sdcard/Download/roblox-rejoin/heartbeat.lua",
    ]
    src_path = next((p for p in src_candidates if os.path.isfile(p)), "")
    if not src_path:
        return []

    try:
        with open(src_path, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception:
        return []

    # Keep PORT synchronized with config.json
    content = re.sub(r"(?m)^local\s+PORT\s*=\s*\d+", f"local PORT = {int(port)}", content, count=1)
    content_bytes = content.replace("\r\n", "\n").encode("utf-8")

    targets = _find_delta_autoexecute_dirs(accounts=accounts, sdcard_root=sdcard_root)
    if not targets:
        return []

    synced: list[str] = []
    for target_dir, needs_root in targets:
        dest_file = os.path.join(target_dir, "rj_heartbeat.lua")
        if not needs_root:
            try:
                if os.path.isfile(dest_file):
                    with open(dest_file, "rb") as rf:
                        if rf.read() == content_bytes:
                            synced.append(dest_file)
                            continue
                with open(dest_file, "wb") as wf:
                    wf.write(content_bytes)
                synced.append(dest_file)
                continue
            except Exception:
                # Fall through to root copy if Android scoped storage blocked direct write
                pass

        has_root, _ = detect_root_mode()
        if not has_root:
            continue

        tmp_dir = tempfile.mkdtemp(prefix="rbx_hb_")
        tmp_file = os.path.join(tmp_dir, "rj_heartbeat.lua")
        try:
            with open(tmp_file, "wb") as wf:
                wf.write(content_bytes)
            os.chmod(tmp_file, 0o644)
            q_tmp = shlex.quote(tmp_file)
            q_dest = shlex.quote(dest_file)
            q_dir = shlex.quote(target_dir)
            cmd = (
                f"cp -f {q_tmp} {q_dest} && chmod 644 {q_dest} && "
                f"(UG=$(stat -c '%u:%g' {q_dir} 2>/dev/null); [ -n \"$UG\" ] && chown \"$UG\" {q_dest} 2>/dev/null || true)"
            )
            res = run_root(cmd, timeout=10)
            if res.returncode == 0:
                synced.append(dest_file)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return synced


def self_update_from_github(config_path: str) -> int:
    """Download latest rejoin_tool.py & heartbeat.lua from GitHub and re-sync Delta Autoexecute."""
    cfg = ensure_default_config(config_path)
    base_url = str(cfg.get("repo_raw_url") or DEFAULT_REPO_RAW_URL).rstrip("/")
    tool_dir = os.path.dirname(os.path.abspath(__file__))
    stamp = int(time.time())

    print(f"Dang cap nhat tu: {base_url} ...")
    for fname in ("rejoin_tool.py", "heartbeat.lua"):
        url = f"{base_url}/{fname}?t={stamp}"
        dest = os.path.join(tool_dir, fname)
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "UGPhone-Roblox-Rejoin/2.0", "Cache-Control": "no-cache"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status != 200:
                    print(f"[ERR] Tai {fname} that bai (HTTP {resp.status})")
                    return 1
                data = resp.read().replace(b"\r\n", b"\n")
            if not data.strip():
                print(f"[ERR] Tep {fname} rong.")
                return 1
            with open(dest, "wb") as wf:
                wf.write(data)
            if fname.endswith(".py"):
                try:
                    os.chmod(dest, 0o755)
                except Exception:
                    pass
            print(f"  [OK] Da cap nhat {fname} ({len(data)} bytes)")
        except Exception as exc:
            print(f"[ERR] Loi tai {fname}: {exc}")
            return 1

    # Migrate old default timeouts cleanly & backfill missing user_id from username
    cfg_changed = False
    if cfg.get("grace_period_sec") == 95:
        cfg["grace_period_sec"] = 100
        cfg_changed = True
    if cfg.get("heartbeat_timeout_sec") == 75:
        cfg["heartbeat_timeout_sec"] = 120
        cfg_changed = True
    if cfg.get("presence_offline_strikes") == 3:
        cfg["presence_offline_strikes"] = 4
        cfg_changed = True
    for acc in cfg.get("accounts", []):
        if not str(acc.get("user_id") or "").strip().isdigit():
            cand_name = str(acc.get("heartbeat_id") or acc.get("name") or "").strip()
            uid = fetch_roblox_id_by_username(cand_name)
            if uid:
                acc["user_id"] = uid
                cfg_changed = True
                print(f"  [OK] Tu dong bo sung UserId={uid} cho {cand_name}")
    if cfg_changed:
        save_config(config_path, cfg)

    if bool(cfg.get("auto_sync_delta_heartbeat", True)):
        synced = sync_heartbeat_to_delta(
            port=int(cfg.get("port", 8765)),
            accounts=cfg.get("accounts", []),
            base_dir=tool_dir,
        )
        if synced:
            print(f"  [OK] Da cap nhat Delta Autoexecute: {', '.join(synced)}")
    print("[OK] Cap nhat hoan tat.")
    return 0


def apply_ugphone_optimizations(accounts: list[dict], keep_screen_on: bool = False) -> None:
    """Prevent Android Doze / App Standby from freezing Termux or Roblox on UGPhone."""
    acquire_wake_lock()
    has_root, _ = detect_root_mode()
    if not has_root:
        return
    cmds = [
        "dumpsys deviceidle whitelist +com.termux >/dev/null 2>&1 || true",
        "cmd appops set com.termux RUN_IN_BACKGROUND allow >/dev/null 2>&1 || true",
        "cmd appops set com.termux RUN_ANY_IN_BACKGROUND allow >/dev/null 2>&1 || true",
    ]
    for acc in accounts:
        q_pkg = shlex.quote(acc["package"])
        cmds.append(f"dumpsys deviceidle whitelist +{q_pkg} >/dev/null 2>&1 || true")
    if keep_screen_on:
        cmds.append("svc power stayon true >/dev/null 2>&1 || true")
    try:
        run_root("; ".join(cmds), timeout=20)
    except Exception:
        pass


def normalize_roblox_url(raw_url: str, fallback_place_id: str = DEFAULT_PLACE_ID) -> str:
    """Convert Roblox web links / VIP share links into Android deep links when applicable."""
    url = (raw_url or "").strip()
    if not url:
        return f"roblox://placeId={fallback_place_id}"
    if url.lower().startswith("roblox://"):
        return url

    parsed = urlparse(url)
    qs = parse_qs(parsed.query)

    # Modern Roblox share link: https://www.roblox.com/share?code=...&type=Server
    if "/share" in parsed.path.lower() and qs.get("code"):
        code = qs["code"][0].strip()
        stype = (qs.get("type") or ["Server"])[0].strip()
        return f"roblox://navigation/share_links?code={code}&type={stype}"

    # Legacy VIP link: https://www.roblox.com/games/8304191830/...?privateServerLinkCode=...
    m_place = re.search(r"/games/(\d+)", parsed.path)
    place_id = m_place.group(1) if m_place else (qs.get("placeId") or [fallback_place_id])[0]
    link_code = (qs.get("privateServerLinkCode") or qs.get("linkCode") or [""])[0].strip()
    if place_id and link_code:
        return f"roblox://experiences/start?placeId={place_id}&linkCode={link_code}"
    if m_place:
        return f"roblox://placeId={place_id}"
    return url


def extract_place_id_from_target(acc: dict, defaults: dict) -> str:
    """Extract target numeric Place ID from account or defaults (defaults to 8304191830)."""
    for candidate in (
        acc.get("place_id"),
        defaults.get("place_id"),
    ):
        s = str(candidate or "").strip()
        if s.isdigit():
            return s

    join_url = str(acc.get("join_url") or defaults.get("join_url") or "").strip()
    if join_url:
        m = re.search(r"(?:placeId=|/games/)(\d+)", join_url, re.I)
        if m:
            return m.group(1)

    return DEFAULT_PLACE_ID


def build_join_url(acc: dict, defaults: dict) -> tuple[str, str]:
    """Return (primary_deep_link, fallback_deep_link) for launching Roblox into the target game."""
    join_url = (acc.get("join_url") or defaults.get("join_url") or "").strip()
    place_id = extract_place_id_from_target(acc, defaults)

    if join_url:
        primary = normalize_roblox_url(join_url, place_id)
        fallback = join_url if join_url != primary else f"roblox://experiences/start?placeId={place_id}"
        return primary, fallback

    code = str(acc.get("private_server_code") or defaults.get("private_server_code") or "").strip()
    if code:
        if code.lower().startswith(("http://", "https://", "roblox://")):
            primary = normalize_roblox_url(code, place_id)
            return primary, code
        return (
            f"roblox://experiences/start?placeId={place_id}&linkCode={code}",
            f"https://www.roblox.com/games/{place_id}?privateServerLinkCode={code}",
        )

    return f"roblox://placeId={place_id}", f"roblox://experiences/start?placeId={place_id}"


def force_stop_package(pkg: str) -> None:
    has_root, _ = detect_root_mode()
    if not has_root:
        return
    run_root(f"am force-stop {shlex.quote(pkg)}", timeout=15)


def open_app_only(pkg: str) -> tuple[bool, str]:
    """Launch Roblox main launcher activity first so app/executor initializes cleanly."""
    q_pkg = shlex.quote(pkg)
    res_cmp = run_android_shell(f"cmd package resolve-activity --brief {q_pkg}", timeout=10, prefer_root=True)
    cmp_line = ""
    if res_cmp.returncode == 0 and res_cmp.stdout.strip():
        for line in reversed(res_cmp.stdout.splitlines()):
            line = line.replace("\r", "").strip()
            if "/" in line and not line.lower().startswith("priority"):
                cmp_line = line
                break

    if cmp_line:
        res = run_android_shell(f"am start --user 0 -n {shlex.quote(cmp_line)}", timeout=20, prefer_root=True)
        if res.returncode == 0 and "Error:" not in res.stdout and "Exception" not in res.stdout:
            return True, res.stdout.strip()

    res_mk = run_android_shell(
        f"monkey -p {q_pkg} -c android.intent.category.LAUNCHER 1",
        timeout=20,
        prefer_root=True,
    )
    if res_mk.returncode != 0:
        return False, (res_mk.stderr or res_mk.stdout).strip()
    return True, res_mk.stdout.strip()


def _resolve_protocol_activity(pkg: str) -> str:
    """Resolve Roblox protocol launch activity for custom clones when -p VIEW fails."""
    has_root, _ = detect_root_mode()
    if not has_root:
        return ""
    res = run_root(
        f"dumpsys package {shlex.quote(pkg)} 2>/dev/null | grep -oE '{re.escape(pkg)}/[^ ]*ActivityProtocolLaunch[^ ]*' | head -n 1",
        timeout=10,
    )
    if res.returncode == 0:
        comp = res.stdout.replace("\r", "").strip()
        if "/" in comp:
            return comp
    return ""


def launch_package(pkg: str, join_url: str, activity: str = "", fallback_url: str = "") -> tuple[bool, str]:
    """Launch Roblox package directly into target game with automatic fallback."""
    q_pkg = shlex.quote(pkg)
    has_root, _ = detect_root_mode()
    user_flag = "--user 0 " if has_root else ""

    def _try_cmd(cmd: str) -> tuple[bool, str]:
        res = run_android_shell(cmd, timeout=20, prefer_root=True)
        out = (res.stdout + "\n" + res.stderr).strip()
        if res.returncode != 0 or "Error:" in res.stdout or "Exception" in res.stdout:
            return False, out
        return True, res.stdout.strip()

    urls_to_try = [join_url]
    if fallback_url and fallback_url != join_url:
        urls_to_try.append(fallback_url)

    last_err = ""
    for url in urls_to_try:
        q_url = shlex.quote(url)
        if activity.strip():
            comp = shlex.quote(f"{pkg}/{activity.strip()}")
            ok, out = _try_cmd(f"am start {user_flag}-f 0x10000000 -a android.intent.action.VIEW -d {q_url} -n {comp}")
            if ok:
                return True, out
            last_err = out

        ok, out = _try_cmd(f"am start {user_flag}-f 0x10000000 -a android.intent.action.VIEW -d {q_url} -p {q_pkg}")
        if ok:
            return True, out
        last_err = out

        proto_comp = _resolve_protocol_activity(pkg)
        if proto_comp:
            ok, out = _try_cmd(
                f"am start {user_flag}-f 0x10000000 -a android.intent.action.VIEW -d {q_url} -n {shlex.quote(proto_comp)}"
            )
            if ok:
                return True, out
            last_err = out

    return False, last_err


def check_roblox_log_state(pkg: str, last_launch: float) -> tuple[str, str, float]:
    """Inspect newest Roblox Android log tail. Returns (state, detail, file_mtime) where state is '', 'teleporting', or 'error'."""
    has_root, _ = detect_root_mode()
    if not has_root or last_launch <= 0:
        return "", "", 0.0
    q_pkg = shlex.quote(pkg)
    cmd = (
        f'PKG={q_pkg}; '
        'LATEST=$(ls -1t "/data/data/$PKG/files/appData/logs/"*.log '
        '"/sdcard/Android/data/$PKG/files/appData/logs/"*.log 2>/dev/null | head -n 1); '
        'if [ -n "$LATEST" ] && [ -f "$LATEST" ]; then '
        'MT=$(stat -c "%Y" "$LATEST" 2>/dev/null || echo 0); '
        'echo "===MT:$MT==="; tail -n 80 "$LATEST" 2>/dev/null; fi'
    )
    res = run_root(cmd, timeout=8)
    stdout_clean = res.stdout.replace("\r", "")
    if res.returncode != 0 or "===MT:" not in stdout_clean:
        return "", "", 0.0

    header, _, tail_text = stdout_clean.partition("===\n")
    mt_str = header.replace("===MT:", "").replace("===", "").strip()
    try:
        mtime = float(mt_str)
    except ValueError:
        return "", "", 0.0

    # Ignore log files older than current launch session
    if mtime < (last_launch + 15.0):
        return "", "", mtime

    last_err_idx = -1
    last_err_label = ""
    last_reconn_idx = -1
    last_tele_idx = -1

    lines = tail_text.splitlines()
    for idx, line in enumerate(lines):
        if RECONNECT_LOG_PATTERN.search(line):
            last_reconn_idx = idx
        if TELEPORT_LOG_PATTERN.search(line):
            last_tele_idx = idx
        for label, rx in FATAL_LOG_PATTERNS:
            if rx.search(line):
                last_err_idx = idx
                last_err_label = label
                break

    # If a server teleport happened at/after the last reconnect or error, mark teleporting (never false disconnect!)
    if last_tele_idx >= 0 and last_tele_idx >= last_err_idx and last_tele_idx >= last_reconn_idx:
        if (time.time() - mtime) <= 90.0:
            return "teleporting", "log_teleport", mtime

    if last_err_idx >= 0 and last_err_idx > last_reconn_idx and last_err_idx > last_tele_idx:
        return "error", last_err_label, mtime
    return "", "", mtime


class WatchdogState:
    def __init__(
        self,
        accounts: list[dict],
        defaults: dict,
        config_path: str = "",
        teleport_grace_sec: float = 150.0,
        strict_place_check: bool = False,
    ):
        self.lock = threading.Lock()
        self.accounts = accounts
        self.defaults = defaults
        self.accounts_by_pkg: dict[str, dict] = {a["package"]: a for a in accounts}
        self.config_path = config_path
        self.teleport_grace_sec = max(30.0, float(teleport_grace_sec))
        self.strict_place_check = bool(strict_place_check)
        self.status: dict[str, dict] = {}
        self.alias_map: dict[str, str] = {}
        self.runtime_cookies: dict[str, str] = {}

        for acc in accounts:
            pkg = acc["package"]
            target_pid = extract_place_id_from_target(acc, defaults)
            self.status[pkg] = {
                "target_place_id": target_pid,
                "target_universe_id": "",
                "last_heartbeat": None,
                "ever_received_hb": False,
                "hb_place_id": "",
                "hb_universe_id": "",
                "hb_job_id": "",
                "hb_wave": 0,
                "hb_wave_changed_at": 0.0,
                "teleport_at": 0.0,
                "teleporting_until": 0.0,
                "teleport_from_job": "",
                "disconnect_signal": "",
                "disconnect_at": 0.0,
                "log_disconnect_label": "",
                "log_disconnect_since": 0.0,
                "presence_type": None,
                "presence_place_id": "",
                "presence_root_place_id": "",
                "presence_universe_id": "",
                "presence_location": "",
                "presence_updated_at": 0.0,
                "offline_strikes": 0,
                "last_launch": 0.0,
                "rejoin_count": 0,
                "recent_rejoins": [],
                "last_reason": "init",
                "extra": "",
                "source": "",
            }
            if acc.get("_runtime_cookie"):
                self.runtime_cookies[pkg] = acc["_runtime_cookie"]
            elif acc.get("cookie"):
                self.runtime_cookies[pkg] = str(acc["cookie"]).strip()
            self._register_aliases_locked(acc)

    def _register_aliases_locked(self, acc: dict) -> None:
        pkg = acc["package"]
        for key_field in ("package", "heartbeat_id", "user_id", "name"):
            val = str(acc.get(key_field, "")).strip().lower()
            if val:
                self.alias_map[val] = pkg

    def _persist_bound_identity(self, pkg: str, username: str, user_id: str) -> None:
        if not self.config_path or not os.path.exists(self.config_path):
            return
        try:
            cfg = load_config(self.config_path)
            updated = False
            for entry in cfg.get("accounts", []):
                if entry.get("package") == pkg:
                    if username and not entry.get("heartbeat_id"):
                        entry["heartbeat_id"] = username
                        updated = True
                    if user_id and not entry.get("user_id"):
                        entry["user_id"] = user_id
                        updated = True
                    if username and (not entry.get("name") or str(entry.get("name")).startswith("Clone ")):
                        entry["name"] = username
                        updated = True
            if updated:
                save_config(self.config_path, cfg)
        except Exception:
            pass

    def _resolve_target_pkg_locked(
        self, identifier: str, user_id: str, pkg_hint: str
    ) -> tuple[str | None, tuple[str, str, str] | None]:
        for candidate in (pkg_hint, user_id, identifier):
            key = str(candidate or "").strip().lower()
            if key and key in self.alias_map:
                return self.alias_map[key], None

        if identifier or user_id:
            unbound = []
            for acc in self.accounts:
                p = acc["package"]
                st = self.status[p]
                if not acc.get("heartbeat_id") and not acc.get("user_id"):
                    unbound.append((st["last_launch"], p, acc))
            if not unbound and len(self.accounts) == 1:
                only = self.accounts[0]
                unbound.append((self.status[only["package"]]["last_launch"], only["package"], only))
            if unbound:
                unbound.sort(key=lambda x: x[0], reverse=True)
                _, chosen_pkg, chosen_acc = unbound[0]
                if identifier and not chosen_acc.get("heartbeat_id"):
                    chosen_acc["heartbeat_id"] = identifier.strip()
                if user_id and not chosen_acc.get("user_id"):
                    chosen_acc["user_id"] = user_id.strip()
                if identifier and (not chosen_acc.get("name") or str(chosen_acc.get("name")).startswith("Clone ")):
                    chosen_acc["name"] = identifier.strip()
                self._register_aliases_locked(chosen_acc)
                return chosen_pkg, (chosen_pkg, chosen_acc.get("heartbeat_id", ""), chosen_acc.get("user_id", ""))
        return None, None

    def mark_teleporting(self, pkg: str, event_ts: float | None = None, reason: str = "") -> bool:
        """Grant teleport protection window based on event_ts so server transfers never trigger false rejoin."""
        now = time.time()
        ts = min(event_ts, now) if event_ts is not None else now
        with self.lock:
            st = self.status.get(pkg)
            if not st:
                return False
            new_until = ts + self.teleport_grace_sec
            if new_until <= now:
                return False
            was_tele = now < st["teleporting_until"]
            if new_until > st["teleporting_until"]:
                st["teleporting_until"] = new_until
                st["teleport_at"] = max(st["teleport_at"], ts)
                if st["hb_job_id"]:
                    st["teleport_from_job"] = st["hb_job_id"]
            st["offline_strikes"] = 0
            st["log_disconnect_since"] = 0.0
            st["log_disconnect_label"] = ""
            if reason:
                st["extra"] = reason
            return not was_tele

    def record_ping(
        self,
        identifier: str,
        user_id: str = "",
        pkg_hint: str = "",
        extra: str = "",
        source: str = "http",
        ping_ts: float | None = None,
        place_id: str = "",
        universe_id: str = "",
        job_id: str = "",
        wave: int | str = 0,
        status_flag: str = "ok",
    ) -> tuple[bool, bool, str]:
        """Record heartbeat, teleport, or disconnect event from heartbeat.lua."""
        now = time.time()
        ts = min(ping_ts, now) if ping_ts is not None else now
        auto_bound_info = None

        with self.lock:
            target_pkg, auto_bound_info = self._resolve_target_pkg_locked(identifier, user_id, pkg_hint)
            if not target_pkg:
                return False, False, f"unknown id='{identifier}' uid='{user_id}' pkg='{pkg_hint}'"

            st = self.status[target_pkg]
            if ping_ts is not None and st["last_launch"] > 0 and ping_ts < (st["last_launch"] - 2.0):
                return False, False, f"stale file hb ({target_pkg})"

            st["ever_received_hb"] = True
            st["source"] = source
            clean_job = str(job_id or "").strip()
            if place_id and place_id.isdigit():
                st["hb_place_id"] = place_id
            if universe_id and universe_id.isdigit():
                st["hb_universe_id"] = universe_id

            acc_name = self.accounts_by_pkg[target_pkg].get("name", target_pkg)

            if status_flag == "teleporting":
                new_until = ts + self.teleport_grace_sec
                was_tele = now < st["teleporting_until"]
                if new_until > st["teleporting_until"]:
                    st["teleporting_until"] = new_until
                    st["teleport_at"] = max(st["teleport_at"], ts)
                    if clean_job:
                        st["teleport_from_job"] = clean_job
                st["offline_strikes"] = 0
                st["disconnect_signal"] = ""
                st["disconnect_at"] = 0.0
                st["log_disconnect_since"] = 0.0
                st["log_disconnect_label"] = ""
                st["hb_wave"] = 0
                st["hb_wave_changed_at"] = 0.0
                st["last_heartbeat"] = max(st["last_heartbeat"] or 0.0, ts)
                detail = f"{acc_name} ({target_pkg}) TELEPORTING ({extra or 'server transfer'})"
                first_ping = not was_tele
            elif status_flag == "disconnected":
                # Ignore stale disconnect signals if currently teleporting
                if now < st["teleporting_until"] and ts <= (st["teleport_at"] + 15.0):
                    return True, False, f"{acc_name} ({target_pkg}) ignored disconnect during teleport"
                st["disconnect_signal"] = extra or "ErrorPrompt"
                st["disconnect_at"] = now
                detail = f"{acc_name} ({target_pkg}) DISCONNECT: {st['disconnect_signal']}"
                first_ping = True
            else:
                prev_hb = st["last_heartbeat"]
                prev_job = st["hb_job_id"]
                switched_job = bool(clean_job) and bool(prev_job) and clean_job != prev_job
                if clean_job:
                    st["hb_job_id"] = clean_job
                first_ping = prev_hb is None or switched_job
                if prev_hb is None or ts > prev_hb:
                    st["last_heartbeat"] = ts
                st["extra"] = extra
                st["offline_strikes"] = 0
                st["disconnect_signal"] = ""
                st["disconnect_at"] = 0.0

                # Track current match wave for stuck-wave auto-rejoin (wave == 0 in Lobby -> resets cleanly)
                try:
                    wave_int = int(str(wave or "0").strip())
                except ValueError:
                    wave_int = 0
                if wave_int <= 0:
                    st["hb_wave"] = 0
                    st["hb_wave_changed_at"] = 0.0
                elif switched_job or wave_int != st["hb_wave"] or st["hb_wave_changed_at"] == 0.0:
                    st["hb_wave"] = wave_int
                    st["hb_wave_changed_at"] = ts

                # Clear teleport protection once fresh ping arrives from the new server
                if st["teleporting_until"] > 0.0:
                    switched_server = bool(clean_job) and clean_job != st["teleport_from_job"]
                    if switched_server or ts > (st["teleport_at"] + 12.0):
                        st["teleporting_until"] = 0.0
                        st["teleport_from_job"] = ""
                detail = f"{acc_name} ({target_pkg}) via {source}"

        if auto_bound_info:
            b_pkg, b_name, b_uid = auto_bound_info
            log(f"[AUTO-BIND] Gan tu dong {b_pkg} <-> Name={b_name or '?'}, UserId={b_uid or '?'}")
            self._persist_bound_identity(b_pkg, b_name, b_uid)

        return True, first_ping, detail

    def update_presence(self, pkg: str, item: dict) -> None:
        now = time.time()
        with self.lock:
            st = self.status.get(pkg)
            if not st:
                return
            p_type = item.get("userPresenceType")
            p_place = str(item.get("placeId") or "").strip()
            p_root = str(item.get("rootPlaceId") or "").strip()
            p_univ = str(item.get("universeId") or "").strip()
            p_loc = str(item.get("lastLocation") or "").strip()

            st["presence_type"] = p_type
            st["presence_place_id"] = p_place
            st["presence_root_place_id"] = p_root
            st["presence_universe_id"] = p_univ
            st["presence_location"] = p_loc
            st["presence_updated_at"] = now

            if p_type == 2:
                # Account is IN-GAME (including any match/raid/sub-place server after teleport).
                if not self.strict_place_check:
                    st["offline_strikes"] = 0
                    return
                target_pid = st["target_place_id"]
                target_uid = st["target_universe_id"]
                has_meta = any(x.isdigit() for x in (p_place, p_root, p_univ))
                if not has_meta or not target_uid:
                    st["offline_strikes"] = 0
                else:
                    matched = (
                        (target_pid and (p_place == target_pid or p_root == target_pid))
                        or (target_uid and p_univ == target_uid)
                    )
                    st["offline_strikes"] = 0 if matched else (st["offline_strikes"] + 1)
            else:
                # During an active teleport, Presence temporarily drops to Online(1)/Offline(0): never count strike!
                if now < st["teleporting_until"]:
                    st["offline_strikes"] = 0
                else:
                    st["offline_strikes"] += 1

    def mark_launched(self, pkg: str, reason: str) -> None:
        now = time.time()
        with self.lock:
            st = self.status[pkg]
            st["last_launch"] = now
            st["last_heartbeat"] = None
            st["hb_job_id"] = ""
            st["hb_wave"] = 0
            st["hb_wave_changed_at"] = 0.0
            st["teleport_at"] = 0.0
            st["teleporting_until"] = 0.0
            st["teleport_from_job"] = ""
            st["disconnect_signal"] = ""
            st["disconnect_at"] = 0.0
            st["log_disconnect_label"] = ""
            st["log_disconnect_since"] = 0.0
            st["offline_strikes"] = 0
            st["rejoin_count"] += 1
            st["recent_rejoins"] = [t for t in st["recent_rejoins"] if now - t < 600] + [now]
            st["last_reason"] = reason

    def snapshot(self) -> list[dict]:
        with self.lock:
            now = time.time()
            rows = []
            for acc in self.accounts:
                pkg = acc["package"]
                st = self.status[pkg]
                hb = st["last_heartbeat"]
                p_type = st["presence_type"]
                tele_rem = max(0, int(st["teleporting_until"] - now))
                rows.append({
                    "name": acc.get("name", pkg),
                    "package": pkg,
                    "user_id": acc.get("user_id", ""),
                    "target_place_id": st["target_place_id"],
                    "current_place_id": st["hb_place_id"] or st["presence_place_id"] or "",
                    "presence": PRESENCE_LABELS.get(p_type, "?") if p_type is not None else "-",
                    "teleporting_sec": tele_rem,
                    "offline_strikes": st["offline_strikes"],
                    "hb_active": st["ever_received_hb"],
                    "hb_age_sec": round(now - hb, 1) if hb is not None else None,
                    "wave": st["hb_wave"],
                    "wave_age_sec": round(now - st["hb_wave_changed_at"], 1) if st["hb_wave"] > 0 and st["hb_wave_changed_at"] > 0 else 0,
                    "launch_age_sec": round(now - st["last_launch"], 1) if st["last_launch"] > 0 else None,
                    "rejoin_count": st["rejoin_count"],
                    "last_reason": st["last_reason"],
                })
            return rows


class ReusableHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def make_handler(wd_state: WatchdogState, verbose_ping: bool):
    class HeartbeatHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _handle_event(self, endpoint: str, ident: str, uid: str, pkg: str, pid: str, gid: str, job: str, wave: str, extra: str, status_flag: str) -> None:
            if endpoint == "/teleport" or status_flag == "teleporting":
                st_flag = "teleporting"
            elif endpoint == "/disconnect" or status_flag == "disconnected":
                st_flag = "disconnected"
            else:
                st_flag = "ok"

            ok, first_ping, detail = wd_state.record_ping(
                ident,
                uid,
                pkg,
                extra,
                source="http",
                place_id=pid,
                universe_id=gid,
                job_id=job,
                wave=wave,
                status_flag=st_flag,
            )
            if ok:
                if st_flag == "teleporting":
                    if first_ping or verbose_ping:
                        log(f"[TELEPORT] {detail} (tam dung canh {wd_state.teleport_grace_sec:.0f}s)")
                elif st_flag == "disconnected":
                    log(f"[DISCONNECT-SIGNAL] {detail}")
                elif first_ping or verbose_ping:
                    log(f"[PING-OK] {detail} (id={ident or '?'} uid={uid or '?'} place={pid or '?'})")
                self._send_json(200, {"ok": True, "matched": detail})
            else:
                log(f"[PING-UNKNOWN] {detail}")
                self._send_json(404, {"ok": False, "error": detail})

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/ping", "/disconnect", "/teleport"):
                qs = parse_qs(parsed.query)
                ident = (qs.get("id") or qs.get("user") or [""])[0]
                uid = (qs.get("uid") or [""])[0]
                pkg = (qs.get("pkg") or [""])[0]
                pid = (qs.get("pid") or qs.get("placeId") or [""])[0]
                gid = (qs.get("gid") or qs.get("gameId") or [""])[0]
                job = (qs.get("job") or qs.get("jobId") or [""])[0]
                wave = (qs.get("wave") or ["0"])[0]
                extra = (qs.get("info") or qs.get("msg") or [""])[0]
                st_flag = (qs.get("status") or ["ok"])[0]
                self._handle_event(parsed.path, ident, uid, pkg, pid, gid, job, wave, extra, st_flag)
                return

            if parsed.path == "/status":
                self._send_json(200, {"ok": True, "accounts": wd_state.snapshot()})
                return

            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path not in ("/ping", "/disconnect", "/teleport"):
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(min(length, 8192)) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}

            self._handle_event(
                parsed.path,
                str(data.get("id") or data.get("user") or ""),
                str(data.get("uid") or ""),
                str(data.get("pkg") or ""),
                str(data.get("pid") or data.get("placeId") or ""),
                str(data.get("gid") or data.get("gameId") or ""),
                str(data.get("job") or data.get("jobId") or ""),
                str(data.get("wave") or "0"),
                str(data.get("info") or data.get("msg") or ""),
                str(data.get("status") or "ok"),
            )

        def log_message(self, format: str, *args) -> None:
            return

    return HeartbeatHandler


def _ingest_heartbeat_entry(
    wd_state: WatchdogState,
    fpath: str,
    mtime: float,
    body: str,
    now: float,
    hb_timeout: float,
    verbose_ping: bool,
) -> bool:
    if mtime <= 0 or (now - mtime) > (hb_timeout + 30):
        return False

    body = body.strip()
    ident = uid = pid = gid = job = extra = ""
    wave_val = 0
    st_flag = "ok"
    try:
        data = json.loads(body)
        ident = str(data.get("id") or data.get("user") or "").strip()
        uid = str(data.get("uid") or "").strip()
        pid = str(data.get("pid") or "").strip()
        gid = str(data.get("gid") or "").strip()
        job = str(data.get("job") or "").strip()
        wave_val = data.get("wave") or 0
        extra = str(data.get("info") or "").strip()
        st_flag = str(data.get("status") or "ok").strip()
    except Exception:
        m_uid = re.search(r"rj_hb_(\d+)\.json$", fpath.strip())
        if m_uid:
            uid = m_uid.group(1)

    pkg_hint = ""
    m_pkg = re.search(r"/(?:data/data|Android/data)/([^/]+)/", fpath)
    if m_pkg:
        pkg_hint = m_pkg.group(1)

    if not ident and not uid and not pkg_hint:
        return False

    ok, first_ping, detail = wd_state.record_ping(
        ident,
        uid,
        pkg_hint,
        extra=extra,
        source="file",
        ping_ts=mtime,
        place_id=pid,
        universe_id=gid,
        job_id=job,
        wave=wave_val,
        status_flag=st_flag,
    )
    if ok:
        if st_flag == "teleporting":
            if first_ping or verbose_ping:
                log(f"[TELEPORT-FILE] {detail}")
        elif st_flag == "disconnected":
            log(f"[DISCONNECT-FILE] {detail}")
        elif first_ping or verbose_ping:
            log(f"[PING-OK] {detail} (id={ident or '?'} uid={uid or '?'})")
    return ok


def poll_file_heartbeats(
    wd_state: WatchdogState,
    accounts: list[dict],
    hb_timeout: float,
    verbose_ping: bool,
    sdcard_root: str = "/sdcard",
) -> None:
    """Read rj_hb_*.json directly via Python (zero su/FUSE stall), with targeted root fallback."""
    now = time.time()
    seen_real: set[str] = set()
    matched_any = False

    # 1) Fast direct Python scan (no su spawn, no full-SD wildcard stall)
    direct_globs = [
        os.path.join(sdcard_root, "Delta", "Workspace", "rj_hb_*.json"),
        os.path.join(sdcard_root, "Delta*", "Workspace", "rj_hb_*.json"),
        os.path.join(sdcard_root, "Delta*", "workspace", "rj_hb_*.json"),
        os.path.join(sdcard_root, "Download", "roblox-rejoin", "rj_hb_*.json"),
    ]
    for pattern in direct_globs:
        try:
            for fpath in glob.glob(pattern):
                real = os.path.realpath(fpath)
                if real in seen_real or not os.path.isfile(fpath):
                    continue
                seen_real.add(real)
                try:
                    mtime = os.path.getmtime(fpath)
                    with open(fpath, "r", encoding="utf-8", errors="replace") as rf:
                        body = rf.read(4096)
                    if _ingest_heartbeat_entry(wd_state, fpath, mtime, body, now, hb_timeout, verbose_ping):
                        matched_any = True
                except Exception:
                    continue
        except Exception:
            continue

    if matched_any:
        return

    # 2) Targeted root fallback only if direct Python scan found nothing (e.g. app-scoped Delta or restricted /sdcard)
    has_root, _ = detect_root_mode()
    if not has_root:
        return

    root_patterns = [
        "/sdcard/Delta/Workspace/rj_hb_*.json",
        "/sdcard/Delta*/Workspace/rj_hb_*.json",
    ]
    for acc in accounts:
        p = acc["package"]
        root_patterns.append(f"/sdcard/Android/data/{p}/files/gloop/external/Workspace/rj_hb_*.json")
        root_patterns.append(f"/data/data/{p}/files/gloop/external/Workspace/rj_hb_*.json")
        root_patterns.append(f"/data/data/{p}/files/Delta/Workspace/rj_hb_*.json")

    glob_list = " ".join(root_patterns)
    cmd = (
        f'for f in {glob_list}; do '
        'if [ -f "$f" ]; then '
        'mt=$(stat -c "%Y" "$f" 2>/dev/null || echo 0); '
        'printf "===HB:%s|%s===\\n" "$mt" "$f"; '
        'cat "$f" 2>/dev/null; echo ""; '
        'fi; done'
    )
    res = run_root(cmd, timeout=8)
    if res.returncode != 0 or not res.stdout.strip():
        return

    for chunk in res.stdout.split("===HB:"):
        if "===" not in chunk:
            continue
        header, body = chunk.split("===\n", 1) if "===\n" in chunk else chunk.split("===", 1)
        if "|" not in header:
            continue
        mt_str, fpath = header.split("|", 1)
        try:
            mtime = float(mt_str.strip())
        except ValueError:
            continue
        _ingest_heartbeat_entry(wd_state, fpath.strip(), mtime, body, now, hb_timeout, verbose_ping)


def poll_presence_api(wd_state: WatchdogState, accounts: list[dict]) -> None:
    """Poll Roblox Presence API for accounts that have a numeric UserId."""
    public_batch: list[tuple[str, str]] = []
    auth_queries: list[tuple[str, str, str]] = []

    with wd_state.lock:
        for acc in accounts:
            pkg = acc["package"]
            uid = str(acc.get("user_id") or "").strip()
            if not uid.isdigit():
                continue
            ck = wd_state.runtime_cookies.get(pkg, "")
            if ck:
                auth_queries.append((pkg, uid, ck))
            else:
                public_batch.append((pkg, uid))

    # 1) Query authenticated accounts individually so Roblox returns rootPlaceId & universeId
    for pkg, uid, ck in auth_queries:
        res = fetch_user_presences([uid], cookie=ck)
        if res is None:
            # Cookie may have expired; fall back to unauthenticated presence
            public_batch.append((pkg, uid))
            continue
        item = res.get(uid)
        if item:
            wd_state.update_presence(pkg, item)

    # 2) Batch all remaining accounts into 1 public request
    if public_batch:
        uids = list({uid for _, uid in public_batch})
        res = fetch_user_presences(uids, cookie="")
        if res is not None:
            for pkg, uid in public_batch:
                item = res.get(uid)
                if item:
                    wd_state.update_presence(pkg, item)


def perform_rejoin(
    acc: dict,
    defaults: dict,
    wd_state: WatchdogState,
    reason: str,
    stop_wait_sec: float,
    open_app_wait_sec: float = 10.0,
    clear_cache: bool = True,
    discord_webhook: str = "",
) -> bool:
    pkg = acc["package"]
    name = acc.get("name", pkg)
    join_url, fallback_url = build_join_url(acc, defaults)
    activity = acc.get("activity", "")

    if not is_internet_online(timeout=4.0):
        log(f"[NET-WAIT] Mat mang tam thoi, tam hoan rejoin {name} ({pkg}) cho den khi co mang lai...")
        return False

    # Ghi kem snapshot chan doan tai thoi diem rejoin de de dang kiem tra nguyen nhan trong rejoin.log
    snap_txt = ""
    with wd_state.lock:
        st = wd_state.status.get(pkg)
        if st:
            now = time.time()
            hb_age = f"{now - st['last_heartbeat']:.0f}s" if st["last_heartbeat"] is not None else "none"
            p_lbl = PRESENCE_LABELS.get(st["presence_type"], "-") if st["presence_type"] is not None else "-"
            cur_pl = st["hb_place_id"] or st["presence_place_id"] or "?"
            up_min = f"{(now - st['last_launch']) / 60:.1f}p" if st["last_launch"] > 0 else "0p"
            snap_txt = f" | uptime={up_min}, hb_age={hb_age}, place={cur_pl}, P={p_lbl}(strike={st['offline_strikes']})"

    ram_mb = get_package_rss_mb(pkg)
    if ram_mb >= 0:
        snap_txt += f", ram={ram_mb}MB"

    log(f"[REJOIN] {name} ({pkg}) | Ly do: {reason}{snap_txt}")
    force_stop_package(pkg)
    if clear_cache:
        clear_package_cache(pkg)
    time.sleep(stop_wait_sec)

    if open_app_wait_sec > 0:
        ok_open, out_open = open_app_only(pkg)
        if ok_open:
            log(f"[OPEN-APP] {name} ({pkg}) | Cho {open_app_wait_sec:.0f}s de app khoi dong...")
        else:
            log(f"[OPEN-APP-WARN] {name} ({pkg}): {out_open}")
        time.sleep(open_app_wait_sec)

    ok, out = launch_package(pkg, join_url, activity=activity, fallback_url=fallback_url)
    wd_state.mark_launched(pkg, reason)

    if ok:
        log(f"[LAUNCHED] {name} -> {join_url}")
        if discord_webhook:
            send_discord_webhook(
                discord_webhook,
                f"Rejoin: {name}",
                f"**Package:** `{pkg}`\n**Ly do:** {reason}\n**Target:** `{join_url}`",
                color=0x2ECC71,
            )
    else:
        log(f"[LAUNCH-ERR] {name} ({pkg}): {out}")
        if discord_webhook:
            send_discord_webhook(
                discord_webhook,
                f"Loi Launch: {name}",
                f"**Package:** `{pkg}`\n**Ly do:** {reason}\n**Loi:** `{out[:300]}`",
                color=0xE74C3C,
            )
    return ok


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    base = default_config_dict()
    for k, v in base.items():
        if k not in cfg:
            cfg[k] = v
    if "defaults" not in cfg or not isinstance(cfg["defaults"], dict):
        cfg["defaults"] = base["defaults"]
    else:
        for dk, dv in base["defaults"].items():
            cfg["defaults"].setdefault(dk, dv)
        if cfg["defaults"].get("place_id") in ("", "1234567890"):
            cfg["defaults"]["place_id"] = DEFAULT_PLACE_ID
    return cfg


def save_config(path: str, cfg: dict) -> None:
    clean_cfg = json.loads(json.dumps(cfg))
    for acc in clean_cfg.get("accounts", []):
        acc.pop("_runtime_cookie", None)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(clean_cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")


def ensure_default_config(config_path: str) -> dict:
    if os.path.exists(config_path):
        return load_config(config_path)
    cfg = default_config_dict(DEFAULT_PLACE_ID)
    save_config(config_path, cfg)
    return cfg


def init_config_from_device(config_path: str) -> int:
    """Auto-detect Roblox & clones on UGPhone and populate config.json."""
    cfg = ensure_default_config(config_path)
    existing_by_pkg = {a["package"]: a for a in cfg.get("accounts", []) if a.get("package")}
    pkgs = detect_roblox_packages()
    if not pkgs:
        print("Khong tim thay ban Roblox/clone nao. Thu lenh: rj --scan")
        return 1

    new_accounts = []
    for idx, pkg in enumerate(pkgs, start=1):
        ident = extract_account_identity(pkg, resolve_api=True)
        prev = existing_by_pkg.get(pkg, {})
        username = ident["username"] or prev.get("heartbeat_id", "")
        user_id = ident["user_id"] or prev.get("user_id", "")
        label = username or prev.get("name") or (pkg if len(pkgs) == 1 else f"Clone {idx}")

        entry = {
            "name": label,
            "package": pkg,
            "heartbeat_id": username,
            "user_id": user_id,
            "cookie": prev.get("cookie", ""),
            "place_id": prev.get("place_id", ""),
            "private_server_code": prev.get("private_server_code", ""),
            "join_url": prev.get("join_url", ""),
            "enabled": prev.get("enabled", True),
        }
        new_accounts.append(entry)
        ck_flag = "co cookie" if (ident.get("cookie") or entry.get("cookie")) else "khong cookie"
        print(f"  + {pkg} => Name: '{username or '?'}' | UserId: '{user_id or '?'}' ({ck_flag})")

    cfg["accounts"] = new_accounts
    save_config(config_path, cfg)
    print(f"[OK] Da luu {len(new_accounts)} ban Roblox/clone vao {config_path} (Game ID: {cfg['defaults']['place_id']}).")
    if bool(cfg.get("auto_sync_delta_heartbeat", True)):
        synced = sync_heartbeat_to_delta(
            port=int(cfg.get("port", 8765)),
            accounts=new_accounts,
            base_dir=os.path.dirname(os.path.abspath(config_path)),
        )
        if synced:
            print(f"[DELTA-HB] Da tu dong gan rj_heartbeat.lua vao: {', '.join(synced)}")
    return 0


def resolve_accounts_runtime(cfg: dict) -> list[dict]:
    """Build active account list, auto-discovering clones & logged-in identities."""
    auto_discover = bool(cfg.get("auto_discover_clones", True))
    auto_identity = bool(cfg.get("auto_detect_identity", True))

    accounts = [dict(a) for a in cfg.get("accounts", [])]
    if auto_discover:
        existing_pkgs = {a["package"] for a in accounts if a.get("package")}
        try:
            detected = detect_roblox_packages()
            for pkg in detected:
                if pkg not in existing_pkgs:
                    accounts.append({
                        "name": pkg if not accounts and len(detected) == 1 else f"Clone {len(accounts) + 1}",
                        "package": pkg,
                        "heartbeat_id": "",
                        "user_id": "",
                        "cookie": "",
                        "place_id": "",
                        "private_server_code": "",
                        "join_url": "",
                        "enabled": True,
                    })
        except Exception as exc:
            log(f"[WARN] Khong the tu quet clone: {exc}")

    active = [a for a in accounts if a.get("enabled", True) and a.get("package")]
    if auto_identity:
        for acc in active:
            try:
                need_id = not acc.get("heartbeat_id") or not acc.get("user_id")
                need_ck = not acc.get("cookie")
                if need_id or need_ck:
                    ident = extract_account_identity(acc["package"], resolve_api=need_id)
                    if ident["username"] and not acc.get("heartbeat_id"):
                        acc["heartbeat_id"] = ident["username"]
                    if ident["user_id"] and not acc.get("user_id"):
                        acc["user_id"] = ident["user_id"]
                    if ident["username"] and (not acc.get("name") or acc["name"].startswith("Clone ") or acc["name"] == acc["package"]):
                        acc["name"] = ident["username"]
                    if ident["cookie"] and not acc.get("cookie"):
                        acc["_runtime_cookie"] = ident["cookie"]
                if not str(acc.get("user_id") or "").strip().isdigit():
                    cand_name = str(acc.get("heartbeat_id") or acc.get("name") or "").strip()
                    resolved_uid = fetch_roblox_id_by_username(cand_name)
                    if resolved_uid:
                        acc["user_id"] = resolved_uid
                log(
                    f"[ACCOUNT] {acc['package']} -> "
                    f"Name: {acc.get('heartbeat_id') or '?'} | UserId: {acc.get('user_id') or '?'}"
                )
            except Exception as exc:
                log(f"[WARN] Khong doc duoc info tu {acc['package']}: {exc}")

    return active


def load_cookies_file(path: str) -> list[tuple[str, str]]:
    """Load cookies from text file: '<cookie>' or '<package>|<cookie>' per line."""
    entries: list[tuple[str, str]] = []
    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "|" in line:
                target, ck = line.split("|", 1)
                entries.append((target.strip(), ck.strip()))
            else:
                entries.append(("", line))
    return entries


def _apply_cookie_to_account(acc: dict, ck: str) -> tuple[bool, str]:
    pkg = acc["package"]
    info = fetch_authenticated_user_by_cookie(ck)
    if info.get("error"):
        return False, info["error"]
    if not info.get("user_id"):
        return False, "khong xac thuc duoc cookie"

    ok, msg = inject_roblox_cookie(pkg, ck)
    if not ok:
        return False, f"loi ghi cookie ({msg})"

    if info.get("username"):
        acc["heartbeat_id"] = info["username"]
        acc["name"] = info["username"]
    if info.get("user_id"):
        acc["user_id"] = info["user_id"]
    return True, f"{acc.get('name', '?')} (UserId: {acc.get('user_id', '?')})"


def login_with_cookies(config_path: str, cookies_file: str = "") -> int:
    cfg = ensure_default_config(config_path)
    accounts = cfg.get("accounts", [])
    if not accounts and cfg.get("auto_discover_clones", True):
        init_config_from_device(config_path)
        cfg = load_config(config_path)
        accounts = cfg.get("accounts", [])

    if not accounts:
        print("Chua co clone nao trong config.json. Hay chay: rj --init")
        return 1

    assignments: list[tuple[dict, str]] = []
    if cookies_file:
        if not os.path.exists(cookies_file):
            print(f"Khong tim thay file cookie: {cookies_file}")
            return 1
        entries = load_cookies_file(cookies_file)
        if not entries:
            print("File cookie trong.")
            return 1

        by_pkg = {a["package"].lower(): a for a in accounts if a.get("package")}
        unassigned_accs = [a for a in accounts if a.get("enabled", True)]
        unassigned_idx = 0

        for target, ck in entries:
            if target:
                acc = by_pkg.get(target.lower())
                if not acc:
                    print(f"[SKIP] Khong tim thay package '{target}' trong config.json")
                    continue
            else:
                if unassigned_idx >= len(unassigned_accs):
                    print("[WARN] So cookie nhieu hon so clone dang bat; bo qua cookie du.")
                    break
                acc = unassigned_accs[unassigned_idx]
                unassigned_idx += 1
            assignments.append((acc, ck))
    else:
        for acc in accounts:
            if acc.get("enabled", True) and str(acc.get("cookie") or "").strip():
                assignments.append((acc, str(acc["cookie"]).strip()))

    if not assignments:
        print("Khong co cookie nao de dang nhap. Dien 'cookie' vao config.json hoac chay --login cookies.txt")
        return 1

    success_count = 0
    for acc, ck in assignments:
        pkg = acc["package"]
        ok, detail = _apply_cookie_to_account(acc, ck)
        if not ok:
            print(f"[FAIL] {pkg}: {detail}")
            continue
        success_count += 1
        print(f"[OK] {pkg} -> Dang nhap thanh cong: {detail}")

    save_config(config_path, cfg)
    print(f"Hoan tat dang nhap cookie: {success_count}/{len(assignments)} clone thanh cong.")
    return 0 if success_count > 0 else 1


def acquire_wake_lock() -> None:
    try:
        subprocess.run(["termux-wake-lock"], capture_output=True, timeout=5)
    except Exception:
        pass


def is_bg_running() -> bool:
    try:
        res = subprocess.run(["tmux", "has-session", "-t", TMUX_SESSION], capture_output=True, timeout=5)
        return res.returncode == 0
    except Exception:
        return False


def start_bg(config_path: str) -> None:
    if shutil.which("tmux") is None:
        print("Chua cai tmux. Chay: pkg install -y tmux")
        return
    if is_bg_running():
        print(f"Tool dang chay ngam san trong tmux ({TMUX_SESSION}). Dung 'rj --attach' de xem hoac 'rj --stop' de dung.")
        return
    acquire_wake_lock()
    script_path = os.path.abspath(__file__)
    cfg_abs = os.path.abspath(config_path)
    py_bin = sys.executable or "python"
    cmd = f"{shlex.quote(py_bin)} {shlex.quote(script_path)} --run -c {shlex.quote(cfg_abs)}"
    res = subprocess.run(["tmux", "new-session", "-d", "-s", TMUX_SESSION, cmd], capture_output=True, text=True)
    if res.returncode == 0:
        print(f"[OK] Da bat tool chay ngam 24/7 trong tmux ({TMUX_SESSION}).")
        print("Ban co the thoat app UGPhone; tool se tu dong canh & rejoin game 8304191830.")
    else:
        print(f"[ERR] Khong bat duoc tmux: {res.stderr.strip()}")


def attach_bg() -> None:
    if not is_bg_running():
        print("Tool hien KHONG chay ngam.")
        return
    print("Dang mo man hinh tool... (De thoat ra ma van giu tool chay: bam Ctrl+B roi bam D)")
    time.sleep(1)
    subprocess.run(["tmux", "attach-session", "-t", TMUX_SESSION])


def stop_bg() -> None:
    if not is_bg_running():
        print("Tool hien KHONG chay ngam.")
        return
    res = subprocess.run(["tmux", "kill-session", "-t", TMUX_SESSION], capture_output=True, text=True)
    if res.returncode == 0:
        print(f"[OK] Da dung phien chay ngam ({TMUX_SESSION}).")
    else:
        print(f"[ERR] Khong dung duoc tmux: {res.stderr.strip()}")


def evaluate_rejoin_decision(
    *,
    now: float,
    detection_mode: str,
    has_root: bool,
    is_running: bool,
    has_user_id: bool,
    last_launch: float,
    effective_grace: float,
    tele_until: float,
    last_hb: float | None,
    ever_hb: bool,
    hb_timeout: float,
    disc_sig: str,
    disc_at: float,
    p_type: int | None,
    p_place: str,
    off_strikes: int,
    presence_strikes_limit: int,
    log_disc_since: float,
    log_disc_label: str,
    auto_restart_sec: float,
    hb_wave: int = 0,
    hb_wave_changed_at: float = 0.0,
    stuck_wave_timeout_sec: float = 240.0,
) -> str | None:
    """Pure decision engine: prevents 20-min match false rejoins while catching stuck waves & real crashes/kicks."""
    # 1) App process crashed / killed by Android LMKD (OOM)
    if has_root and (now - last_launch) >= 20.0 and not is_running:
        return "app da tat / crash / OOM"

    # 2) Active server transfer / teleport protection
    if now < tele_until:
        return None

    # 3) Explicit in-game disconnect signal from heartbeat.lua (ErrorPrompt / GuiService:GetErrorCode)
    if disc_sig and disc_at > (last_launch + 10.0):
        return f"phat hien loi trong game ({disc_sig})"

    # 4) Initial startup grace period
    if (now - last_launch) < effective_grace:
        return None

    # 5) Optional user-configured periodic restart
    if auto_restart_sec > 0 and (now - last_launch) >= auto_restart_sec:
        return f"reset dinh ky moi {auto_restart_sec / 60:.0f} phut"

    # 5b) Stuck Wave auto-rejoin (e.g., Wave 37 stuck with 1 unkillable regen enemy in Summer Hunt)
    hb_is_fresh = last_hb is not None and (now - last_hb) <= hb_timeout
    if (
        stuck_wave_timeout_sec > 0
        and hb_is_fresh
        and hb_wave > 0
        and hb_wave_changed_at > 0.0
        and (now - hb_wave_changed_at) >= stuck_wave_timeout_sec
    ):
        stuck_sec = now - hb_wave_changed_at
        return f"ket Wave {hb_wave} qua lau ({stuck_sec:.0f}s >= {stuck_wave_timeout_sec:.0f}s)"

    # 6) GOLDEN RULE #1: Fresh heartbeat from inside the match overrides Presence 20m glitch & stale logs!
    if hb_is_fresh:
        return None

    # 7) Local Roblox log fatal error (only when Lua heartbeat is NOT actively beating)
    if log_disc_since > 0.0 and (now - log_disc_since) >= 30.0:
        return f"log Roblox bao ngat ket noi ({log_disc_label})"

    # 8) Strict heartbeat-only mode
    if detection_mode == "heartbeat":
        if last_hb is None:
            return f"khong nhan duoc heartbeat.lua sau {effective_grace:.0f}s"
        if (now - last_hb) > hb_timeout:
            return f"mat tin hieu script ({now - last_hb:.0f}s > {hb_timeout:.0f}s)"
        return None

    # 9) Auto mode (when hb is NOT fresh):
    # GOLDEN RULE #2: If we have a UserId, require Presence offline strikes confirmation instead of 1 transient blip!
    if detection_mode == "auto":
        if has_user_id:
            if off_strikes >= presence_strikes_limit:
                plabel = PRESENCE_LABELS.get(p_type, "?")
                extra_p = f" Place={p_place}" if p_type == 2 and p_place else ""
                hb_note = f", hb_age={now - last_hb:.0f}s" if last_hb is not None else ""
                return f"Presence bao {plabel}{extra_p} ({off_strikes} lan lien tiep{hb_note})"
            return None
        if ever_hb:
            if last_hb is None:
                return f"script chua bao lai sau {effective_grace:.0f}s"
            if (now - last_hb) > hb_timeout:
                return f"mat tin hieu script ({now - last_hb:.0f}s > {hb_timeout:.0f}s)"
        return None

    # 10) Presence-only mode
    if detection_mode == "presence":
        if off_strikes >= presence_strikes_limit:
            plabel = PRESENCE_LABELS.get(p_type, "?")
            extra_p = f" Place={p_place}" if p_type == 2 and p_place else ""
            return f"Presence bao {plabel}{extra_p} ({off_strikes} lan lien tiep)"

    return None


def run_diagnostics(config_path: str) -> int:
    """Inspect rejoin.log, Delta Autoexecute/Workspace heartbeat files, process RAM & Presence API."""
    cfg = ensure_default_config(config_path)
    base_dir = os.path.dirname(os.path.abspath(config_path))
    has_root, su_bin = detect_root_mode()

    print("\n============================================")
    print("  CHAN DOAN LOI REJOIN (rj diag)")
    print("============================================")
    print(f"  Root           : {'OK (' + su_bin + ')' if has_root else 'KHONG CO'}")
    print(f"  Mode           : {cfg.get('detection_mode', 'auto')} | strict_place={cfg.get('strict_place_check', False)}")
    print(
        f"  Timeout/Grace  : hb={cfg.get('heartbeat_timeout_sec')}s | grace={cfg.get('grace_period_sec')}s | "
        f"tele={cfg.get('teleport_grace_sec')}s | stuck_wave={cfg.get('stuck_wave_timeout_sec', 240)}s | "
        f"strikes={cfg.get('presence_offline_strikes')}x{cfg.get('presence_check_sec')}s"
    )
    print(f"  Auto-restart   : {cfg.get('auto_restart_min', 0)} phut")

    # 1) Check Delta Autoexecute script
    print("\n[1] Delta Autoexecute:")
    delta_dirs = _find_delta_autoexecute_dirs(accounts=cfg.get("accounts", []))
    if not delta_dirs:
        print("  - Khong thay thu muc /sdcard/Delta/Autoexecute")
    else:
        for d, _ in delta_dirs:
            hb_path = os.path.join(d, "rj_heartbeat.lua")
            if os.path.isfile(hb_path):
                try:
                    txt = open(hb_path, "r", encoding="utf-8", errors="replace").read()
                    has_afk = "ANTI_AFK = true" in txt
                    has_qot = "queueHeartbeatOnTeleport" in txt
                    no_http = "USE_HTTP = false" in txt
                    print(f"  - OK: {hb_path} (AntiAFK={has_afk}, QOT={has_qot}, FileOnly={no_http})")
                except Exception as exc:
                    print(f"  - Co file nhung loi doc {hb_path}: {exc}")
            else:
                print(f"  - THIEU rj_heartbeat.lua trong {d} (chay 'rj sync-hb')")

    # 2) Check live Workspace heartbeat files
    print("\n[2] Tin hieu Heartbeat file (Delta/Workspace):")
    hb_files = sorted(set(
        glob.glob("/sdcard/Delta/Workspace/rj_hb_*.json")
        + glob.glob("/sdcard/Delta*/Workspace/rj_hb_*.json")
        + glob.glob("/sdcard/Download/roblox-rejoin/rj_hb_*.json")
    ))
    if not hb_files:
        print("  - Chua thay file rj_hb_*.json (acc chua vao game hoac Delta chua chay rj_heartbeat.lua)")
    else:
        now = time.time()
        for f in hb_files:
            try:
                age = now - os.path.getmtime(f)
                data = json.loads(open(f, "r", encoding="utf-8", errors="replace").read())
                print(
                    f"  - {f}: age={age:.0f}s | status={data.get('status')} | wave={data.get('wave', 0)} | "
                    f"id={data.get('id')} | place={data.get('pid')} | info={data.get('info') or '-'}"
                )
            except Exception as exc:
                print(f"  - {f}: loi doc ({exc})")

    # 3) Check Roblox process, RAM & Presence API
    print("\n[3] Process, RAM & Roblox Presence:")
    accounts = cfg.get("accounts", [])
    uids = [str(a.get("user_id") or "").strip() for a in accounts if str(a.get("user_id") or "").strip().isdigit()]
    pres_map = fetch_user_presences(uids) if uids else {}
    for acc in accounts:
        pkg = acc.get("package", "")
        uid = str(acc.get("user_id") or "").strip()
        running = is_package_running(pkg) if pkg else False
        ram = get_package_rss_mb(pkg) if running else -1
        p_info = (pres_map or {}).get(uid, {})
        p_lbl = PRESENCE_LABELS.get(p_info.get("userPresenceType"), "?") if p_info else "-"
        print(
            f"  - {acc.get('name', pkg)} ({pkg}): running={running}, ram={ram}MB, "
            f"uid={uid or '?'}, Presence={p_lbl}"
        )

    # 4) Show last 12 [REJOIN] / [DISCONNECT] events from rejoin.log
    raw_log = str(cfg.get("log_file") or "rejoin.log").strip()
    log_path = resolve_tool_path(raw_log, base_dir)
    print(f"\n[4] Lich su ly do REJOIN gan nhat ({log_path}):")
    if not os.path.exists(log_path):
        print("  - Chua co file rejoin.log")
    else:
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            hits = [
                ln.rstrip()
                for ln in f
                if any(tag in ln for tag in ("[REJOIN]", "[DISCONNECT", "[TELEPORT", "[LAUNCH-ERR]"))
            ]
        if not hits:
            print("  - Chua ghi nhan lan rejoin nao trong log.")
        else:
            for ln in hits[-12:]:
                print("  " + ln)

    print("============================================")
    return 0


def print_live_status(config_path: str) -> int:
    cfg = ensure_default_config(config_path)
    port = int(cfg.get("port", 8765))
    url = f"http://127.0.0.1:{port}/status"
    try:
        local_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with local_opener.open(url, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"Tool chua chay hoac khong ket noi duoc {url} ({exc}).")
        return 1

    rows = data.get("accounts", [])
    print(f"\n=== TRANG THAI REJOIN (Port {port} | {len(rows)} clone) ===")
    for r in rows:
        hb = f"{r['hb_age_sec']}s" if r.get("hb_age_sec") is not None else ("cho" if r.get("hb_active") else "off")
        w_txt = f" | Wave: {r['wave']} ({r['wave_age_sec']:.0f}s)" if r.get("wave", 0) > 0 else ""
        print(
            f"- {r['name']} ({r['package']})\n"
            f"  Game: {r['target_place_id']} | Presence: {r['presence']} (strike:{r['offline_strikes']}) | "
            f"HB: {hb}{w_txt} | RJ: {r['rejoin_count']} | Last: {r['last_reason']}"
        )
    return 0


def run_watchdog(config_path: str, force_rejoin_once: bool = False) -> int:
    cfg = ensure_default_config(config_path)
    global _LOG_FILE_PATH
    raw_log = str(cfg.get("log_file") or "").strip()
    _LOG_FILE_PATH = resolve_tool_path(raw_log, os.path.dirname(os.path.abspath(config_path))) if raw_log else ""

    has_root, su_bin = detect_root_mode()
    defaults = cfg.get("defaults", {})

    if bool(cfg.get("login_with_cookie_on_start", False)):
        for acc in cfg.get("accounts", []):
            if not acc.get("enabled", True) or not acc.get("package"):
                continue
            ck = str(acc.get("cookie") or "").strip()
            if not ck:
                continue
            ok_ck, detail_ck = _apply_cookie_to_account(acc, ck)
            if ok_ck:
                log(f"[COOKIE-LOGIN] {acc['package']} -> {detail_ck}")
            else:
                log(f"[COOKIE-ERR] {acc['package']}: {detail_ck}")

    accounts = resolve_accounts_runtime(cfg)
    if not accounts:
        log("[ERR] Chua tim thay ban Roblox/clone nao. Hay chay: rj --init")
        return 1

    if bool(cfg.get("optimize_ugphone", True)):
        apply_ugphone_optimizations(accounts, keep_screen_on=bool(cfg.get("keep_screen_on", False)))

    port = int(cfg.get("port", 8765))
    if bool(cfg.get("auto_sync_delta_heartbeat", True)):
        synced_hb = sync_heartbeat_to_delta(
            port=port,
            accounts=accounts,
            base_dir=os.path.dirname(os.path.abspath(config_path)),
        )
        if synced_hb:
            log(f"[DELTA-HB] Da dong bo Autoexecute -> {', '.join(synced_hb)}")
        else:
            log("[DELTA-HB] Khong thay thu muc /sdcard/Delta/Autoexecute (tool van chay bang Presence + Process).")
    detection_mode = str(cfg.get("detection_mode", "auto")).strip().lower()
    if detection_mode not in ("auto", "presence", "heartbeat", "process"):
        detection_mode = "auto"
    check_interval = max(3.0, float(cfg.get("check_interval_sec", 10)))
    presence_interval = max(10.0, float(cfg.get("presence_check_sec", 25)))
    presence_strikes_limit = max(1, int(cfg.get("presence_offline_strikes", 4)))
    hb_timeout = max(30.0, float(cfg.get("heartbeat_timeout_sec", 120)))
    grace_period = max(30.0, float(cfg.get("grace_period_sec", 100)))
    teleport_grace = max(45.0, float(cfg.get("teleport_grace_sec", 150)))
    stuck_wave_timeout = max(0.0, float(cfg.get("stuck_wave_timeout_sec", 240)))
    strict_place_check = bool(cfg.get("strict_place_check", False))
    launch_stagger = max(2.0, float(cfg.get("launch_stagger_sec", 15)))
    open_app_wait = max(0.0, float(cfg.get("open_app_wait_sec", 10)))
    stop_wait = max(0.5, float(cfg.get("stop_wait_sec", 2.0)))
    status_interval = max(10.0, float(cfg.get("status_print_sec", 30)))
    auto_restart_sec = max(0.0, float(cfg.get("auto_restart_min", 0)) * 60.0)
    clear_cache = bool(cfg.get("clear_cache_on_rejoin", True))
    discord_webhook = str(cfg.get("discord_webhook") or "").strip()
    auto_join_on_start = bool(cfg.get("auto_join_on_start", True))
    force_rejoin_on_start = bool(cfg.get("force_rejoin_on_start", False)) or force_rejoin_once
    verbose_ping = bool(cfg.get("verbose_ping", False))

    wd_state = WatchdogState(
        accounts,
        defaults,
        config_path=config_path,
        teleport_grace_sec=teleport_grace,
        strict_place_check=strict_place_check,
    )

    # Resolve Universe ID for each target Place ID (crucial for lobby -> match teleports like 8304191830)
    resolved_places: dict[str, str] = {}
    for acc in accounts:
        pkg = acc["package"]
        tpid = wd_state.status[pkg]["target_place_id"]
        if tpid not in resolved_places:
            resolved_places[tpid] = fetch_universe_id(tpid)
        wd_state.status[pkg]["target_universe_id"] = resolved_places[tpid]

    if force_rejoin_once:
        for idx, acc in enumerate(accounts):
            perform_rejoin(
                acc, defaults, wd_state, "lenh rejoin thu cong",
                stop_wait, open_app_wait, clear_cache, discord_webhook,
            )
            if idx < len(accounts) - 1:
                time.sleep(launch_stagger)
        return 0

    try:
        server = ReusableHTTPServer(("127.0.0.1", port), make_handler(wd_state, verbose_ping))
    except OSError as exc:
        log(f"[ERR] Khong mo duoc port 127.0.0.1:{port} ({exc}). Co the mot ban tool khac dang chay.")
        return 1

    threading.Thread(target=server.serve_forever, daemon=True).start()

    root_txt = f"ROOT ({su_bin})" if has_root else "NO-ROOT (han che)"
    place_summary = ", ".join(
        f"{pid}(univ:{uid or '?'})" for pid, uid in resolved_places.items()
    )
    log(f"=== KHOI DONG UGPHONE ROBLOX REJOIN ===")
    log(f"Quyen: {root_txt} | Mode: {detection_mode.upper()} | Port: 127.0.0.1:{port}")
    log(f"Game: {place_summary} | So clone: {len(accounts)} | Grace: {grace_period:.0f}s")
    if not has_root:
        log("[WARN] Khong co Root: khong the force-stop/doc appStorage. Hay bat Root trong UGPhone de hoat dong tot nhat.")

    if auto_join_on_start:
        for idx, acc in enumerate(accounts):
            pkg = acc["package"]
            name = acc.get("name", pkg)
            try:
                running = is_package_running(pkg)
                if force_rejoin_on_start or not running:
                    perform_rejoin(
                        acc, defaults, wd_state, "khoi dong ban dau",
                        stop_wait, open_app_wait, clear_cache, discord_webhook,
                    )
                    if idx < len(accounts) - 1:
                        time.sleep(launch_stagger)
                else:
                    with wd_state.lock:
                        wd_state.status[pkg]["last_launch"] = time.time()
                        wd_state.status[pkg]["last_reason"] = "da chay san"
                    log(f"[SKIP-START] {name} ({pkg}) dang chay san, theo doi sau {grace_period:.0f}s.")
            except Exception as exc:
                log(f"[START-ERR] {name} ({pkg}): {exc}")
    else:
        now = time.time()
        with wd_state.lock:
            for acc in accounts:
                wd_state.status[acc["package"]]["last_launch"] = now

    last_status_print = 0.0
    last_presence_poll = 0.0
    last_log_scan: dict[str, float] = {}
    last_any_launch = time.time()

    try:
        while True:
            time.sleep(check_interval)
            now = time.time()

            # 1) Optional file heartbeat scan
            if detection_mode in ("auto", "heartbeat"):
                try:
                    poll_file_heartbeats(wd_state, accounts, hb_timeout, verbose_ping)
                except Exception as exc:
                    log(f"[FILE-HB-ERR] {exc}")

            # 2) Roblox Presence API scan
            if detection_mode in ("auto", "presence") and (now - last_presence_poll) >= presence_interval:
                last_presence_poll = now
                try:
                    poll_presence_api(wd_state, accounts)
                except Exception as exc:
                    log(f"[PRESENCE-ERR] {exc}")

            # 3) Evaluate each clone
            for acc in accounts:
                pkg = acc["package"]
                try:
                    with wd_state.lock:
                        st = wd_state.status[pkg]
                        last_launch = st["last_launch"]
                        last_hb = st["last_heartbeat"]
                        ever_hb = st["ever_received_hb"]
                        hb_wave = st["hb_wave"]
                        hb_wave_changed_at = st["hb_wave_changed_at"]
                        tele_until = st["teleporting_until"]
                        disc_sig = st["disconnect_signal"]
                        disc_at = st["disconnect_at"]
                        off_strikes = st["offline_strikes"]
                        p_type = st["presence_type"]
                        p_place = st["presence_place_id"]
                        p_updated = st["presence_updated_at"]
                        recent_cnt = len([t for t in st["recent_rejoins"] if now - t < 600])
                        log_disc_since = st["log_disconnect_since"]
                        log_disc_label = st["log_disconnect_label"]

                    # Gentle backoff if same clone failed repeatedly in 10 minutes
                    extra_backoff = 30.0 if recent_cnt >= 5 else 0.0
                    effective_grace = grace_period + extra_backoff
                    is_teleporting = now < tele_until
                    hb_is_fresh = last_hb is not None and (now - last_hb) <= hb_timeout
                    has_user_id = str(acc.get("user_id") or "").strip().isdigit()
                    running = is_package_running(pkg) if (has_root and (now - last_launch) >= 20.0) else True

                    # Local Roblox log inspection (skip when heartbeat is fresh; throttled every 25s)
                    if (
                        has_root
                        and running
                        and not is_teleporting
                        and not hb_is_fresh
                        and (now - last_launch) >= effective_grace
                        and (now - last_log_scan.get(pkg, 0.0)) >= 25.0
                    ):
                        last_log_scan[pkg] = now
                        log_state, log_detail, log_mtime = check_roblox_log_state(pkg, last_launch)
                        if log_state == "teleporting":
                            if wd_state.mark_teleporting(pkg, event_ts=log_mtime, reason="log_teleport"):
                                log(f"[TELEPORT-LOG] {acc.get('name', pkg)} dang chuyen server/vao tran, tam dung canh {teleport_grace:.0f}s.")
                            continue
                        elif log_state == "error":
                            with wd_state.lock:
                                if wd_state.status[pkg]["log_disconnect_since"] == 0.0:
                                    wd_state.status[pkg]["log_disconnect_since"] = now
                                    wd_state.status[pkg]["log_disconnect_label"] = log_detail
                                    log_disc_since = now
                                    log_disc_label = log_detail
                        elif log_disc_since > 0.0:
                            with wd_state.lock:
                                wd_state.status[pkg]["log_disconnect_since"] = 0.0
                                wd_state.status[pkg]["log_disconnect_label"] = ""
                            log_disc_since = 0.0
                            log_disc_label = ""

                    reason = evaluate_rejoin_decision(
                        now=now,
                        detection_mode=detection_mode,
                        has_root=has_root,
                        is_running=running,
                        has_user_id=has_user_id,
                        last_launch=last_launch,
                        effective_grace=effective_grace,
                        tele_until=tele_until,
                        last_hb=last_hb,
                        ever_hb=ever_hb,
                        hb_timeout=hb_timeout,
                        disc_sig=disc_sig,
                        disc_at=disc_at,
                        p_type=p_type,
                        p_place=p_place,
                        off_strikes=off_strikes,
                        presence_strikes_limit=presence_strikes_limit,
                        log_disc_since=log_disc_since,
                        log_disc_label=log_disc_label,
                        auto_restart_sec=auto_restart_sec,
                        hb_wave=hb_wave,
                        hb_wave_changed_at=hb_wave_changed_at,
                        stuck_wave_timeout_sec=stuck_wave_timeout,
                    )

                    if reason:
                        since_any = time.time() - last_any_launch
                        if since_any < launch_stagger:
                            time.sleep(launch_stagger - since_any)
                        rejoined = perform_rejoin(
                            acc, defaults, wd_state, reason,
                            stop_wait, open_app_wait, clear_cache, discord_webhook,
                        )
                        if rejoined:
                            last_any_launch = time.time()
                except Exception as exc:
                    log(f"[LOOP-ERR] {pkg}: {exc}")

            # 4) Compact mobile-friendly periodic status line
            if time.time() - last_status_print >= status_interval:
                last_status_print = time.time()
                rows = wd_state.snapshot()
                parts = []
                for r in rows:
                    tele_tag = f",TELE:{r['teleporting_sec']}s" if r.get("teleporting_sec", 0) > 0 else ""
                    wave_tag = f",W:{r['wave']}({r['wave_age_sec']:.0f}s)" if r.get("wave", 0) > 0 else ""
                    if r["hb_active"]:
                        hb_txt = f"{r['hb_age_sec']}s" if r["hb_age_sec"] is not None else "cho"
                        parts.append(f"{r['name']}[P:{r['presence']},HB:{hb_txt}{wave_tag}{tele_tag},RJ:{r['rejoin_count']}]")
                    else:
                        parts.append(f"{r['name']}[P:{r['presence']}{wave_tag}{tele_tag},RJ:{r['rejoin_count']}]")
                log("[STATUS] " + " | ".join(parts))

    except KeyboardInterrupt:
        log("Dang dung tool...")
        server.shutdown()
        return 0


def menu_edit_game_target(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    defaults = cfg.setdefault("defaults", {})
    print("\n--- CAI DAT GAME MAC DINH ---")
    print(f"Place ID hien tai   : {defaults.get('place_id') or DEFAULT_PLACE_ID}")
    print(f"Private Server Code : {defaults.get('private_server_code') or '(trong)'}")
    print(f"Link Join tuy chinh : {defaults.get('join_url') or '(trong)'}")
    print("\n  1. Dat lai Place ID mac dinh (8304191830)")
    print("  2. Nhap Place ID khac (+ linkCode VIP neu co)")
    print("  3. Dan truc tiep Link game / Share link VIP")
    print("  0. Quay lai")
    ch = input("Chon: ").strip()
    if ch == "1":
        defaults["place_id"] = DEFAULT_PLACE_ID
        defaults["private_server_code"] = ""
        defaults["join_url"] = ""
        save_config(config_path, cfg)
        print(f"[OK] Da dat Place ID = {DEFAULT_PLACE_ID}.")
    elif ch == "2":
        pid = input(f"Nhap Place ID (Enter giu {defaults.get('place_id') or DEFAULT_PLACE_ID}): ").strip()
        if pid:
            defaults["place_id"] = pid
        defaults["join_url"] = ""
        code = input("Nhap linkCode Private Server (bo trong neu vao server thuong): ").strip()
        defaults["private_server_code"] = code
        save_config(config_path, cfg)
        print(f"[OK] Da luu Place ID = {defaults['place_id']}.")
    elif ch == "3":
        url = input("Dan Link game / Private Server URL: ").strip()
        if url:
            defaults["join_url"] = url
            save_config(config_path, cfg)
            print("[OK] Da luu Link game.")


def menu_cookie_login(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    accounts = cfg.get("accounts", [])
    if not accounts:
        print("Chua co danh sach clone. Dang tu quet tren may...")
        if init_config_from_device(config_path) != 0:
            return
        cfg = load_config(config_path)
        accounts = cfg.get("accounts", [])

    print("\n--- DANG NHAP ROBLOX BANG COOKIE ---")
    print("  1. Dan Cookie cho 1 clone cu the")
    print("  2. Nap hang loat tu file (cookies.txt)")
    print("  3. Chay dang nhap tu cac 'cookie' da luu trong config.json")
    print("  0. Quay lai")
    ch = input("Chon: ").strip()

    if ch == "1":
        for i, acc in enumerate(accounts, start=1):
            print(f"  {i}. {acc.get('name', '?')} ({acc['package']})")
        sel = input("Chon so thu tu clone: ").strip()
        if not sel.isdigit() or not (1 <= int(sel) <= len(accounts)):
            print("Lua chon khong hop le.")
            return
        acc = accounts[int(sel) - 1]
        ck = input("Dan cookie .ROBLOSECURITY roi bam Enter: ").strip()
        if not ck:
            print("Cookie trong.")
            return
        ok, detail = _apply_cookie_to_account(acc, ck)
        if ok:
            save_config(config_path, cfg)
            print(f"[OK] {acc['package']} -> Dang nhap thanh cong: {detail}")
        else:
            print(f"[FAIL] {acc['package']}: {detail}")
    elif ch == "2":
        fpath = input("Duong dan file cookie (mac dinh cookies.txt): ").strip() or "cookies.txt"
        if not os.path.exists(fpath):
            alt_path = resolve_tool_path(fpath, os.path.dirname(os.path.abspath(config_path)))
            if os.path.exists(alt_path):
                fpath = alt_path
        login_with_cookies(config_path, fpath)
    elif ch == "3":
        login_with_cookies(config_path, "")


def menu_advanced_settings(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    while True:
        accounts = cfg.get("accounts", [])
        print("\n--- CAI DAT NANG CAO & QUAN LY CLONE ---")
        if not accounts:
            print("  (Chua co clone - chon muc 5 o menu chinh de quet)")
        else:
            for i, acc in enumerate(accounts, start=1):
                st = "ON " if acc.get("enabled", True) else "OFF"
                print(f"  {i}. [{st}] {acc.get('name', '?')} | {acc['package']} | uid:{acc.get('user_id') or '?'}")

        print(
            f"\nMode: {cfg.get('detection_mode', 'auto')} | "
            f"Grace: {cfg.get('grace_period_sec')}s | Presence: {cfg.get('presence_check_sec')}s x{cfg.get('presence_offline_strikes')} | "
            f"HB: {cfg.get('heartbeat_timeout_sec')}s"
        )
        print(
            f"OpenWait: {cfg.get('open_app_wait_sec')}s | Stagger: {cfg.get('launch_stagger_sec')}s | "
            f"AutoRestart: {cfg.get('auto_restart_min', 0)}p | ClearCache: {'ON' if cfg.get('clear_cache_on_rejoin', True) else 'OFF'}"
        )
        print(f"Discord Webhook: {'DA CAI' if cfg.get('discord_webhook') else '(tat)'}")
        print("\n  - Nhap so (1..N) : BAT/TAT clone")
        print("  - 'm' : Doi che do phat hien (auto / presence / heartbeat / process)")
        print("  - 't' : Chinh thoi gian (grace, presence, heartbeat, open_wait, stagger, auto_restart)")
        print("  - 'c' : Bat/Tat xoa cache truoc khi rejoin")
        print("  - 'w' : Cai dat Discord Webhook bao rejoin")
        print("  - 'u' : Nhap thu cong UserId cho clone (neu khong co root)")
        print("  - '0' : Quay lai")

        cmd = input("Chon: ").strip().lower()
        if cmd in ("0", ""):
            return
        if cmd == "m":
            print("  auto     : Tu dong ket hop Process + Presence API + Log + Heartbeat (khuyen dung)")
            print("  presence : Chi dung Process + Roblox Presence API (khong can heartbeat.lua)")
            print("  heartbeat: Bat buoc phai co heartbeat.lua trong executor")
            print("  process  : Chi canh app crash / tat / reset dinh ky")
            val = input("Nhap che do (auto/presence/heartbeat/process): ").strip().lower()
            if val in ("auto", "presence", "heartbeat", "process"):
                cfg["detection_mode"] = val
                save_config(config_path, cfg)
                print(f"[OK] Da doi che do sang: {val}")
        elif cmd == "t":
            for key, prompt in (
                ("grace_period_sec", "Thoi gian cho load game sau khi mo (s, mac dinh 100): "),
                ("teleport_grace_sec", "Thoi gian bao ve khi dang tele vao tran (s, mac dinh 150): "),
                ("stuck_wave_timeout_sec", "Rejoin neu ket cung 1 Wave qua lau (s, mac dinh 240 = 4p, 0 = tat): "),
                ("presence_check_sec", "Chu ky kiem tra Presence API (s, mac dinh 25): "),
                ("presence_offline_strikes", "So lan offline lien tiep moi rejoin (mac dinh 4): "),
                ("heartbeat_timeout_sec", "Timeout heartbeat.lua (s, mac dinh 120): "),
                ("open_app_wait_sec", "Cho sau khi mo app truoc khi vao game (s, mac dinh 10): "),
                ("launch_stagger_sec", "Gian cach mo giua cac clone (s, mac dinh 15): "),
                ("auto_restart_min", "Tu dong reset dinh ky (phut, 0 = tat): "),
            ):
                val = input(f"{prompt}[hien tai {cfg.get(key)}] ").strip()
                if val:
                    try:
                        cfg[key] = int(val) if key in ("presence_offline_strikes",) else float(val)
                    except ValueError:
                        print("Gia tri khong hop le, bo qua.")
            save_config(config_path, cfg)
            print("[OK] Da luu thong so.")
        elif cmd == "c":
            cfg["clear_cache_on_rejoin"] = not bool(cfg.get("clear_cache_on_rejoin", True))
            save_config(config_path, cfg)
            print(f"[OK] Xoa cache khi rejoin: {'ON' if cfg['clear_cache_on_rejoin'] else 'OFF'}")
        elif cmd == "w":
            wh = input("Dan Discord Webhook URL (de trong de tat): ").strip()
            cfg["discord_webhook"] = wh
            save_config(config_path, cfg)
            print("[OK] Da cap nhat Discord Webhook.")
        elif cmd == "u" and accounts:
            sel = input("Chon so thu tu clone (1..N): ").strip()
            if sel.isdigit() and 1 <= int(sel) <= len(accounts):
                acc = accounts[int(sel) - 1]
                uid = input(f"Nhap Roblox UserId cho {acc['package']}: ").strip()
                if uid.isdigit():
                    acc["user_id"] = uid
                    uname = fetch_roblox_username_by_id(uid)
                    if uname:
                        acc["heartbeat_id"] = uname
                        acc["name"] = uname
                    save_config(config_path, cfg)
                    print(f"[OK] Da luu UserId={uid} ({uname or '?'})")
        elif cmd.isdigit() and 1 <= int(cmd) <= len(accounts):
            acc = accounts[int(cmd) - 1]
            acc["enabled"] = not acc.get("enabled", True)
            save_config(config_path, cfg)


def menu_test_rejoin(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    accounts = resolve_accounts_runtime(cfg)
    if not accounts:
        print("Chua tim thay Roblox/clone nao.")
        return
    defaults = cfg.get("defaults", {})
    wd_state = WatchdogState(accounts, defaults, config_path=config_path)
    print("\n--- TEST REJOIN NGAY ---")
    print("  0. Rejoin TAT CA clone dang bat")
    for i, acc in enumerate(accounts, start=1):
        print(f"  {i}. {acc.get('name', '?')} ({acc['package']})")
    sel = input("Chon (Enter de huy): ").strip()
    if not sel:
        return
    if sel == "0":
        for idx, acc in enumerate(accounts):
            perform_rejoin(
                acc, defaults, wd_state, "test thu cong",
                float(cfg.get("stop_wait_sec", 2.0)),
                float(cfg.get("open_app_wait_sec", 10)),
                bool(cfg.get("clear_cache_on_rejoin", True)),
            )
            if idx < len(accounts) - 1:
                time.sleep(float(cfg.get("launch_stagger_sec", 15)))
    elif sel.isdigit() and 1 <= int(sel) <= len(accounts):
        perform_rejoin(
            accounts[int(sel) - 1], defaults, wd_state, "test thu cong",
            float(cfg.get("stop_wait_sec", 2.0)),
            float(cfg.get("open_app_wait_sec", 10)),
            bool(cfg.get("clear_cache_on_rejoin", True)),
        )


def menu_view_log(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    raw_log = str(cfg.get("log_file") or "rejoin.log").strip()
    log_path = resolve_tool_path(raw_log, os.path.dirname(os.path.abspath(config_path)))
    if not os.path.exists(log_path):
        print(f"Chua co file log: {log_path}")
        return
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    print(f"\n--- 35 DONG LOG GAN NHAT ({log_path}) ---")
    for line in lines[-35:]:
        print(line, end="")


def interactive_menu(config_path: str) -> int:
    ensure_default_config(config_path)
    while True:
        cfg = load_config(config_path)
        accounts = cfg.get("accounts", [])
        enabled_cnt = sum(1 for a in accounts if a.get("enabled", True))
        defaults = cfg.get("defaults", {})
        target = defaults.get("join_url") or f"PlaceId={defaults.get('place_id') or DEFAULT_PLACE_ID}"
        if defaults.get("private_server_code") and not defaults.get("join_url"):
            target += " (VIP)"
        bg_status = "DANG CHAY" if is_bg_running() else "DA DUNG"
        has_root, _ = detect_root_mode()
        root_txt = "ROOT OK" if has_root else "NO-ROOT"

        print("\n============================================")
        print("  UGPHONE ROBLOX REJOIN TOOL (TERMUX)")
        print("============================================")
        print(f"  He thong   : {root_txt} | Mode: {cfg.get('detection_mode', 'auto').upper()}")
        print(f"  Chay ngam  : {bg_status} (tmux)")
        print(f"  Clone      : {enabled_cnt}/{len(accounts)} dang bat")
        print(f"  Game ID    : {target}")
        print("--------------------------------------------")
        print("  1. Chay truc tiep (xem log ngay)")
        print("  2. Chay ngam 24/7 trong tmux")
        print("  3. Mo man hinh chay ngam (tmux attach)")
        print("  4. Dung tool chay ngam")
        print("  5. Quet Roblox/Clone & tu lay Acc")
        print("  6. Doi ID Game / Link Private Server")
        print("  7. Dang nhap acc bang Cookie")
        print("  8. Cai dat nang cao & Bat/Tat clone")
        print("  9. Test rejoin ngay lap tuc")
        print(" 10. Xem trang thai & log gan nhat")
        print(" 11. Dong bo heartbeat.lua vao Delta Autoexecute")
        print(" 12. Cap nhat tool moi nhat tu GitHub")
        print(" 13. Chan doan ly do rejoin & kiem tra Delta/RAM (rj diag)")
        print("  0. Thoat")
        print("============================================")

        try:
            choice = input("Nhap so (0-13): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("")
            return 0

        if choice == "1":
            run_watchdog(config_path)
        elif choice == "2":
            start_bg(config_path)
        elif choice == "3":
            attach_bg()
        elif choice == "4":
            stop_bg()
        elif choice == "5":
            try:
                init_config_from_device(config_path)
            except Exception as exc:
                print(f"[ERR] Loi quet clone: {exc}")
        elif choice == "6":
            menu_edit_game_target(config_path)
        elif choice == "7":
            menu_cookie_login(config_path)
        elif choice == "8":
            menu_advanced_settings(config_path)
        elif choice == "9":
            menu_test_rejoin(config_path)
        elif choice == "10":
            if is_bg_running():
                print_live_status(config_path)
            menu_view_log(config_path)
        elif choice == "11":
            synced = sync_heartbeat_to_delta(
                port=int(cfg.get("port", 8765)),
                accounts=cfg.get("accounts", []),
                base_dir=os.path.dirname(os.path.abspath(config_path)),
            )
            if synced:
                print(f"[OK] Da chen rj_heartbeat.lua vao: {', '.join(synced)}")
            else:
                print("[WARN] Khong tim thay thu muc Delta/Autoexecute (hay mo Delta 1 lan hoac kiem tra quyen /sdcard).")
        elif choice == "12":
            self_update_from_github(config_path)
        elif choice == "13":
            run_diagnostics(config_path)
        elif choice == "0":
            return 0
        else:
            print("Vui long nhap so tu 0 den 13.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Roblox Auto-Rejoin Tool for Termux on UGPhone Cloudphone")
    parser.add_argument(
        "action",
        nargs="?",
        default="",
        choices=["", "run", "start", "bg", "stop", "attach", "view", "status", "init", "rejoin", "sync-hb", "update", "diag"],
        help="Optional quick action (run/start/stop/attach/status/init/rejoin/sync-hb/update/diag)",
    )
    parser.add_argument("-c", "--config", default=os.path.join(BASE_DIR, "config.json"), help="Path to config.json")
    parser.add_argument("--run", action="store_true", help="Run watchdog directly (foreground)")
    parser.add_argument("--bg", action="store_true", help="Start watchdog in tmux background")
    parser.add_argument("--stop", action="store_true", help="Stop tmux background watchdog")
    parser.add_argument("--attach", action="store_true", help="Attach to tmux background watchdog")
    parser.add_argument("--status", action="store_true", help="Show live status from running watchdog")
    parser.add_argument("--rejoin-now", action="store_true", help="Force rejoin all enabled clones once")
    parser.add_argument("--sync-hb", action="store_true", help="Copy heartbeat.lua into Delta Autoexecute folder(s)")
    parser.add_argument("--update", action="store_true", help="Update tool & heartbeat.lua from GitHub")
    parser.add_argument("--diag", action="store_true", help="Run diagnostics on rejoin.log, Delta heartbeat & RAM")
    parser.add_argument("--place", default="", help="Set default Place ID (e.g. 8304191830) and save config")
    parser.add_argument("--scan", nargs="?", const="", default=None, help="Scan installed 3rd-party packages")
    parser.add_argument("--init", action="store_true", help="Auto-detect Roblox clones & logged-in accounts")
    parser.add_argument("--login", nargs="?", const="", default=None, help="Login clones via cookie")
    args = parser.parse_args()

    if args.action == "run":
        args.run = True
    elif args.action in ("start", "bg"):
        args.bg = True
    elif args.action == "stop":
        args.stop = True
    elif args.action in ("attach", "view"):
        args.attach = True
    elif args.action == "status":
        args.status = True
    elif args.action == "init":
        args.init = True
    elif args.action == "rejoin":
        args.rejoin_now = True
    elif args.action == "sync-hb":
        args.sync_hb = True
    elif args.action == "update":
        args.update = True
    elif args.action == "diag":
        args.diag = True

    if args.diag:
        return run_diagnostics(args.config)

    if args.update:
        return self_update_from_github(args.config)

    if args.sync_hb:
        cfg = ensure_default_config(args.config)
        synced = sync_heartbeat_to_delta(
            port=int(cfg.get("port", 8765)),
            accounts=cfg.get("accounts", []),
            base_dir=os.path.dirname(os.path.abspath(args.config)),
        )
        if synced:
            print(f"[OK] Da chen rj_heartbeat.lua vao: {', '.join(synced)}")
            return 0
        print("[WARN] Khong tim thay thu muc Delta/Autoexecute (kiem tra /sdcard/Delta/Autoexecute).")
        return 1

    if args.place:
        cfg = ensure_default_config(args.config)
        cfg["defaults"]["place_id"] = args.place.strip()
        cfg["defaults"]["join_url"] = ""
        save_config(args.config, cfg)
        print(f"[OK] Da cap nhat default place_id = {cfg['defaults']['place_id']}")
        if not any([args.run, args.bg, args.rejoin_now, args.init]):
            return 0

    if args.scan is not None:
        try:
            pkgs = scan_packages(args.scan)
        except Exception as exc:
            print(f"Loi scan package: {exc}")
            return 1
        print(f"Tim thay {len(pkgs)} package:")
        for p in pkgs:
            print(f"  - {p}")
        return 0

    if args.init:
        try:
            return init_config_from_device(args.config)
        except Exception as exc:
            print(f"Loi --init: {exc}")
            return 1

    if args.login is not None:
        try:
            return login_with_cookies(args.config, args.login)
        except Exception as exc:
            print(f"Loi --login: {exc}")
            return 1

    if args.bg:
        start_bg(args.config)
        return 0

    if args.stop:
        stop_bg()
        return 0

    if args.attach:
        attach_bg()
        return 0

    if args.status:
        return print_live_status(args.config)

    if args.rejoin_now:
        return run_watchdog(args.config, force_rejoin_once=True)

    if args.run:
        return run_watchdog(args.config)

    return interactive_menu(args.config)


if __name__ == "__main__":
    sys.exit(main())
