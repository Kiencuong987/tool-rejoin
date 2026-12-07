# C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\rejoin_tool.py
#!/usr/bin/env python3
"""Rooted Android 10 Roblox multi-clone auto-join & heartbeat watchdog (Termux)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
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


_LOG_FILE_PATH = ""
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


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


def run_root(cmd: str, timeout: int = 15) -> subprocess.CompletedProcess:
    """Execute a shell command as root (directly if already uid 0, else via su)."""
    is_root = getattr(os, "geteuid", lambda: -1)() == 0
    argv = ["sh", "-c", cmd] if is_root else ["su", "-c", cmd]
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def scan_packages(filter_text: str = "") -> list[str]:
    """List third-party Android packages via pm list packages -3."""
    res = run_root("pm list packages -3", timeout=20)
    if res.returncode != 0:
        raise RuntimeError(f"pm list packages failed: {res.stderr.strip()}")
    pkgs = []
    needle = filter_text.strip().lower()
    for line in res.stdout.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            pkg = line[len("package:"):].strip()
            if not needle or needle in pkg.lower():
                pkgs.append(pkg)
    return sorted(pkgs)


def detect_roblox_packages() -> list[str]:
    """Detect Roblox and custom-package Roblox clones on the rooted device."""
    script = (
        'for p in $(pm list packages -3 | cut -d: -f2); do '
        'if [ -d "/data/data/$p/files/appData" ] || '
        'ls /data/data/"$p"/shared_prefs/*roblox* >/dev/null 2>&1 || '
        'ls /data/app/*"$p"*/lib/*/libroblox.so >/dev/null 2>&1 || '
        'ls /data/app/*/*"$p"*/lib/*/libroblox.so >/dev/null 2>&1; then '
        'echo "$p"; fi; done'
    )
    res = run_root(script, timeout=30)
    if res.returncode != 0:
        raise RuntimeError(f"detect_roblox_packages failed: {res.stderr.strip()}")
    pkgs = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    return sorted(set(pkgs))


def fetch_roblox_username_by_id(user_id: str) -> str:
    """Resolve numeric Roblox UserId to Username via public Roblox Users API."""
    if not user_id or not user_id.isdigit():
        return ""
    url = f"https://users.roblox.com/v1/users/{user_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                return str(data.get("name") or "").strip()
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


def _ensure_webview_cookies_db(pkg: str) -> tuple[bool, str]:
    """Ensure /data/data/<pkg>/app_webview/Default/Cookies exists, initializing app once if needed."""
    q_pkg = shlex.quote(pkg)
    db_path = f"/data/data/{q_pkg}/app_webview/Default/Cookies"
    check = run_root(f'[ -f {db_path} ] && echo "OK"', timeout=10)
    if check.returncode == 0 and "OK" in check.stdout:
        return True, ""

    # Fresh clone never opened yet: launch launcher activity briefly so WebView creates Cookies DB
    run_root(f"monkey -p {q_pkg} -c android.intent.category.LAUNCHER 1", timeout=15)
    time.sleep(6)
    force_stop_package(pkg)
    time.sleep(1)

    check2 = run_root(f'[ -f {db_path} ] && echo "OK"', timeout=10)
    if check2.returncode == 0 and "OK" in check2.stdout:
        return True, ""
    return False, f"khong tim thay {db_path} (hay mo app clone 1 lan roi thu lai)"


def inject_roblox_cookie(pkg: str, raw_cookie: str) -> tuple[bool, str]:
    """Inject .ROBLOSECURITY cookie into a cloned Roblox WebView Cookies SQLite DB as root."""
    cookie = raw_cookie.strip()
    if cookie.lower().startswith(".roblosecurity="):
        cookie = cookie.split("=", 1)[1].strip()
    if not cookie:
        return False, "cookie rong"

    force_stop_package(pkg)
    time.sleep(0.8)

    ok_db, err_db = _ensure_webview_cookies_db(pkg)
    if not ok_db:
        return False, err_db

    q_pkg = shlex.quote(pkg)
    target_dir = f"/data/data/{pkg}/app_webview/Default"
    target_db = f"{target_dir}/Cookies"
    q_target_dir = shlex.quote(target_dir)
    q_target_db = shlex.quote(target_db)

    # Get app UID:GID so injected file keeps exact package ownership
    uid_res = run_root(f"stat -c '%u:%g' /data/data/{q_pkg}", timeout=10)
    uid_gid = uid_res.stdout.strip()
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

            col_names = [row[1] for row in cols_info]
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
        try:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        except Exception:
            pass


def _scan_json_for_identity(obj, found: dict) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if isinstance(v, (str, int)):
                sv = str(v).strip()
                if sv:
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
    """Read logged-in Roblox UserId & Username from /data/data/<pkg>/ via root."""
    q_pkg = shlex.quote(pkg)
    found = {"user_id": "", "username": "", "display_name": "", "source": ""}

    # 1) Check appStorage.json / local storage json files under files/
    json_cmd = (
        f'for f in /data/data/{q_pkg}/files/appData/LocalStorage/*.json '
        f'/data/data/{q_pkg}/files/*.json; do '
        'if [ -f "$f" ]; then echo "===FILE:$f==="; cat "$f"; echo ""; fi; done'
    )
    res_json = run_root(json_cmd, timeout=15)
    if res_json.returncode == 0 and res_json.stdout.strip():
        chunks = res_json.stdout.split("===FILE:")
        for chunk in chunks:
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
                    found["source"] = os.path.basename(fpath.strip())
            except Exception:
                pass

    # 2) Check shared_prefs/*.xml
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
                        if not val:
                            continue
                        if not found["user_id"] and any(t in name_attr for t in ("userid", "user_id")) and val.isdigit():
                            found["user_id"] = val
                            found["source"] = found["source"] or os.path.basename(fpath.strip())
                        elif not found["username"] and any(t in name_attr for t in ("username", "user_name")) and not val.isdigit():
                            found["username"] = val
                            found["source"] = found["source"] or os.path.basename(fpath.strip())
                except Exception:
                    # Fallback regex scan if xml is malformed
                    m_id = re.search(r'name="[^"]*user_?id[^"]*"[^>]*value="(\d+)"', content, re.I)
                    if m_id and not found["user_id"]:
                        found["user_id"] = m_id.group(1)
                    m_un = re.search(r'name="[^"]*user_?name[^"]*"[^>]*>([^<]+)<', content, re.I)
                    if m_un and not found["username"]:
                        found["username"] = m_un.group(1).strip()

    # 3) If we got numeric user_id but no username locally, resolve via public Roblox API
    if resolve_api and found["user_id"] and not found["username"]:
        api_name = fetch_roblox_username_by_id(found["user_id"])
        if api_name:
            found["username"] = api_name

    return found


def is_package_running(pkg: str) -> bool:
    """Check whether any process for pkg is currently alive."""
    res = run_root(f"pidof {shlex.quote(pkg)}", timeout=10)
    return res.returncode == 0 and bool(res.stdout.strip())


def build_join_url(acc: dict, defaults: dict) -> str:
    """Build Roblox deep link from explicit join_url or place_id + private_server_code."""
    join_url = (acc.get("join_url") or defaults.get("join_url") or "").strip()
    if join_url:
        return join_url

    place_id = str(acc.get("place_id") or defaults.get("place_id") or "").strip()
    if not place_id:
        raise ValueError(f"Account '{acc.get('name') or acc.get('package')}' is missing place_id or join_url")

    code = str(acc.get("private_server_code") or defaults.get("private_server_code") or "").strip()
    if code:
        return f"roblox://experiences/start?placeId={place_id}&linkCode={code}"
    return f"roblox://placeId={place_id}"


def force_stop_package(pkg: str) -> None:
    run_root(f"am force-stop {shlex.quote(pkg)}", timeout=15)


def open_app_only(pkg: str) -> tuple[bool, str]:
    """Launch the cloned Roblox app's main launcher activity without joining a game yet."""
    q_pkg = shlex.quote(pkg)
    res_cmp = run_root(f"cmd package resolve-activity --brief {q_pkg}", timeout=10)
    cmp_line = ""
    if res_cmp.returncode == 0 and res_cmp.stdout.strip():
        for line in reversed(res_cmp.stdout.splitlines()):
            line = line.strip()
            if "/" in line and not line.lower().startswith("priority"):
                cmp_line = line
                break

    if cmp_line:
        res = run_root(f"am start --user 0 -n {shlex.quote(cmp_line)}", timeout=20)
        if res.returncode == 0 and "Error:" not in res.stdout and "Exception" not in res.stdout:
            return True, res.stdout.strip()

    res_mk = run_root(f"monkey -p {q_pkg} -c android.intent.category.LAUNCHER 1", timeout=20)
    if res_mk.returncode != 0:
        return False, (res_mk.stderr or res_mk.stdout).strip()
    return True, res_mk.stdout.strip()


def launch_package(pkg: str, join_url: str, activity: str = "") -> tuple[bool, str]:
    """Launch a specific cloned Roblox package directly into the target game URL."""
    q_url = shlex.quote(join_url)
    q_pkg = shlex.quote(pkg)

    if activity.strip():
        comp = shlex.quote(f"{pkg}/{activity.strip()}")
        cmd = f"am start --user 0 -a android.intent.action.VIEW -d {q_url} -n {comp}"
    else:
        cmd = f"am start --user 0 -a android.intent.action.VIEW -d {q_url} -p {q_pkg}"

    res = run_root(cmd, timeout=20)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout).strip()
    if "Error:" in res.stdout or "Exception" in res.stdout:
        return False, res.stdout.strip()
    return True, res.stdout.strip()


class WatchdogState:
    def __init__(self, accounts: list[dict], config_path: str = ""):
        self.lock = threading.Lock()
        self.accounts = accounts
        self.accounts_by_pkg: dict[str, dict] = {a["package"]: a for a in accounts}
        self.config_path = config_path
        self.status: dict[str, dict] = {}
        self.alias_map: dict[str, str] = {}

        for acc in accounts:
            pkg = acc["package"]
            self.status[pkg] = {
                "last_heartbeat": None,
                "last_launch": 0.0,
                "rejoin_count": 0,
                "last_reason": "init",
                "extra": "",
                "source": "",
            }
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

    def record_ping(
        self,
        identifier: str,
        user_id: str = "",
        pkg_hint: str = "",
        extra: str = "",
        source: str = "http",
        ping_ts: float | None = None,
    ) -> tuple[bool, bool, str]:
        """Record a heartbeat. Returns (matched, is_first_after_launch, detail)."""
        now = time.time()
        ts = ping_ts if ping_ts is not None else now
        auto_bound_info = None

        with self.lock:
            target_pkg = None
            for candidate in (pkg_hint, user_id, identifier):
                key = str(candidate or "").strip().lower()
                if key and key in self.alias_map:
                    target_pkg = self.alias_map[key]
                    break

            # Auto-bind neu --init chua doc duoc Name/UserId tu /data/data/<pkg>
            if not target_pkg and (identifier or user_id):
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
                    target_pkg = chosen_pkg
                    if identifier and not chosen_acc.get("heartbeat_id"):
                        chosen_acc["heartbeat_id"] = identifier.strip()
                    if user_id and not chosen_acc.get("user_id"):
                        chosen_acc["user_id"] = user_id.strip()
                    if identifier and (not chosen_acc.get("name") or str(chosen_acc.get("name")).startswith("Clone ")):
                        chosen_acc["name"] = identifier.strip()
                    self._register_aliases_locked(chosen_acc)
                    auto_bound_info = (chosen_pkg, chosen_acc.get("heartbeat_id", ""), chosen_acc.get("user_id", ""))

            if not target_pkg:
                return False, False, f"unknown id='{identifier}' uid='{user_id}' pkg='{pkg_hint}'"

            st = self.status[target_pkg]
            # Bo qua file heartbeat cu truoc lan launch gan nhat
            if ping_ts is not None and st["last_launch"] > 0 and ping_ts < (st["last_launch"] - 2.0):
                return False, False, f"stale file hb ({target_pkg})"

            prev_hb = st["last_heartbeat"]
            first_ping = prev_hb is None
            if prev_hb is None or ts > prev_hb:
                st["last_heartbeat"] = min(ts, now)
            st["extra"] = extra
            st["source"] = source
            acc_name = self.accounts_by_pkg[target_pkg].get("name", target_pkg)
            detail = f"{acc_name} ({target_pkg}) via {source}"

        if auto_bound_info:
            b_pkg, b_name, b_uid = auto_bound_info
            log(f"[AUTO-BIND] Gan tu dong {b_pkg} <-> Name={b_name or '?'}, UserId={b_uid or '?'}")
            self._persist_bound_identity(b_pkg, b_name, b_uid)

        return True, first_ping, detail

    def snapshot(self) -> list[dict]:
        with self.lock:
            now = time.time()
            rows = []
            for acc in self.accounts:
                pkg = acc["package"]
                st = self.status[pkg]
                hb = st["last_heartbeat"]
                rows.append({
                    "name": acc.get("name", pkg),
                    "package": pkg,
                    "heartbeat_id": acc.get("heartbeat_id", ""),
                    "user_id": acc.get("user_id", ""),
                    "hb_age_sec": round(now - hb, 1) if hb is not None else None,
                    "launch_age_sec": round(now - st["last_launch"], 1) if st["last_launch"] > 0 else None,
                    "rejoin_count": st["rejoin_count"],
                    "last_reason": st["last_reason"],
                    "extra": st["extra"],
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

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/ping":
                qs = parse_qs(parsed.query)
                ident = (qs.get("id") or qs.get("user") or [""])[0]
                uid = (qs.get("uid") or [""])[0]
                pkg = (qs.get("pkg") or [""])[0]
                extra = (qs.get("info") or [""])[0]
                ok, first_ping, detail = wd_state.record_ping(ident, uid, pkg, extra, source="http")
                if ok:
                    if first_ping or verbose_ping:
                        log(f"[PING-OK] {detail} (id={ident or '?'} uid={uid or '?'})")
                    self._send_json(200, {"ok": True, "matched": detail})
                else:
                    log(f"[PING-UNKNOWN] {detail}")
                    self._send_json(404, {"ok": False, "error": detail})
                return

            if parsed.path == "/status":
                self._send_json(200, {"ok": True, "accounts": wd_state.snapshot()})
                return

            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/ping":
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(min(length, 8192)) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {}

            ident = str(data.get("id") or data.get("user") or "")
            uid = str(data.get("uid") or "")
            pkg = str(data.get("pkg") or "")
            extra = str(data.get("info") or "")
            ok, first_ping, detail = wd_state.record_ping(ident, uid, pkg, extra, source="http")
            if ok:
                if first_ping or verbose_ping:
                    log(f"[PING-OK] {detail} (id={ident or '?'} uid={uid or '?'})")
                self._send_json(200, {"ok": True, "matched": detail})
            else:
                log(f"[PING-UNKNOWN] {detail}")
                self._send_json(404, {"ok": False, "error": detail})

        def log_message(self, format: str, *args) -> None:
            return

    return HeartbeatHandler


def poll_file_heartbeats(wd_state: WatchdogState, accounts: list[dict], hb_timeout: float, verbose_ping: bool) -> None:
    """Read rj_hb_*.json files written by heartbeat.lua across executor workspace directories."""
    patterns = [
        "/sdcard/Download/roblox-rejoin/rj_hb_*.json",
        "/sdcard/*/Workspace/rj_hb_*.json",
        "/sdcard/*/workspace/rj_hb_*.json",
        "/sdcard/*/*/Workspace/rj_hb_*.json",
        "/sdcard/*/*/workspace/rj_hb_*.json",
        "/sdcard/Android/data/*/files/*/rj_hb_*.json",
        "/sdcard/Android/data/*/files/*/*/rj_hb_*.json",
    ]
    for acc in accounts:
        p = acc["package"]
        patterns.append(f"/data/data/{p}/files/*/rj_hb_*.json")
        patterns.append(f"/data/data/{p}/files/*/*/rj_hb_*.json")

    glob_list = " ".join(patterns)
    cmd = (
        f'for f in {glob_list}; do '
        'if [ -f "$f" ]; then '
        'mt=$(stat -c "%Y" "$f" 2>/dev/null || echo 0); '
        'printf "===HB:%s|%s===\n" "$mt" "$f"; '
        'cat "$f" 2>/dev/null; echo ""; '
        'fi; done'
    )
    res = run_root(cmd, timeout=10)
    if res.returncode != 0 or not res.stdout.strip():
        return

    now = time.time()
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
        if mtime <= 0 or (now - mtime) > (hb_timeout + 15):
            continue

        body = body.strip()
        ident = ""
        uid = ""
        try:
            data = json.loads(body)
            ident = str(data.get("id") or data.get("user") or "").strip()
            uid = str(data.get("uid") or "").strip()
        except Exception:
            m_uid = re.search(r"rj_hb_(\d+)\.json$", fpath.strip())
            if m_uid:
                uid = m_uid.group(1)

        pkg_hint = ""
        m_pkg = re.search(r"/(?:data/data|Android/data)/([^/]+)/", fpath)
        if m_pkg:
            pkg_hint = m_pkg.group(1)

        if not ident and not uid and not pkg_hint:
            continue

        ok, first_ping, detail = wd_state.record_ping(
            ident, uid, pkg_hint, source="file", ping_ts=mtime
        )
        if ok and (first_ping or verbose_ping):
            log(f"[PING-OK] {detail} (id={ident or '?'} uid={uid or '?'})")


def perform_rejoin(
    acc: dict,
    defaults: dict,
    wd_state: WatchdogState,
    reason: str,
    stop_wait_sec: float,
    open_app_wait_sec: float = 10.0,
) -> None:
    pkg = acc["package"]
    name = acc.get("name", pkg)
    join_url = build_join_url(acc, defaults)
    activity = acc.get("activity", "")

    log(f"[REJOIN] {name} ({pkg}) | Ly do: {reason}")
    force_stop_package(pkg)
    time.sleep(stop_wait_sec)

    ok_open, out_open = open_app_only(pkg)
    if ok_open:
        log(f"[OPEN-APP] {name} ({pkg}) | Cho {open_app_wait_sec:.0f}s de app on dinh roi vao game...")
    else:
        log(f"[OPEN-APP-WARN] {name} ({pkg}): {out_open}")

    if open_app_wait_sec > 0:
        time.sleep(open_app_wait_sec)

    ok, out = launch_package(pkg, join_url, activity)

    with wd_state.lock:
        st = wd_state.status[pkg]
        st["last_launch"] = time.time()
        st["last_heartbeat"] = None
        st["rejoin_count"] += 1
        st["last_reason"] = reason

    if ok:
        log(f"[LAUNCHED] {name} -> {join_url}")
    else:
        log(f"[LAUNCH-ERR] {name} ({pkg}): {out}")


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(path: str, cfg: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")


def init_config_from_device(config_path: str) -> int:
    """Auto-detect all Roblox clones and populate config.json with logged-in account info."""
    cfg = load_config(config_path) if os.path.exists(config_path) else {
        "port": 8765,
        "check_interval_sec": 5,
        "heartbeat_timeout_sec": 75,
        "grace_period_sec": 90,
        "launch_stagger_sec": 15,
        "open_app_wait_sec": 10,
        "stop_wait_sec": 1.5,
        "status_print_sec": 20,
        "log_file": "rejoin.log",
        "auto_join_on_start": True,
        "force_rejoin_on_start": False,
        "auto_detect_identity": True,
        "auto_discover_clones": True,
        "login_with_cookie_on_start": False,
        "verbose_ping": False,
        "defaults": {
            "place_id": "1234567890",
            "private_server_code": "",
            "join_url": "",
        },
        "accounts": [],
    }

    existing_by_pkg = {a["package"]: a for a in cfg.get("accounts", []) if a.get("package")}
    pkgs = detect_roblox_packages()
    if not pkgs:
        print("Khong tim thay ban Roblox/clone nao. Ban thu dung: python rejoin_tool.py --scan")
        return 1

    new_accounts = []
    for idx, pkg in enumerate(pkgs, start=1):
        ident = extract_account_identity(pkg, resolve_api=True)
        prev = existing_by_pkg.get(pkg, {})
        username = ident["username"] or prev.get("heartbeat_id", "")
        user_id = ident["user_id"] or prev.get("user_id", "")
        label = username or prev.get("name") or f"Clone {idx}"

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
        print(f"  + {pkg} => Name: '{username or '?'}' | UserId: '{user_id or '?'}'")

    cfg["accounts"] = new_accounts
    save_config(config_path, cfg)
    print(f"Da cap nhat {len(new_accounts)} clone vao {config_path}.")
    return 0


def resolve_accounts_runtime(cfg: dict) -> list[dict]:
    """Build active account list, auto-discovering clones & logged-in IDs/names if enabled."""
    auto_discover = bool(cfg.get("auto_discover_clones", False))
    auto_identity = bool(cfg.get("auto_detect_identity", True))

    accounts = list(cfg.get("accounts", []))
    if auto_discover:
        existing_pkgs = {a["package"] for a in accounts if a.get("package")}
        try:
            detected = detect_roblox_packages()
            for idx, pkg in enumerate(detected, start=1):
                if pkg not in existing_pkgs:
                    accounts.append({
                        "name": f"Clone {len(accounts) + 1}",
                        "package": pkg,
                        "heartbeat_id": "",
                        "user_id": "",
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
            if not acc.get("heartbeat_id") or not acc.get("user_id"):
                try:
                    ident = extract_account_identity(acc["package"], resolve_api=True)
                    if ident["username"] and not acc.get("heartbeat_id"):
                        acc["heartbeat_id"] = ident["username"]
                    if ident["user_id"] and not acc.get("user_id"):
                        acc["user_id"] = ident["user_id"]
                    if ident["username"] and (not acc.get("name") or acc["name"].startswith("Clone ")):
                        acc["name"] = ident["username"]
                    log(
                        f"[ACCOUNT] {acc['package']} -> "
                        f"Name: {acc.get('heartbeat_id') or '?'} | UserId: {acc.get('user_id') or '?'}"
                    )
                except Exception as exc:
                    log(f"[WARN] Khong doc duoc info tu {acc['package']}: {exc}")

    return active


def load_cookies_file(path: str) -> list[tuple[str, str]]:
    """Load cookies from a text file. Supports '<cookie>' or '<package>|<cookie>' per line."""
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
    """Validate a cookie, inject it into the account's clone DB, and update name/user_id."""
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
    """Inject .ROBLOSECURITY cookies into clones and update config.json with verified accounts."""
    if not os.path.exists(config_path):
        init_config_from_device(config_path)

    cfg = load_config(config_path)
    accounts = cfg.get("accounts", [])
    if not accounts and cfg.get("auto_discover_clones", True):
        init_config_from_device(config_path)
        cfg = load_config(config_path)
        accounts = cfg.get("accounts", [])

    if not accounts:
        print("Chua co clone nao trong config.json. Hay chay: python rejoin_tool.py --init")
        return 1

    # Map cookies from cookies_file if provided, otherwise read per-account "cookie" in config.json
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
            acc = None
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
        print("Khong co cookie nao de dang nhap. Dien 'cookie' vao config.json hoac truyen --login cookies.txt")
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


TMUX_SESSION = "rj_bg"


def ensure_default_config(config_path: str) -> dict:
    if os.path.exists(config_path):
        return load_config(config_path)
    cfg = {
        "port": 8765,
        "check_interval_sec": 5,
        "heartbeat_timeout_sec": 75,
        "grace_period_sec": 90,
        "launch_stagger_sec": 15,
        "open_app_wait_sec": 10,
        "stop_wait_sec": 1.5,
        "status_print_sec": 20,
        "log_file": "rejoin.log",
        "auto_join_on_start": True,
        "force_rejoin_on_start": False,
        "auto_detect_identity": True,
        "auto_discover_clones": True,
        "login_with_cookie_on_start": False,
        "verbose_ping": False,
        "defaults": {
            "place_id": "1234567890",
            "private_server_code": "",
            "join_url": "",
        },
        "accounts": [],
    }
    save_config(config_path, cfg)
    return cfg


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
        print(f"Tool dang chay ngam san trong tmux ({TMUX_SESSION}). Chon muc 3 de xem hoac 4 de dung.")
        return
    acquire_wake_lock()
    script_path = os.path.abspath(__file__)
    cfg_abs = os.path.abspath(config_path)
    py_bin = sys.executable or "python"
    cmd = f"{shlex.quote(py_bin)} {shlex.quote(script_path)} --run -c {shlex.quote(cfg_abs)}"
    res = subprocess.run(["tmux", "new-session", "-d", "-s", TMUX_SESSION, cmd], capture_output=True, text=True)
    if res.returncode == 0:
        print(f"[OK] Da bat tool chay ngam trong tmux ({TMUX_SESSION}).")
        print("Ban co the dong app Cloudphone; tool van tu dong rejoin 24/7.")
    else:
        print(f"[ERR] Khong bat duoc tmux: {res.stderr.strip()}")


def attach_bg() -> None:
    if not is_bg_running():
        print("Tool hien KHONG chay ngam.")
        return
    print("Dang mo man hinh tool... (De thoat ra ma tool van chay: bam Ctrl+B roi bam D)")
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


def run_watchdog(config_path: str) -> int:
    if not os.path.exists(config_path):
        print(f"Khong tim thay file cau hinh: {config_path}. Hay chay: python rejoin_tool.py --init")
        return 1

    acquire_wake_lock()
    cfg = load_config(config_path)
    global _LOG_FILE_PATH
    raw_log = str(cfg.get("log_file") or "").strip()
    _LOG_FILE_PATH = resolve_tool_path(raw_log, os.path.dirname(os.path.abspath(config_path))) if raw_log else ""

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
        print("Chua co account nao duoc bat hoac tim thay. Hay chay: python rejoin_tool.py --init")
        return 1

    port = int(cfg.get("port", 8765))
    check_interval = float(cfg.get("check_interval_sec", 5))
    hb_timeout = float(cfg.get("heartbeat_timeout_sec", 75))
    grace_period = float(cfg.get("grace_period_sec", 90))
    launch_stagger = float(cfg.get("launch_stagger_sec", 15))
    open_app_wait = float(cfg.get("open_app_wait_sec", 10))
    stop_wait = float(cfg.get("stop_wait_sec", 1.5))
    status_interval = float(cfg.get("status_print_sec", 20))
    auto_join_on_start = bool(cfg.get("auto_join_on_start", True))
    force_rejoin_on_start = bool(cfg.get("force_rejoin_on_start", False))
    verbose_ping = bool(cfg.get("verbose_ping", False))

    wd_state = WatchdogState(accounts, config_path=config_path)

    try:
        server = ReusableHTTPServer(("127.0.0.1", port), make_handler(wd_state, verbose_ping))
    except OSError as exc:
        log(f"[ERR] Khong mo duoc port 127.0.0.1:{port} ({exc}). Co the mot ban tool khac dang chay.")
        return 1

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    log(f"Khoi dong tool | Port HTTP: 127.0.0.1:{port} | So clone: {len(accounts)}")
    log(f"Timeout script: {hb_timeout:.0f}s | Thoi gian cho load game: {grace_period:.0f}s")

    # Khoi dong ban dau theo thu tu, gian cach nhau launch_stagger de tranh lag/OOM
    if auto_join_on_start:
        for idx, acc in enumerate(accounts):
            pkg = acc["package"]
            name = acc.get("name", pkg)
            try:
                running = is_package_running(pkg)
                if force_rejoin_on_start or not running:
                    perform_rejoin(acc, defaults, wd_state, "khoi dong ban dau", stop_wait, open_app_wait)
                    if idx < len(accounts) - 1:
                        time.sleep(launch_stagger)
                else:
                    with wd_state.lock:
                        wd_state.status[pkg]["last_launch"] = time.time()
                        wd_state.status[pkg]["last_reason"] = "da chay san"
                    log(f"[SKIP-START] {name} ({pkg}) dang chay san, cho heartbeat trong {grace_period:.0f}s.")
            except Exception as exc:
                log(f"[START-ERR] {name} ({pkg}): {exc}")
    else:
        now = time.time()
        with wd_state.lock:
            for acc in accounts:
                wd_state.status[acc["package"]]["last_launch"] = now

    last_status_print = 0.0
    last_any_launch = time.time()

    try:
        while True:
            time.sleep(check_interval)
            now = time.time()

            try:
                poll_file_heartbeats(wd_state, accounts, hb_timeout, verbose_ping)
            except Exception as exc:
                log(f"[FILE-HB-ERR] {exc}")

            for acc in accounts:
                pkg = acc["package"]
                try:
                    with wd_state.lock:
                        st = wd_state.status[pkg]
                        last_launch = st["last_launch"]
                        last_hb = st["last_heartbeat"]

                    # Cho du thoi gian de Roblox load & chay script sau khi mo
                    if now - last_launch < grace_period:
                        continue

                    reason = None
                    if not is_package_running(pkg):
                        reason = "app da tat / crash"
                    elif last_hb is None:
                        reason = f"khong thay script bao ve sau {grace_period:.0f}s"
                    elif (now - last_hb) > hb_timeout:
                        reason = f"mat tin hieu script ({now - last_hb:.0f}s > {hb_timeout:.0f}s)"

                    if reason:
                        # Gian cach giua cac lan rejoin de may khong bi nghen
                        since_any = time.time() - last_any_launch
                        if since_any < launch_stagger:
                            time.sleep(launch_stagger - since_any)
                        perform_rejoin(acc, defaults, wd_state, reason, stop_wait, open_app_wait)
                        last_any_launch = time.time()
                except Exception as exc:
                    log(f"[LOOP-ERR] {pkg}: {exc}")

            if time.time() - last_status_print >= status_interval:
                last_status_print = time.time()
                rows = wd_state.snapshot()
                parts = []
                for r in rows:
                    hb_txt = f"{r['hb_age_sec']}s" if r["hb_age_sec"] is not None else "cho"
                    parts.append(f"{r['name']}[hb:{hb_txt}, rj:{r['rejoin_count']}]")
                log("[STATUS] " + " | ".join(parts))

    except KeyboardInterrupt:
        log("Dang dung tool...")
        server.shutdown()
        return 0


def menu_edit_game_target(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    defaults = cfg.setdefault("defaults", {})
    print("\n--- CAI DAT GAME MAC DINH ---")
    print(f"Place ID hien tai         : {defaults.get('place_id') or '(trong)'}")
    print(f"Private Server Code       : {defaults.get('private_server_code') or '(trong)'}")
    print(f"Link Join tuy chinh (URL) : {defaults.get('join_url') or '(trong)'}")
    print("\nChon kieu nhap:")
    print("  1. Nhap Place ID (va ma Private Server neu co)")
    print("  2. Dan truc tiep Link game / Share link VIP")
    print("  0. Quay lai")
    ch = input("Chon: ").strip()
    if ch == "1":
        pid = input("Nhap Place ID (vi du 2753915549): ").strip()
        if pid:
            defaults["place_id"] = pid
            defaults["join_url"] = ""
            code = input("Nhap linkCode Private Server (bo trong neu vao server thuong): ").strip()
            defaults["private_server_code"] = code
            save_config(config_path, cfg)
            print("[OK] Da luu Place ID vao config.json.")
    elif ch == "2":
        url = input("Dan Link game / Private Server URL: ").strip()
        if url:
            defaults["join_url"] = url
            save_config(config_path, cfg)
            print("[OK] Da luu Link game vao config.json.")


def menu_cookie_login(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    accounts = cfg.get("accounts", [])
    if not accounts:
        print("Chua co danh sach clone. Dang tu quet clone tren may...")
        if init_config_from_device(config_path) != 0:
            return
        cfg = load_config(config_path)
        accounts = cfg.get("accounts", [])

    print("\n--- DANG NHAP ROBLOX BANG COOKIE ---")
    print("  1. Dan Cookie cho 1 clone cu the")
    print("  2. Nap hang loat tu file (vi du cookies.txt)")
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
        fpath = input("Nhap duong dan file cookie (mac dinh cookies.txt): ").strip() or "cookies.txt"
        if not os.path.exists(fpath):
            alt_path = resolve_tool_path(fpath, os.path.dirname(os.path.abspath(config_path)))
            if os.path.exists(alt_path):
                fpath = alt_path
        login_with_cookies(config_path, fpath)
    elif ch == "3":
        login_with_cookies(config_path, "")


def menu_manage_clones(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    accounts = cfg.get("accounts", [])
    while True:
        print("\n--- QUAN LY CLONE & THOI GIAN ---")
        if not accounts:
            print("  (Chua co clone trong config.json - hay chon muc 5 o menu chinh de quet)")
        else:
            for i, acc in enumerate(accounts, start=1):
                st = "ON " if acc.get("enabled", True) else "OFF"
                print(f"  {i}. [{st}] {acc.get('name', '?')} | {acc['package']} | uid:{acc.get('user_id') or '?'}")
        print(
            f"\nThong so hien tai: timeout={cfg.get('heartbeat_timeout_sec', 75)}s | "
            f"grace={cfg.get('grace_period_sec', 90)}s | stagger={cfg.get('launch_stagger_sec', 15)}s | "
            f"open_wait={cfg.get('open_app_wait_sec', 10)}s"
        )
        print("  - Nhap so (1..N) de BAT/TAT clone tuong ung")
        print("  - Nhap 't' de chinh thoi gian timeout / cho load / cho mo app / gian cach")
        print("  - Nhap '0' de quay lai")
        cmd = input("Chon: ").strip().lower()
        if cmd == "0" or not cmd:
            return
        if cmd == "t":
            for key, prompt in (
                ("heartbeat_timeout_sec", "Timeout mat tin hieu script (giay, goi y 75): "),
                ("grace_period_sec", "Thoi gian cho load game sau khi mo (giay, goi y 90): "),
                ("open_app_wait_sec", "Thoi gian cho sau khi mo Roblox truoc khi vao game (giay, mac dinh 10): "),
                ("launch_stagger_sec", "Gian cach mo giua cac clone (giay, goi y 15): "),
            ):
                val = input(f"{prompt}[hien tai {cfg.get(key)}] ").strip()
                if val:
                    try:
                        cfg[key] = float(val)
                    except ValueError:
                        print("Gia tri khong hop le, bo qua.")
            save_config(config_path, cfg)
            print("[OK] Da luu thong so.")
        elif cmd.isdigit() and 1 <= int(cmd) <= len(accounts):
            acc = accounts[int(cmd) - 1]
            acc["enabled"] = not acc.get("enabled", True)
            save_config(config_path, cfg)


def menu_view_log(config_path: str) -> None:
    cfg = ensure_default_config(config_path)
    raw_log = str(cfg.get("log_file") or "rejoin.log").strip()
    log_path = resolve_tool_path(raw_log, os.path.dirname(os.path.abspath(config_path)))
    if not os.path.exists(log_path):
        print(f"Chua co file log: {log_path}")
        return
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    print(f"\n--- 30 DONG LOG GAN NHAT ({log_path}) ---")
    for line in lines[-30:]:
        print(line, end="")


def interactive_menu(config_path: str) -> int:
    ensure_default_config(config_path)
    while True:
        cfg = load_config(config_path)
        accounts = cfg.get("accounts", [])
        enabled_cnt = sum(1 for a in accounts if a.get("enabled", True))
        defaults = cfg.get("defaults", {})
        target = defaults.get("join_url") or f"PlaceId={defaults.get('place_id') or '?'}"
        bg_status = "DANG CHAY" if is_bg_running() else "DA DUNG"

        print("\n==================================================")
        print("   ROBLOX MULTI-CLONE REJOIN (CLOUDPHONE ROOT)")
        print("==================================================")
        print(f"  Trang thai nen (tmux) : {bg_status}")
        print(f"  Clone trong config    : {enabled_cnt}/{len(accounts)} dang bat")
        print(f"  Muc tieu mac dinh     : {target}")
        print("--------------------------------------------------")
        print("  1. Chay truc tiep (xem log ngay tai man hinh nay)")
        print("  2. Chay ngam 24/7 trong tmux (an toan khi tat app)")
        print("  3. Xem man hinh tool dang chay ngam (tmux attach)")
        print("  4. Dung tool dang chay ngam")
        print("  5. Quet clone & tu lay Name/UserId da dang nhap")
        print("  6. Cai dat Place ID / Link Private Server")
        print("  7. Dang nhap acc Roblox bang Cookie")
        print("  8. Bat/Tat tung clone & chinh thoi gian")
        print("  9. Xem log gan nhat (rejoin.log)")
        print("  0. Thoat")
        print("==================================================")

        try:
            choice = input("Nhap so (0-9): ").strip()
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
                print(f"[ERR] Loi quet clone (kiem tra quyen root su): {exc}")
        elif choice == "6":
            menu_edit_game_target(config_path)
        elif choice == "7":
            menu_cookie_login(config_path)
        elif choice == "8":
            menu_manage_clones(config_path)
        elif choice == "9":
            menu_view_log(config_path)
        elif choice == "0":
            return 0
        else:
            print("Vui long nhap so tu 0 den 9.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Roblox Multi-Clone Auto-Join & Rejoin Tool (Rooted Android 10)")
    parser.add_argument("-c", "--config", default=os.path.join(BASE_DIR, "config.json"), help="Path to config.json")
    parser.add_argument("--run", action="store_true", help="Run watchdog directly (non-interactive)")
    parser.add_argument("--scan", nargs="?", const="", default=None, help="Scan installed 3rd-party packages (optional filter)")
    parser.add_argument("--init", action="store_true", help="Auto-detect Roblox clones & logged-in accounts into config.json")
    parser.add_argument("--login", nargs="?", const="", default=None, help="Login clones via cookie (from config.json or optional cookies.txt)")
    args = parser.parse_args()

    if args.scan is not None:
        try:
            pkgs = scan_packages(args.scan)
        except Exception as exc:
            print(f"Loi scan package (can quyen root su): {exc}")
            return 1
        print(f"Tim thay {len(pkgs)} package:")
        for p in pkgs:
            print(f"  - {p}")
        return 0

    if args.init:
        try:
            return init_config_from_device(args.config)
        except Exception as exc:
            print(f"Loi --init (can quyen root su): {exc}")
            return 1

    if args.login is not None:
        try:
            return login_with_cookies(args.config, args.login)
        except Exception as exc:
            print(f"Loi --login: {exc}")
            return 1

    if args.run:
        return run_watchdog(args.config)

    return interactive_menu(args.config)


if __name__ == "__main__":
    sys.exit(main())
