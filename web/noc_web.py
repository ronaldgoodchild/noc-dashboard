"""
REGTeches NOC Web Dashboard
Network Operations Center - Web-Based Server Monitor
Developed by Ronald Goodchild
Runs on ZimaOS as a Docker container and windows stand a lone with host networking
"""

import os
import re
import shlex
import argparse
import csv
import io
import sys
import json
import hmac
import ipaddress
from werkzeug.security import generate_password_hash
import time
import uuid
import socket
import platform
import subprocess
import tempfile
import threading
import smtplib
import ssl
import zipfile
import urllib.request
try:
    import speedtest as _speedtest_mod
    SPEEDTEST_OK = True
except ImportError:
    SPEEDTEST_OK = False
try:
    import paramiko   # only for the optional share-usage scan
    PARAMIKO_OK = True
except ImportError:
    PARAMIKO_OK = False
import urllib.parse
from datetime import datetime
from collections import deque
from email.mime.text import MIMEText
from functools import wraps

from flask import (Flask, render_template, request, jsonify, session,
                   redirect, url_for, flash, abort, g)
from markupsafe import Markup

import noc_checks
import noc_network
import noc_places
import noc_users
import noc_windows
from noc_history import RANGES as HISTORY_RANGES, History

# ─── Configuration ───────────────────────────────────────────────────────────

APP_VERSION = "5.24.1"
APP_AUTHOR  = "Ronald Goodchild"

_SCRIPT_DIR     = os.path.dirname(os.path.abspath(__file__))
# Runtime data lives next to the script by default; set NOC_DATA_DIR (e.g. a Docker volume) to relocate it
DATA_DIR        = os.environ.get("NOC_DATA_DIR", _SCRIPT_DIR)
SETTINGS_FILE   = os.path.join(DATA_DIR, "noc_settings.json")
SERVERS_FILE    = os.path.join(DATA_DIR, "noc_servers.json")
SMS_CONFIG_FILE = os.path.join(DATA_DIR, "noc_sms.json")
SPEEDTEST_FILE  = os.path.join(DATA_DIR, "noc_speedtest.json")
HISTORY_FILE    = os.path.join(DATA_DIR, "noc_history.db")
CALENDAR_FILE   = os.path.join(DATA_DIR, "noc_calendar.json")
CAMERAS_FILE    = os.path.join(DATA_DIR, "noc_cameras.json")
USERS_FILE      = os.path.join(DATA_DIR, "noc_users.json")
MAINT_FILE      = os.path.join(DATA_DIR, "noc_maintenance.json")
NETWORK_FILE    = os.path.join(DATA_DIR, "noc_network.json")
LOG_FILE        = os.path.join(DATA_DIR, "noc_events.log")
STATUS_FILE = os.path.join(DATA_DIR, "noc_status.json")
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    pass  # data directory unavailable on this platform - non-fatal

# ─── Load noc_settings.json ──────────────────────────────────────────────────
def _load_app_settings():
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}

_cfg = _load_app_settings()


def _port_number(value):
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("port must be an integer from 1 to 65535") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be an integer from 1 to 65535")
    return port


def _parse_bind_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the NOC web dashboard")
    parser.add_argument("--host", default="0.0.0.0",
                        help="address to bind (default: 0.0.0.0; use 127.0.0.1 for local access)")
    parser.add_argument("--port", type=_port_number,
                        help="listening port (overrides NOC_PORT, then settings, then 8082)")
    parser.add_argument("--reset-2fa", metavar="USERNAME",
                        help="turn off two-step sign-in for this login and exit (lost phone and backup codes)")
    args = parser.parse_args(argv)
    if not args.host.strip():
        parser.error("--host must not be empty")
    if args.port is None:
        try:
            args.port = _port_number(os.environ.get("NOC_PORT", _cfg.get("port", 8082)))
        except argparse.ArgumentTypeError as exc:
            parser.error(str(exc))
    return args


# Help and invalid options must exit before credentials or scanner state are created.
_startup_options = _parse_bind_args() if __name__ == "__main__" else None

def _bootstrap_credentials(cfg):
    """First run: replace missing/default credentials with random ones and save them.

    The web UI is reachable by anyone on the network, so it must never run with the
    old built-in defaults (admin / changeme, "change-this-secret").
    """
    import secrets
    changed = False
    env_secret = os.environ.get("SECRET_KEY")
    if env_secret:
        cfg["secret_key"] = env_secret
    elif cfg.get("secret_key") in (None, "", "change-this-secret"):
        cfg["secret_key"] = secrets.token_hex(32)
        changed = True
    if not cfg.get("auth_pass_hash") and cfg.get("auth_pass") in (None, "", "changeme"):
        cfg["auth_user"] = cfg.get("auth_user") or "admin"
        cfg["auth_pass"] = secrets.token_urlsafe(9)
        print("=" * 60)
        print("  First run - generated login credentials")
        print(f"  Username: {cfg['auth_user']}")
        print(f"  Password: {cfg['auth_pass']}")
        print("  Saved to noc_settings.json (change them under Settings)")
        print("=" * 60)
        changed = True
    if changed:
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except OSError as e:
            print(f"  WARNING: could not save {SETTINGS_FILE}: {e}")
    return cfg


_cfg = _bootstrap_credentials(_cfg)

APP_NAME      = _cfg.get("title",        "REGTeches NOC Web Dashboard")
AUTH_USER     = _cfg["auth_user"]
AUTH_PASS     = _cfg.get("auth_pass", "")
SECRET_KEY    = _cfg["secret_key"]
SCAN_INTERVAL = int(_cfg.get("scan_interval", os.environ.get("SCAN_INTERVAL", "30")))
PING_TIMEOUT  = int(_cfg.get("ping_timeout",  2))
HISTORY_SIZE  = 60

_BUILTIN_NODES = []  # all server config lives in noc_servers.json

CONNECTION_TYPES = {
    "SMB": {"port": 445, "icon": "📁", "desc": "Windows File Share (SMB/CIFS)"},
    "FTP": {"port": 21, "icon": "📥", "desc": "FTP File Transfer"},
    "FTPS": {"port": 990, "icon": "🔒", "desc": "FTP over SSL/TLS"},
    "RDP": {"port": 3389, "icon": "🖥️", "desc": "Remote Desktop Protocol"},
    "SSH": {"port": 22, "icon": "📟", "desc": "Secure Shell"},
    "Telnet": {"port": 23, "icon": "📟", "desc": "Telnet Terminal"},
    "HTTP": {"port": 80, "icon": "🌐", "desc": "Web Interface (HTTP)"},
    "HTTPS": {"port": 443, "icon": "🔒", "desc": "Web Interface (HTTPS)"},
    "Plex": {"port": 32400, "icon": "🎬", "desc": "Plex Media Server"},
    "Custom": {"port": 0, "icon": "🔧", "desc": "Custom Port / Protocol"},
}

SMS_CARRIERS = {
    "AT&T": "txt.att.net",
    "T-Mobile": "tmomail.net",
    "Verizon": "vtext.com",
    "Sprint": "messaging.sprintpcs.com",
    "Xfinity / Comcast": "vtext.com",
    "US Cellular": "email.uscc.net",
    "Boost Mobile": "sms.myboostmobile.com",
    "Cricket": "sms.cricketwireless.net",
    "Metro PCS": "mymetropcs.com",
    "Google Fi": "msg.fi.google.com",
    "Mint Mobile": "tmomail.net",
    "Visible": "vtext.com",
    "Consumer Cellular": "mailmymobile.net",
    "Straight Talk": "vtext.com",
}

# ─── SSL context for self-signed certs ───────────────────────────────────────
_ssl_ctx = ssl.create_default_context()
_ssl_ctx.check_hostname = False
_ssl_ctx.verify_mode = ssl.CERT_NONE

# ─── Flask App ───────────────────────────────────────────────────────────────
app = Flask(
    __name__,
    template_folder=os.path.join(_SCRIPT_DIR, "templates"),
    static_folder=os.path.join(_SCRIPT_DIR, "static"),
)
app.secret_key = SECRET_KEY
app.config['PERMANENT_SESSION_LIFETIME'] = 86400  # 24 hours
app.config['SESSION_COOKIE_SAMESITE'] = "Lax"     # other sites cannot use somebody's sign-in


@app.url_defaults
def _version_of_static_files(endpoint, values):
    """/static/js/x.js?v=5.24.1: a proxy such as Cloudflare lets browsers keep these files for hours, and an
    old script with a new page leaves parts of it empty. A new version has a new address."""
    if endpoint == "static":
        values.setdefault("v", APP_VERSION)


# ─── Global State ────────────────────────────────────────────────────────────
nodes = []
node_statuses = {}        # ip_key -> {"online": bool, "ms": int, "last_check": str}
prev_statuses = {}        # ip_key -> bool (for change detection)
ping_history = {}         # ip_key -> deque of ms values (-1 = offline)
uptime_data = {}          # ip_key -> {"up": int, "total": int}
maintenance_ips = set()
maintenance_timers = {}   # ip -> {"end": timestamp or None (until turned off), "since": timestamp, "note": str}
event_log = deque(maxlen=1000)
sms_config = {}
sms_cooldowns = {}
scan_running = False
scan_lock = threading.Lock()
service_stats = {}        # ip_key -> list of {val, lbl} for inline card display
service_info = {}         # ip_key -> raw numbers from the same collectors (details and averages)
down_since = {}           # ip_key -> [unix time it went down, failed checks in a row]
busy_since = {}           # problem id -> unix time a server's CPU or RAM went over the limit
down_alerted = set()      # ip_keys whose outage was reported, or was already there at the first scan
checkins = {}             # token of a check-in job -> [unix time, has it ever checked in]
level_alerted = {}        # problem id -> name: low-disk and high-load alerts sent and not over yet
level_alert_lock = threading.Lock()
saved_history = None      # History, opened by main(): outages, uptime and load of the last 30 days


last_speedtest = None     # cached {down, up, ping, server, ts} from last speed test
speedtest_history = []    # persisted list of past speed tests (oldest → newest)
SPEEDTEST_HISTORY_MAX = 48


def _load_speedtest_history():
    """Restore speed-test history (and last result) from disk on startup."""
    global speedtest_history, last_speedtest
    if os.path.exists(SPEEDTEST_FILE):
        try:
            with open(SPEEDTEST_FILE, "r", encoding="utf-8") as f:
                speedtest_history = json.load(f).get("history", [])
            if speedtest_history:
                last_speedtest = speedtest_history[-1]
        except Exception:
            speedtest_history, last_speedtest = [], None


def _save_speedtest_history():
    try:
        with open(SPEEDTEST_FILE, "w", encoding="utf-8") as f:
            json.dump({"history": speedtest_history}, f, indent=2)
    except OSError as e:
        log_event(f"Speed test history save error: {e}", "ERROR")


_load_speedtest_history()

# ── Calendar / scheduled-events store ───────────────────────────────────────
calendar_events = {}      # "YYYY-MM-DD" -> [ {type, text}, ... ]


def _load_calendar():
    global calendar_events
    if os.path.exists(CALENDAR_FILE):
        try:
            with open(CALENDAR_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            calendar_events = data if isinstance(data, dict) else {}
        except Exception:
            calendar_events = {}


def _save_calendar():
    try:
        with open(CALENDAR_FILE, "w", encoding="utf-8") as f:
            json.dump(calendar_events, f, indent=2, ensure_ascii=False)
        return True
    except OSError as e:
        log_event(f"Calendar save error: {e}", "ERROR")
        return False


_load_calendar()


# ─── Config Persistence ─────────────────────────────────────────────────────

def load_config():
    global nodes
    if os.path.exists(SERVERS_FILE):
        try:
            with open(SERVERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            nodes = data if isinstance(data, list) else data.get("nodes", [])
            if nodes:
                return
        except (json.JSONDecodeError, IOError):
            pass
    # Last resort: built-in stub (user should populate noc_servers.json)
    nodes = [dict(n) for n in _BUILTIN_NODES]
    save_config(backup=False)


def save_config(backup=True):
    global nodes
    if backup:
        # Runs on every edit, so without the history database: an edit does not change it, and it
        # can be many times bigger than all the other files together
        _create_backup("pre-edit", with_history=False)
    try:
        with open(SERVERS_FILE, "w", encoding="utf-8") as f:
            json.dump(nodes, f, indent=2, ensure_ascii=False)
    except IOError as e:
        log_event(f"Config save error: {e}", "ERROR")


# ─── Cameras (noc_cameras.json) ──────────────────────────────────────────────
# Each camera: {id, name, group, type, url, snapshot, notes}
#   link = open the URL in a new tab, iframe = embed a stream page (go2rtc, Scrypted, ...),
#   hls = .m3u8 stream, image = MJPEG / still picture
CAMERA_TYPES = ("link", "iframe", "hls", "image")


def load_cameras():
    if os.path.exists(CAMERAS_FILE):
        try:
            with open(CAMERAS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except (json.JSONDecodeError, IOError):
            pass
    return []


def save_cameras(cams):
    try:
        with open(CAMERAS_FILE, "w", encoding="utf-8") as f:
            json.dump(cams, f, indent=2, ensure_ascii=False)
        return True
    except IOError as e:
        log_event(f"Camera save error: {e}", "ERROR")
        return False


def load_sms_config():
    global sms_config
    if os.path.exists(SMS_CONFIG_FILE):
        try:
            with open(SMS_CONFIG_FILE, "r", encoding="utf-8") as f:
                sms_config = json.load(f)
                return
        except (json.JSONDecodeError, IOError):
            pass
    sms_config = {
        "enabled": False,
        "recipients": [],
        "smtp_server": "smtp.gmail.com",
        "smtp_port": 587,
        "smtp_user": "",
        "smtp_pass": "",
        "alert_offline": True,
        "alert_online": True,
        "alert_disk": True,
        "alert_load": True,
        "alert_cert": True,
        "cooldown_minutes": 5,
        # Email alerts
        "email_enabled": False,
        "email_recipients": [],
        # Webhook alerts
        "discord_webhook": "",
        "slack_webhook": "",
        # ntfy push notifications (ntfy.sh or your own server)
        "ntfy_url": "https://ntfy.sh",
        "ntfy_topic": "",
        # Telegram bot, Pushover, and any address that accepts JSON (Home Assistant, n8n, ...)
        "telegram_token": "",
        "telegram_chat": "",
        "pushover_user": "",
        "pushover_token": "",
        "custom_webhook": "",
    }


def save_sms_config():
    try:
        with open(SMS_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(sms_config, f, indent=2, ensure_ascii=False)
    except IOError:
        pass


# ─── Backup / Restore ────────────────────────────────────────────────────────

BACKUP_DIR  = os.path.join(DATA_DIR, "backups")
MAX_BACKUPS = 5          # keep 5 rolling copies; oldest is removed first
BACKUP_NAME = re.compile(r"backup_\d{8}_\d{6}_[a-z-]+\.zip")
_backup_lock = threading.Lock()


def _is_node_list(data):
    data = data.get("nodes") if isinstance(data, dict) else data
    return isinstance(data, list) and all(isinstance(n, dict) for n in data)


def _is_object(data):
    return isinstance(data, dict)


def _is_list(data):
    return isinstance(data, list)


def _data_files():
    """The only files a backup holds and a restore may write: name -> (path, check of the content).

    Not in here: the event log, the status file and the SSH host keys, which the app makes again by
    itself. The history database is handled apart, because it cannot be copied as a plain file.
    """
    return {os.path.basename(path): (path, check) for path, check in (
        (SERVERS_FILE, _is_node_list),
        (SETTINGS_FILE, _is_object),
        (SMS_CONFIG_FILE, _is_object),
        (CAMERAS_FILE, _is_list),
        (CALENDAR_FILE, _is_object),
        (SPEEDTEST_FILE, _is_object),
        (MAINT_FILE, _is_object),
        (USERS_FILE, noc_users.valid_file),
        (NETWORK_FILE, _is_object),
    )}


def _history():
    return saved_history or History(HISTORY_FILE, log_event)


def _create_backup(reason="auto", with_history=True):
    """Zip the data files into a timestamped backup. Returns its name, or None when it failed."""
    filename = f"backup_{datetime.now():%Y%m%d_%H%M%S}_{reason}.zip"
    path = os.path.join(BACKUP_DIR, filename)
    tmp = path + ".tmp"
    try:
        with _backup_lock:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            try:
                with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
                    for name, (source, _check) in _data_files().items():
                        if os.path.isfile(source):
                            zf.write(source, name)
                    if with_history and os.path.isfile(HISTORY_FILE):
                        with tempfile.TemporaryDirectory(dir=BACKUP_DIR) as folder:
                            copy = os.path.join(folder, "history.db")
                            _history().copy_to(copy)
                            zf.write(copy, os.path.basename(HISTORY_FILE))
                os.replace(tmp, path)       # a half-written backup never shows up in the list
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            _prune_backups()
        log_event(f"Backup created: {filename}", "INFO")
        return filename
    except Exception as e:
        log_event(f"Backup create error: {e}", "ERROR")
        return None


def _backup_names():
    """Names of the saved backups, oldest first."""
    try:
        return sorted(f for f in os.listdir(BACKUP_DIR) if BACKUP_NAME.fullmatch(f))
    except OSError:
        return []


def _prune_backups():
    """Delete oldest backups so only MAX_BACKUPS zip files are kept."""
    for name in _backup_names()[:-MAX_BACKUPS]:
        try:
            os.remove(os.path.join(BACKUP_DIR, name))
        except OSError:
            pass


def _restore_backup(path):
    """Put the data files of a backup back and load them. Returns (restored names, damaged names).

    Files are picked by their exact name and written to their fixed place, so nothing else in the
    zip (program files of old backups, names with a path) is ever unpacked.
    """
    restored, damaged = [], []
    history_name = os.path.basename(HISTORY_FILE)
    with _backup_lock, zipfile.ZipFile(path) as zf:
        inside, good = set(zf.namelist()), []
        for name, (target, check) in _data_files().items():
            if name not in inside:
                continue
            raw = zf.read(name)
            try:
                valid = check(json.loads(raw.decode("utf-8")))
            except ValueError:
                valid = False
            if valid:
                good.append((name, target, raw))
            else:
                damaged.append(name)
        history = zf.read(history_name) if history_name in inside else None

        os.makedirs(DATA_DIR, exist_ok=True)
        for name, target, raw in good:
            with open(target, "wb") as f:       # not os.replace: the file can be a Docker bind mount
                f.write(raw)
            restored.append(name)
        if history is not None:
            with tempfile.TemporaryDirectory(dir=BACKUP_DIR) as folder:
                copy = os.path.join(folder, "history.db")
                with open(copy, "wb") as f:
                    f.write(history)
                (restored if _history().restore_from(copy) else damaged).append(history_name)
        _reload_data(restored)
    return restored, damaged


def _reload_data(names):
    """Load restored files into the running app. Login, title and port wait for a restart."""
    global SCAN_INTERVAL, PING_TIMEOUT
    if os.path.basename(SERVERS_FILE) in names:
        load_config()
    if os.path.basename(SMS_CONFIG_FILE) in names:
        load_sms_config()
    if os.path.basename(CALENDAR_FILE) in names:
        _load_calendar()
    if os.path.basename(SPEEDTEST_FILE) in names:
        _load_speedtest_history()
    if os.path.basename(MAINT_FILE) in names:
        _load_maintenance()
    if os.path.basename(NETWORK_FILE) in names:
        network.load()
    if os.path.basename(SETTINGS_FILE) in names:
        new = _load_app_settings()
        _cfg.update(new)
        for key in set(_cfg) - set(new):
            del _cfg[key]
        try:
            SCAN_INTERVAL = int(new.get("scan_interval", SCAN_INTERVAL))
            PING_TIMEOUT  = int(new.get("ping_timeout",  PING_TIMEOUT))
        except (TypeError, ValueError):
            log_event("The restored scan or ping interval is not a number; kept the current one", "WARN")
    if os.path.basename(HISTORY_FILE) in names:
        # What is going on right now is newer than the backup: keep it, or jobs that checked in
        # since then would look late and alerts that were already sent would go out again.
        history = _history()
        for token, (last, seen) in history.checkins().items():
            if last > checkins.get(token, (0, False))[0]:
                checkins[token] = [last, seen]
        for token, (last, seen) in list(checkins.items()):
            history.save_checkin(token, last, seen)
        history.save_alerted(dict(level_alerted))
        uptime_data.clear()
        uptime_data.update(history.uptime())


# ─── Event Logger ────────────────────────────────────────────────────────────

def log_event(message, level="INFO"):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = {"ts": ts, "level": level, "msg": message}
    event_log.append(entry)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] [{level}] {message}\n")
    except IOError:
        pass


# ─── SMS Alerts ──────────────────────────────────────────────────────────────

def send_sms_alert(subject, body):
    if not sms_config.get("enabled") or not sms_config.get("recipients"):
        return
    smtp_user = sms_config.get("smtp_user", "")
    smtp_pass = sms_config.get("smtp_pass", "")
    if not smtp_user or not smtp_pass:
        return

    def _send():
        try:
            server = smtplib.SMTP(sms_config.get("smtp_server", "smtp.gmail.com"),
                                  sms_config.get("smtp_port", 587), timeout=15)
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            for recip in sms_config.get("recipients", []):
                phone = recip.get("phone", "").strip().replace("-", "").replace(" ", "")
                carrier = recip.get("carrier", "")
                gateway = SMS_CARRIERS.get(carrier)
                if not phone or not gateway:
                    continue
                to_addr = f"{phone}@{gateway}"
                msg = MIMEText(body)
                msg["From"] = smtp_user
                msg["To"] = to_addr
                msg["Subject"] = subject
                server.sendmail(smtp_user, to_addr, msg.as_string())
            server.quit()
        except Exception as e:
            log_event(f"SMS send error: {e}", "ERROR")

    threading.Thread(target=_send, daemon=True).start()


def send_email_alert(subject, body):
    """Send a plain-text email to each address in sms_config['email_recipients']."""
    if not sms_config.get("email_enabled"):
        return
    recipients = [r.strip() for r in sms_config.get("email_recipients", []) if r.strip()]
    if not recipients:
        return
    smtp_user = sms_config.get("smtp_user", "")
    smtp_pass = sms_config.get("smtp_pass", "")
    if not smtp_user or not smtp_pass:
        return

    def _send():
        try:
            srv = smtplib.SMTP(sms_config.get("smtp_server", "smtp.gmail.com"),
                               sms_config.get("smtp_port", 587), timeout=15)
            srv.ehlo(); srv.starttls(); srv.ehlo()
            srv.login(smtp_user, smtp_pass)
            for addr in recipients:
                msg = MIMEText(body)
                msg["From"] = smtp_user
                msg["To"] = addr
                msg["Subject"] = subject
                srv.sendmail(smtp_user, addr, msg.as_string())
            srv.quit()
        except Exception as e:
            log_event(f"Email alert error: {e}", "ERROR")

    threading.Thread(target=_send, daemon=True).start()


def send_webhook_alert(subject, body, online=False):
    """POST alert to Discord and/or Slack webhooks."""
    discord_url = sms_config.get("discord_webhook", "").strip()
    slack_url   = sms_config.get("slack_webhook",   "").strip()
    if not discord_url and not slack_url:
        return
    color_int = 0x22c55e if online else 0xef4444   # green / red
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _send():
        if discord_url:
            try:
                payload = json.dumps({
                    "embeds": [{
                        "title": subject,
                        "description": body,
                        "color": color_int,
                        "footer": {"text": f"REGTeches NOC • {ts}"},
                    }]
                }).encode()
                req = urllib.request.Request(
                    discord_url, data=payload,
                    headers={"Content-Type": "application/json"}, method="POST")
                urllib.request.urlopen(req, timeout=10)
                log_event(f"Discord alert sent: {subject}", "INFO")
            except Exception as e:
                log_event(f"Discord webhook error: {e}", "ERROR")

        if slack_url:
            try:
                payload = json.dumps({
                    "attachments": [{
                        "color": "good" if online else "danger",
                        "title": subject,
                        "text": body,
                        "footer": f"REGTeches NOC • {ts}",
                    }]
                }).encode()
                req = urllib.request.Request(
                    slack_url, data=payload,
                    headers={"Content-Type": "application/json"}, method="POST")
                urllib.request.urlopen(req, timeout=10)
                log_event(f"Slack alert sent: {subject}", "INFO")
            except Exception as e:
                log_event(f"Slack webhook error: {e}", "ERROR")

    threading.Thread(target=_send, daemon=True).start()


def send_ntfy_alert(subject, body, online=False):
    """POST alert to an ntfy topic."""
    ntfy_url   = (sms_config.get("ntfy_url") or "https://ntfy.sh").strip().rstrip("/")
    ntfy_topic = (sms_config.get("ntfy_topic") or "").strip()
    if not ntfy_topic:
        return

    def _send():
        try:
            priority = "default" if online else "high"
            tags     = "white_check_mark" if online else "rotating_light"
            url      = f"{ntfy_url}/{urllib.parse.quote(ntfy_topic, safe='')}"
            safe_title = subject.encode("ascii", errors="replace").decode("ascii")
            req = urllib.request.Request(
                url,
                data=body.encode(),
                headers={
                    "Title":    safe_title,
                    "Priority": priority,
                    "Tags":     tags,
                },
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10)
            log_event(f"ntfy alert sent: {subject}", "INFO")
        except Exception as e:
            log_event(f"ntfy alert error: {e}", "ERROR")

    threading.Thread(target=_send, daemon=True).start()


def _post_push(subject, body, online=False):
    """Telegram, Pushover and the custom webhook. Returns {name: error, or "" when it was accepted}."""
    def get(key):
        return str(sms_config.get(key) or "").strip()

    def form(**fields):
        return urllib.parse.urlencode(fields).encode(), "application/x-www-form-urlencoded"

    jobs = {}
    if get("telegram_token") and get("telegram_chat"):
        bot = urllib.parse.quote(get("telegram_token"), safe=":")
        jobs["Telegram"] = (f"https://api.telegram.org/bot{bot}/sendMessage",
                            *form(chat_id=get("telegram_chat"), text=f"{'🟢' if online else '🔴'} {subject}\n{body}"))
    if get("pushover_user") and get("pushover_token"):
        jobs["Pushover"] = ("https://api.pushover.net/1/messages.json",
                            *form(user=get("pushover_user"), token=get("pushover_token"), title=subject,
                                  message=body, priority=0 if online else 1))
    if get("custom_webhook"):
        jobs["Webhook"] = (get("custom_webhook"), json.dumps({
            "title": subject, "message": body, "ok": bool(online),
            "time": datetime.now().isoformat(timespec="seconds")}).encode(), "application/json")
    results = {}
    for name, (url, data, content_type) in jobs.items():
        try:
            req = urllib.request.Request(url, data=data, headers={"Content-Type": content_type}, method="POST")
            urllib.request.urlopen(req, timeout=10)
            results[name] = ""
            log_event(f"{name} alert sent: {subject}", "INFO")
        except Exception as e:
            results[name] = str(e)
            log_event(f"{name} alert error: {e}", "ERROR")
    return results


def send_push_alert(subject, body, online=False):
    threading.Thread(target=lambda: _post_push(subject, body, online), daemon=True).start()


def send_alert(subject, body, online=False):
    """Send a message every way that is set up."""
    send_sms_alert(subject, body)
    send_email_alert(subject, body)
    send_webhook_alert(subject, body, online=online)
    send_ntfy_alert(subject, body, online=online)
    send_push_alert(subject, body, online=online)


def send_sms_for_ip(ip, name, online=False, ms=0, reason=""):
    cooldown = sms_config.get("cooldown_minutes", 5) * 60
    now = time.time()
    cooldown_key = f"{ip}_{'on' if online else 'off'}"
    last = sms_cooldowns.get(cooldown_key, 0)
    if now - last < cooldown:
        return
    sms_cooldowns[cooldown_key] = now
    timestamp = datetime.now().strftime("%I:%M %p")
    if online:
        subject = f"NOC: {name} ONLINE"
        body = f"[NOC] {name} is back ONLINE at {timestamp}" + (f" ({ms}ms)" if ms is not None else "")
    else:
        subject = f"NOC: {name} OFFLINE"
        body = f"[NOC ALERT] {name} went OFFLINE at {timestamp}" + (f": {reason}" if reason else "")
    send_alert(subject, body, online=online)
    log_event(f"Alert sent: {subject}", "INFO")


# ─── Maintenance mode (noc_maintenance.json) ─────────────────────────────────
# A server in maintenance is not alerted on and not counted as down. It stays in maintenance
# until someone turns it off, or until the end time picked when it was turned on. Saved to disk,
# so a restart or an update does not quietly switch it off.

MAINT_MAX_MINUTES = 60 * 24 * 30     # longest timed window: 30 days


def _maint_minutes(value):
    """Minutes from a request: None (or 0, "", "off") = until turned off; else 1 to 30 days."""
    if value in (None, "", 0, "0", "forever", "off", "until_off"):
        return None
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        return None
    return max(1, min(minutes, MAINT_MAX_MINUTES)) if minutes > 0 else None


def _save_maintenance():
    data = {ip: maintenance_timers.get(ip, {"end": None, "since": time.time(), "note": ""})
            for ip in maintenance_ips}
    try:
        tmp = MAINT_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, MAINT_FILE)
    except OSError as e:
        log_event(f"Could not save maintenance list: {e}", "ERROR")


def _load_maintenance():
    """Put back the servers that were in maintenance before the restart."""
    try:
        with open(MAINT_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    maintenance_ips.clear()
    maintenance_timers.clear()
    for ip, info in data.items():
        info = info if isinstance(info, dict) else {}
        end = info.get("end")
        end = end if isinstance(end, (int, float)) else None
        if end is not None and end <= time.time():
            continue                                   # its window ended while the NOC was off
        maintenance_ips.add(ip)
        maintenance_timers[ip] = {"end": end, "since": info.get("since") or time.time(),
                                  "note": str(info.get("note") or "")[:200],
                                  "reminded": info.get("reminded")}
    if maintenance_ips:
        log_event(f"🔧 {len(maintenance_ips)} server(s) still in maintenance after restart", "INFO")


def _set_maintenance(ip, minutes=None, note=""):
    since = maintenance_timers.get(ip, {}).get("since") if ip in maintenance_ips else None
    maintenance_ips.add(ip)
    maintenance_timers[ip] = {
        "end": time.time() + minutes * 60 if minutes else None,
        "since": since or time.time(),     # changing the end time keeps the original start
        "note": str(note or "")[:200],
        "reminded": maintenance_timers.get(ip, {}).get("reminded") if since else None,
    }


def _clear_maintenance(ip):
    maintenance_ips.discard(ip)
    maintenance_timers.pop(ip, None)


def _maintenance_reminders(now=None):
    """At most one message per server per day (maint_reminder_hours, default 24; 0 = never) saying
    it is still in maintenance, so it is not forgotten. Servers that are due go out in ONE message.
    Down/up alerts for servers in maintenance are never sent."""
    hours = _limit("maint_reminder_hours", 24)
    if hours <= 0 or not maintenance_ips:
        return []
    now = now or time.time()
    due = []
    for ip in sorted(maintenance_ips):
        timer = maintenance_timers.setdefault(ip, {"end": None, "since": now, "note": ""})
        last = timer.get("reminded") or timer.get("since") or now
        if now - last >= hours * 3600:
            due.append(ip)
    if not due:
        return []
    lines = []
    for ip in due:
        timer = maintenance_timers[ip]
        days = (now - (timer.get("since") or now)) / 86400
        since = datetime.fromtimestamp(timer.get("since") or now).strftime("%b %d %I:%M %p")
        lines.append(f"{_find_name_for_ip(ip)} ({ip}) since {since} ({days:.1f} days)"
                     + (f" - {timer['note']}" if timer.get("note") else ""))
        timer["reminded"] = now
    subject = f"NOC: {len(due)} server{'s' if len(due) != 1 else ''} still in maintenance"
    send_alert(subject, "[NOC] Still in maintenance (no alerts are sent for these):\n" + "\n".join(lines),
               online=True)
    log_event(f"🔧 Maintenance reminder sent: {', '.join(_find_name_for_ip(ip) for ip in due)}", "INFO")
    _save_maintenance()
    return due


def _maint_text(minutes):
    if not minutes:
        return "until turned off"
    return f"{minutes // 60}h" if minutes % 60 == 0 else f"{minutes}m"


# ─── Network Scanning ───────────────────────────────────────────────────────

def check_port(host, port, timeout=PING_TIMEOUT):
    """Check if a TCP port is open. Returns (online, ms)."""
    try:
        # Resolve hostname first
        try:
            resolved = socket.gethostbyname(host)
        except Exception:
            resolved = host
        start = time.monotonic()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((resolved, port))
        ms = round((time.monotonic() - start) * 1000, 1)
        s.close()
        return True, max(ms, 0.1)
    except Exception:
        return False, 0


_icmp_warned = False


def _warn_icmp_blocked():
    """Log once that the OS refuses ICMP, so "offline" is not mistaken for a dead server."""
    global _icmp_warned
    if not _icmp_warned:
        _icmp_warned = True
        log_event("ICMP ping blocked - run: sudo setcap cap_net_raw+ep $(which ping), "
                  "or add the NET_RAW capability to the container", "WARN")


def ping_host(host, timeout=PING_TIMEOUT):
    """Ping via ICMP using system ping command. Returns (online, ms)."""
    import subprocess
    host = host.split(":")[0] if ":" in host and not host.startswith("[") else host
    if sys.platform == "win32":
        cmd = ["ping", "-n", "1", "-w", str(int(timeout * 1000)), host]  # -w is milliseconds
    else:
        cmd = ["ping", "-c", "1", "-W", str(timeout), host]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 2)
        out = result.stdout
        if result.returncode != 0:
            stderr = (result.stderr or "").lower()
            if "permission" in stderr or "not permitted" in stderr:
                _warn_icmp_blocked()
            return False, 0
        # Windows exits 0 for "Destination host unreachable" replies from a router;
        # a real echo reply always carries a TTL.
        if sys.platform == "win32" and "ttl=" not in out.lower():
            return False, 0
        for line in out.splitlines():
            m = re.search(r"time\s*([=<])\s*([\d.]+)\s*ms", line, re.IGNORECASE)
            if m:
                return True, max(0.1, round(float(m.group(2)), 1))
        return True, 0.1
    except Exception:
        return False, 0


def _get_connections(node):
    if "connections" in node and node["connections"]:
        return node["connections"]
    ctype = node.get("type", "SMB")
    port = node.get("port", CONNECTION_TYPES.get(ctype, {}).get("port", 0))
    return [{"type": ctype, "port": port}]


def _find_name_for_ip(ip_key):
    """Find the display name for an ip_key."""
    for node in nodes:
        node_ip = node.get("ip", "")
        if node_ip == ip_key:
            return node.get("name", ip_key)
        for h in node.get("hosts", []):
            h_ip = h.get("ip", "")
            h_port = h.get("port")
            h_proto = h.get("protocol", "")
            if h_port:
                key = f"{h_ip}:{h_port}"
            elif h_proto:
                key = f"{h_ip}:{h_proto}"
            else:
                key = h_ip
            if key == ip_key:
                return f"{node.get('name', '')} → {h.get('label', h_ip)}"
    return ip_key


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _save_checkin(token, seen=True):
    checkins[token] = [time.time(), seen]
    if saved_history:
        saved_history.save_checkin(token, *checkins[token])
    return checkins[token]


def _check_checkin(check):
    """(online, what is wrong) for a job that must check in. A new one gets its full time first."""
    last = checkins.get(check.get("token"))
    if last is None:
        last = _save_checkin(check.get("token"), seen=False)
    if (time.time() - last[0]) / 60 <= (_int(check.get("minutes")) or 60):
        return True, ""
    since = datetime.fromtimestamp(last[0]).strftime("%Y-%m-%d %H:%M")
    return False, f"no check-in since {since}" if last[1] else "it never checked in"


def _check_node(node):
    """Run the web page or check-in test of one server."""
    check, name = node["check"], node.get("name") or node.get("ip", "")
    if check["type"] == "checkin":
        online, reason = _check_checkin(check)
        return {"online": online, "ms": None, "name": name, "reason": reason}
    url, wait = str(check.get("url") or ""), max(PING_TIMEOUT, 5)
    online, ms, reason = noc_checks.check_url(url, check.get("text") or "", _int(check.get("status")), wait)
    return {"online": online, "ms": ms, "name": name, "reason": reason,
            "cert_days": noc_checks.cert_days(url, wait) if online else None}


def do_scan():
    """Scan all servers and update global state."""
    global scan_running
    with scan_lock:
        if scan_running:
            return
        scan_running = True

    try:
        all_checks = []  # list of (ip_key, host, port, name, port_is_set)
        own_checks = {}  # ip_key -> server that is watched by web page or check-in

        for node in nodes:
            ip = node.get("ip", "")
            if not ip:
                continue
            name = node.get("name", ip)
            conns = _get_connections(node)
            # Did the user choose a port, or is it only our guess?
            port_is_set = bool(node.get("connections") or node.get("port") or node.get("type"))
            # Use first connection's port for primary check
            if conns:
                primary = conns[0]
                port = primary.get("port", 80)
            else:
                port = 80
            # Strip port from IP if embedded (like "192.168.1.87:8006")
            if ":" in ip and not ip.startswith("["):
                parts = ip.rsplit(":", 1)
                host = parts[0]
                try:
                    port = int(parts[1])
                    port_is_set = True
                except ValueError:
                    host = ip
            else:
                host = ip
            if noc_checks.check_type(node) in ("url", "checkin"):
                own_checks[ip] = node
            else:
                all_checks.append((ip, host, port, name, port_is_set))

            # Sub-hosts
            for h in node.get("hosts", []):
                h_ip = h.get("ip", "")
                h_label = h.get("label", h_ip)
                h_port = h.get("port")
                h_proto = h.get("protocol", "")
                if not h_ip:
                    continue
                # Build unique key
                if h_port:
                    ip_key = f"{h_ip}:{h_port}"
                    h_check_host = h_ip.split(":")[0]
                    h_check_port = int(h_port)
                elif h_proto:
                    default_port = {"http": 80, "https": 443}.get(h_proto.lower(), 80)
                    ip_key = f"{h_ip}:{default_port}"
                    h_check_host = h_ip.split(":")[0]
                    h_check_port = default_port
                else:
                    ip_key = h_ip
                    h_check_host = h_ip.split(":")[0]
                    h_check_port = 80
                all_checks.append((ip_key, h_check_host, h_check_port,
                                   f"{name} → {h_label}", bool(h_port or h_proto)))

        # Run checks in parallel threads
        results = {}
        results_lock = threading.Lock()

        def check_one(ck_ip_key, ck_host, ck_port, ck_name, ck_port_is_set):
            online, ms = check_port(ck_host, ck_port) if ck_port else (False, 0)
            if online and ms <= 1:
                # A TCP connect on the LAN is often under 1 ms; ICMP gives the real round trip
                _, ping_ms = ping_host(ck_host)
                if ping_ms > 0.1:
                    ms = ping_ms
            elif not online and not (ck_port and ck_port_is_set):
                # A port the user chose is authoritative: if it is closed the service is down,
                # even when the host still answers ping. ICMP decides only when no port is set.
                online, ms = ping_host(ck_host)
            with results_lock:
                results[ck_ip_key] = {"online": online, "ms": ms, "name": ck_name}

        threads = []
        for ip_key, host, port, name, port_is_set in all_checks:
            t = threading.Thread(target=check_one, args=(ip_key, host, port, name, port_is_set))
            t.start()
            threads.append(t)

        def check_own(ck_ip_key, ck_node):
            result = _check_node(ck_node)
            with results_lock:
                results[ck_ip_key] = result

        pages = []
        for ip_key, node in own_checks.items():
            t = threading.Thread(target=check_own, args=(ip_key, node), daemon=True)
            t.start()
            pages.append(t)

        for t in threads:
            t.join(timeout=2 * PING_TIMEOUT + 3)   # a TCP check can be followed by a ping
        give_up = time.monotonic() + 20            # together: one very slow page must not hold up the rest
        for t in pages:
            t.join(timeout=max(0, give_up - time.monotonic()))
        with results_lock:
            finished = dict(results)               # a page that answers after this is too late
        for ip_key, node in own_checks.items():
            finished.setdefault(ip_key, {"online": False, "ms": 0, "name": node.get("name") or ip_key,
                                         "reason": "no answer in time"})

        # Update global state
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        fails_needed = max(1, int(_limit("alert_after_fails", 2)))
        for ip_key, result in finished.items():
            online = result["online"]
            ms = result["ms"]
            name = result["name"]
            reason = result.get("reason", "")
            maintained = ip_key in maintenance_ips

            # Check for status changes (not during maintenance)
            prev = prev_statuses.get(ip_key)
            if prev is not None and prev != online and not maintained:
                if online:
                    log_event(f"🟢 {name} ({ip_key}) came ONLINE" + (f" ({ms}ms)" if ms is not None else ""), "OK")
                else:
                    log_event(f"🔴 {name} ({ip_key}) went OFFLINE" + (f": {reason}" if reason else ""), "ERROR")

            # Messages: after enough failed checks in a row, and "back online" only for a reported outage
            if online:
                down_since.pop(ip_key, None)
                if ip_key in down_alerted:
                    down_alerted.discard(ip_key)
                    if sms_config.get("alert_online") and not maintained:
                        send_sms_for_ip(ip_key, name, online=True, ms=ms)
            else:
                outage = down_since.setdefault(ip_key, [time.time(), 0])
                outage[1] += 1
                if prev is None:
                    down_alerted.add(ip_key)       # already down when the NOC started: no message about that
                elif outage[1] >= fails_needed and ip_key not in down_alerted and not maintained:
                    down_alerted.add(ip_key)
                    if sms_config.get("alert_offline"):
                        send_sms_for_ip(ip_key, name, online=False, reason=reason)

            prev_statuses[ip_key] = online
            node_statuses[ip_key] = {
                "online": online, "ms": ms, "last_check": now_str, "reason": reason,
                "cert_days": result.get("cert_days"),
            }

            # Ping history for sparkline (a job that checks in has no response time)
            if ms is not None:
                if ip_key not in ping_history:
                    ping_history[ip_key] = deque(maxlen=HISTORY_SIZE)
                ping_history[ip_key].append(ms if online else -1)

            # Uptime tracking
            if ip_key not in uptime_data:
                uptime_data[ip_key] = {"up": 0, "total": 0}
            uptime_data[ip_key]["total"] += 1
            if online:
                uptime_data[ip_key]["up"] += 1

        # Write backwards-compatible JSON for PHP NOC page
        _write_status_json(finished, now_str)

        # Timed maintenance windows that are over ("until turned off" ones have no end)
        expired = [ip for ip, timer in list(maintenance_timers.items())
                   if timer.get("end") is not None and time.time() > timer["end"]]
        for ip in expired:
            _clear_maintenance(ip)
            log_event(f"🔧 Maintenance window ended for {_find_name_for_ip(ip)} ({ip})", "INFO")
        if expired:
            _save_maintenance()
        try:
            _maintenance_reminders()
        except Exception as e:                       # a failed message must not stop the scanner
            log_event(f"Maintenance reminder failed: {e}", "ERROR")

        # Refresh inline service stats in background (non-blocking)
        threading.Thread(target=fetch_all_service_stats, daemon=True).start()

    except Exception as e:
        log_event(f"Scan error: {e}", "ERROR")
    finally:
        with scan_lock:
            scan_running = False


def _all_disks():
    """Every disk volume the collectors report, fullest first."""
    names = {n.get("ip", ""): n.get("name") or n.get("ip", "") for n in nodes}
    disks = []
    for ip, info in list(service_info.items()):
        if not info or "error" in info:
            continue
        host = names.get(ip, ip)
        for v in (info.get("volumes") or []):
            if not isinstance(v, dict) or not isinstance(v.get("used_pct"), (int, float)):
                continue
            label = str(v.get("label", "")).strip()
            disks.append({
                "name": f"{host} · {label}" if label else host,
                "ip": ip,
                "used_pct": v["used_pct"],
                "total_gb": v.get("total_gb"),
                "free_gb": v.get("free_gb"),
            })
    disks.sort(key=lambda d: d["used_pct"], reverse=True)
    return disks


def _limit(key, default):
    """A number from the App Settings (0 = off)."""
    try:
        return float(_cfg.get(key, default))
    except (TypeError, ValueError):
        return float(default)


def _watched_levels():
    """{problem id: level} for every disk, CPU and RAM number of servers that are up.

    Servers that are down or in maintenance are left out: their numbers are old."""
    levels = {}

    def current(ip):
        return ip not in maintenance_ips and node_statuses.get(ip, {}).get("online", True)

    for d in _all_disks():
        if current(d["ip"]):
            levels[f"disk:{d['name']}"] = {"kind": "disk", "ip": d["ip"], "name": d["name"],
                                           "value": d["used_pct"], "free_gb": d["free_gb"]}
    for node in list(nodes):
        ip = node.get("ip", "")
        info = service_info.get(ip) or {}
        if "error" in info or not current(ip):
            continue
        for metric in ("cpu", "ram"):
            value = info.get(metric + "_pct")
            if isinstance(value, (int, float)):
                levels[f"load:{metric}:{ip}"] = {"kind": "load", "ip": ip, "name": node.get("name") or ip,
                                                 "metric": metric.upper(), "value": value}
        days = node_statuses.get(ip, {}).get("cert_days")
        if days is not None and current(ip):
            levels[f"cert:{ip}"] = {"kind": "cert", "ip": ip, "name": node.get("name") or ip, "value": days}
    return levels


def _track_load(levels, now):
    """Remember since when each server has been busy. It must drop 5 points below the limit to count as calm."""
    limit = _limit("load_alert_pct", 90)
    for key, level in levels.items():
        if level["kind"] != "load":
            continue
        if limit > 0 and level["value"] >= limit:
            busy_since.setdefault(key, now)
        elif limit <= 0 or level["value"] < limit - 5:
            busy_since.pop(key, None)


def _level_problems():
    """Disks over the limit, servers that have been busy for long enough, certificates that end soon."""
    disk_limit, now = _limit("disk_alert_pct", 90), time.time()
    wait, cert_limit = _limit("load_alert_minutes", 10), _limit("cert_alert_days", 14)
    found = []
    for key, level in _watched_levels().items():
        base = {"id": key, "kind": level["kind"], "ip": level["ip"], "name": level["name"], "confirmed": True}
        if level["kind"] == "disk":
            if disk_limit > 0 and level["value"] >= disk_limit:
                found.append({**base, "used_pct": level["value"], "free_gb": level["free_gb"]})
        elif level["kind"] == "cert":
            if 0 < cert_limit and level["value"] <= cert_limit:
                found.append({**base, "days": level["value"]})
        elif key in busy_since and now - busy_since[key] >= wait * 60:
            found.append({**base, "metric": level["metric"], "value": level["value"],
                          "minutes": int((now - busy_since[key]) / 60)})
    return found


def _problem_text(p):
    if p["kind"] == "disk":
        free = f", {p['free_gb']} GB left" if p.get("free_gb") is not None else ""
        return f"{p['name']} is {p['used_pct']}% full{free}"
    if p["kind"] == "cert":
        return f"{p['name']}: the certificate " + (
            "has expired" if p["days"] < 0 else f"ends in {p['days']} day{'' if p['days'] == 1 else 's'}")
    return f"{p['name']}: {p['metric']} at {p['value']}% for {p['minutes']} min"


def check_level_alerts():
    """Message once when a disk gets too full, a server stays busy or a certificate is about to end,
    and once when that is over."""
    with level_alert_lock:
        levels = _watched_levels()
        _track_load(levels, time.time())
        limits = {"disk": _limit("disk_alert_pct", 90), "load": _limit("load_alert_pct", 90),
                  "cert": _limit("cert_alert_days", 14)}
        wanted = {kind: sms_config.get(f"alert_{kind}", True) for kind in limits}
        before = dict(level_alerted)

        new = [p for p in _level_problems() if wanted[p["kind"]] and p["id"] not in level_alerted]
        for p in new:
            level_alerted[p["id"]] = p["name"]
        over = []
        for key in list(level_alerted):
            kind = key.split(":", 1)[0]
            if limits.get(kind, 0) <= 0 or not wanted.get(kind):
                del level_alerted[key]                          # switched off: forget it without a message
            elif kind == "cert":
                if key in levels and levels[key]["value"] > limits[kind]:
                    del level_alerted[key]
                    over.append(f"{levels[key]['name']}: the certificate is good for {levels[key]['value']} days again")
            elif key in levels and levels[key]["value"] < limits[kind] - (2 if kind == "disk" else 5):
                del level_alerted[key]
                level = levels[key]
                what = "disk" if kind == "disk" else level["metric"]
                over.append(f"{level['name']}: {what} back to {level['value']}%")
        if level_alerted != before and saved_history:
            saved_history.save_alerted(level_alerted)

    for items, good in ((new, False), (over, True)):
        if not items:
            continue
        kinds = {p["kind"] for p in new}
        titles = {"disk": "low disk space", "load": "high load", "cert": "certificate ends soon"}
        subject = "NOC: back to normal" if good else (
            "NOC: " + " and ".join(title for kind, title in titles.items() if kind in kinds))
        lines = items if good else [_problem_text(p) for p in items]
        for line in lines:
            log_event(("🟢 " if good else "🟠 ") + line, "OK" if good else "WARN")
        body = "\n".join(lines)
        send_alert(subject, body, online=good)


def _current_problems():
    """What needs attention right now: servers that are down, then full disks and busy servers.

    A server that has not been checked yet is not a problem. "confirmed" means it failed
    two checks in a row, so one lost packet does not raise a pop-up."""
    problems = []
    for node in nodes:
        ip = node.get("ip", "")
        status = node_statuses.get(ip)
        if status is None or status.get("online") or ip in maintenance_ips:
            continue
        since, fails = down_since.get(ip, (None, 2))
        problems.append({
            "id": f"down:{ip}",
            "kind": "down",
            "ip": ip,
            "name": node.get("name") or ip,
            "group": node.get("group") or "Ungrouped",
            "since": datetime.fromtimestamp(since).strftime("%Y-%m-%d %H:%M") if since else "",
            "minutes": int((time.time() - since) / 60) if since else None,
            "reason": status.get("reason", ""),
            "confirmed": fails >= 2,
        })
    problems += _level_problems()
    return problems


def _compute_overview():
    """Counts and response-time stats computed from the current global state."""
    online = offline = maint = 0
    online_ms = []
    for node in nodes:
        ip = node.get("ip", "")
        if ip in maintenance_ips:
            maint += 1
            continue
        status = node_statuses.get(ip, {})
        if status.get("online"):
            online += 1
            if isinstance(status.get("ms"), (int, float)):
                online_ms.append(status["ms"])
        else:
            offline += 1
    total = len(nodes)
    health = "good" if offline == 0 else ("warn" if online > 0 else "bad")

    # Averages and totals over every server that reports numbers
    cpu_vals, ram_vals = [], []
    plex_streams, dl_count, dl_mb = 0, 0, 0.0
    for info in list(service_info.values()):
        if not info or "error" in info:
            continue
        if isinstance(info.get("cpu_pct"), (int, float)):
            cpu_vals.append(info["cpu_pct"])
        if isinstance(info.get("ram_pct"), (int, float)):
            ram_vals.append(info["ram_pct"])
        if info.get("type") == "plex":
            plex_streams += int(info.get("streams", 0) or 0)
        if info.get("type") == "sabnzbd":
            dl_count += int(info.get("queue_count", 0) or 0)
            dl_mb    += float(info.get("queue_mb", 0) or 0)

    return {
        "online": online, "offline": offline, "maintenance": maint, "total": total,
        "health": health,
        "avg_ms": round(sum(online_ms) / len(online_ms), 1) if online_ms else None,
        "metrics": {
            "cpu_avg":      round(sum(cpu_vals) / len(cpu_vals)) if cpu_vals else None,
            "ram_avg":      round(sum(ram_vals) / len(ram_vals)) if ram_vals else None,
            "host_count":   len(cpu_vals),
            "plex_streams": plex_streams,
            "dl_count":     dl_count,
            "dl_mb":        round(dl_mb, 1),
        },
    }


def _record_history():
    """Save this scan for the Overview graphs, the uptime numbers and the outage lists."""
    if not saved_history:
        return
    checked = {ip: st.get("online") for ip, st in list(node_statuses.items()) if ip not in maintenance_ips}
    down = {n["ip"]: n.get("name") or n["ip"] for n in list(nodes)
            if n.get("ip") in checked and not checked[n["ip"]]}
    load = _compute_overview()["metrics"]
    saved_history.record(checked, down, load["cpu_avg"], load["ram_avg"])
    uptime_data.update(saved_history.uptime())      # the saved numbers cover the last 30 days


def _start_history():
    """Open the saved history and pick up where the last run stopped."""
    global saved_history
    saved_history = History(HISTORY_FILE, log_event)
    uptime_data.update(saved_history.uptime())
    level_alerted.update(saved_history.alerted())
    checkins.update(saved_history.checkins())
    for ip, start in saved_history.open_outages().items():
        down_since[ip] = [start, 1]                 # still down since then, if the first check fails too


def _write_status_json(results, timestamp):
    """Write status JSON compatible with the PHP NOC page scanner."""
    servers = []
    for node in nodes:
        ip = node.get("ip", "")
        if not ip:
            continue
        status = results.get(ip, {})
        conns = _get_connections(node)
        primary_type = conns[0].get("type", "TCP") if conns else "TCP"
        primary_port = conns[0].get("port", 80) if conns else 80
        manage_url = node.get("manage_url", "")
        tags = node.get("tags", [])
        icon = tags[0] if tags else "server"
        servers.append({
            "name": node.get("name", ip),
            "ip": ip,
            "port": primary_port,
            "type": primary_type,
            "manage_url": manage_url,
            "icon": icon,
            "online": status.get("online", False),
            "response_time": status.get("ms") or 0,
        })
    data = {"timestamp": timestamp, "servers": servers}
    try:
        tmp = STATUS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, STATUS_FILE)
    except Exception:
        pass


def scan_loop():
    """Background scanner thread."""
    log_event(f"Scanner started — monitoring {len(nodes)} nodes every {SCAN_INTERVAL}s", "INFO")
    while True:
        do_scan()
        time.sleep(SCAN_INTERVAL)


# ─── Synology DSM API ───────────────────────────────────────────────────────

def synology_login(base_url, username, password):
    params = {
        "api": "SYNO.API.Auth", "version": "6", "method": "login",
        "account": username, "passwd": password, "format": "sid",
    }
    url = f"{base_url}/webapi/auth.cgi?{urllib.parse.urlencode(params)}"
    try:
        resp = urllib.request.urlopen(urllib.request.Request(url), timeout=15, context=_ssl_ctx)
        data = json.loads(resp.read().decode("utf-8"))
        if data.get("success"):
            return data["data"]["sid"]
    except Exception:
        pass
    return None


def synology_logout(base_url, sid):
    try:
        params = {"api": "SYNO.API.Auth", "version": "6", "method": "logout", "_sid": sid}
        url = f"{base_url}/webapi/auth.cgi?{urllib.parse.urlencode(params)}"
        urllib.request.urlopen(urllib.request.Request(url), timeout=5, context=_ssl_ctx)
    except Exception:
        pass


def synology_api_call(base_url, api, version, method, sid=None, extra_params=None):
    params = {"api": api, "version": str(version), "method": method}
    if sid:
        params["_sid"] = sid
    if extra_params:
        params.update(extra_params)
    url = f"{base_url}/webapi/entry.cgi?{urllib.parse.urlencode(params)}"
    resp = urllib.request.urlopen(urllib.request.Request(url), timeout=15, context=_ssl_ctx)
    return json.loads(resp.read().decode("utf-8"))


def _detect_synology_url(node):
    ip = node.get("ip", "")
    if not ip:
        return None
    for conn in _get_connections(node):
        port = conn.get("port", 0)
        if port == 5001:
            return f"https://{ip}:{port}"
        if port == 5000:
            return f"http://{ip}:{port}"
    manage_url = node.get("manage_url", "")
    if manage_url and (":5000" in manage_url or ":5001" in manage_url):
        return manage_url.rstrip("/")
    return None


def _get_node_creds(node):
    for share in node.get("shares", []):
        user = share.get("user")
        pwd = share.get("pass", "")
        if user:
            return user, pwd
    return None, None


def get_synology_info(node):
    """Get Synology system info. Returns dict with cpu, ram, storage."""
    base_url = _detect_synology_url(node)
    if not base_url:
        return None
    user, pwd = _get_node_creds(node)
    if not user:
        return {"error": "No credentials found in shares"}
    sid = synology_login(base_url, user, pwd)
    if not sid:
        return {"error": "Login failed"}
    try:
        info = {"type": "synology"}
        # Uptime
        try:
            data = synology_api_call(base_url, "SYNO.Core.System", 3, "info", sid=sid)
            if data.get("success"):
                uptime_sec = data.get("data", {}).get("uptime", 0)
                if uptime_sec:
                    info["uptime_days"] = round(uptime_sec / 86400, 1)
        except Exception:
            pass
        # System utilization
        try:
            data = synology_api_call(base_url, "SYNO.Core.System.Utilization", 1, "get", sid=sid)
            if data.get("success"):
                cpu_data = data.get("data", {}).get("cpu", {})
                mem_data = data.get("data", {}).get("memory", {})
                if cpu_data:
                    info["cpu_pct"] = cpu_data.get("user_load", 0) + cpu_data.get("system_load", 0)
                if mem_data:
                    total_kb = mem_data.get("memory_size", 0)
                    avail_kb = mem_data.get("avail_real", 0)
                    if total_kb > 0:
                        used_kb = total_kb - avail_kb
                        info["ram_pct"] = round((used_kb / total_kb) * 100, 1)
                        info["ram_total_gb"] = round(total_kb / 1048576, 1)
                        info["ram_used_gb"] = round(used_kb / 1048576, 1)
                        info["ram_free_gb"] = round(avail_kb / 1048576, 1)
        except Exception:
            pass
        # Storage
        try:
            data = synology_api_call(base_url, "SYNO.Storage.CGI.Storage", 1, "load_info", sid=sid)
            if data.get("success"):
                storage_data = data.get("data", {})
                volumes = []
                for vol in storage_data.get("volumes", []):
                    vol_path = vol.get("deploy_path", vol.get("id", "?"))
                    total = int(vol.get("size", {}).get("total", "0"))
                    used = int(vol.get("size", {}).get("used", "0"))
                    if total > 0:
                        volumes.append({
                            "label": vol_path,
                            "used_pct": round((used / total) * 100, 1),
                            "total_gb": round(total / (1024**3), 1),
                            "free_gb": round((total - used) / (1024**3), 1),
                        })
                disks = []
                for disk in storage_data.get("disks", []):
                    disks.append({
                        "name": disk.get("name", "?"),
                        "model": disk.get("model", "Unknown"),
                        "size_gb": round(int(disk.get("size_total", 0)) / (1024**3), 1),
                        "temp": disk.get("temp", "N/A"),
                        "status": disk.get("status", "unknown"),
                    })
                info["volumes"] = volumes
                info["disks"] = disks
        except Exception:
            pass
        return info
    finally:
        synology_logout(base_url, sid)


# ─── ZimaOS / CasaOS API ────────────────────────────────────────────────────

def _detect_zimaos_url(node):
    ip = node.get("ip", "")
    if not ip:
        return None
    name = node.get("name", "").lower()
    tags = [t.lower() for t in node.get("tags", [])]
    if any(kw in name for kw in ("zima", "casa")):
        return f"http://{ip}"
    if any(kw in t for t in tags for kw in ("zima", "casa")):
        return f"http://{ip}"
    return None


def zimaos_login(base_url, username, password):
    endpoints = ["/v1/users/login", "/v2/users/login"]
    for ep in endpoints:
        url = f"{base_url}{ep}"
        if "/v1/" in ep:
            payload = urllib.parse.urlencode({"username": username, "password": password}).encode()
            content_type = "application/x-www-form-urlencoded"
        else:
            payload = json.dumps({"username": username, "password": password}).encode()
            content_type = "application/json"
        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("Content-Type", content_type)
        try:
            resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
            data = json.loads(resp.read().decode("utf-8"))
            token = data.get("data", {}).get("token")
            if data.get("success") == 200 or token:
                return token
        except Exception:
            pass
    return None


def get_zimaos_info(node):
    """Get ZimaOS / CasaOS system info — CPU, RAM, uptime, and disk volumes."""
    base_url = _detect_zimaos_url(node)
    if not base_url:
        return None
    user, pwd = _get_node_creds(node)
    if not user:
        return {"error": "No credentials found"}
    token = zimaos_login(base_url, user, pwd)
    if not token:
        return {"error": "Login failed"}
    try:
        info = {"type": "zimaos"}

        def zima_get(path):
            req = urllib.request.Request(f"{base_url}{path}")
            req.add_header("Authorization", f"Bearer {token}")
            resp = urllib.request.urlopen(req, timeout=15, context=_ssl_ctx)
            return json.loads(resp.read().decode("utf-8"))

        # CPU, RAM, uptime — try CasaOS v1 then v2 system usage endpoint
        for usage_path in ("/v1/sys/usage", "/v2/sys/usage", "/v1/system/usage"):
            try:
                data = zima_get(usage_path)
                d = data.get("data", data)

                # Uptime (seconds)
                uptime_sec = d.get("uptime", 0)
                if uptime_sec:
                    info["uptime_days"] = round(int(uptime_sec) / 86400, 1)

                # CPU — array of per-core percentages or a single float
                cpu = d.get("cpu", None)
                if isinstance(cpu, list) and cpu:
                    info["cpu_pct"] = round(sum(cpu) / len(cpu), 1)
                elif isinstance(cpu, (int, float)):
                    info["cpu_pct"] = round(float(cpu), 1)

                # Memory
                mem = d.get("memory", d.get("mem", {}))
                if mem:
                    total = mem.get("total", 0)
                    used = mem.get("used", 0)
                    used_pct = mem.get("usedPercent", mem.get("used_percent", 0))
                    if used_pct:
                        info["ram_pct"] = round(float(used_pct), 1)
                    elif total > 0 and used > 0:
                        info["ram_pct"] = round((used / total) * 100, 1)
                    if total:
                        info["ram_total_gb"] = round(total / (1024 ** 3), 1)
                    if used:
                        info["ram_used_gb"] = round(used / (1024 ** 3), 1)
                        info["ram_free_gb"] = round((total - used) / (1024 ** 3), 1)

                if "cpu_pct" in info or "ram_pct" in info:
                    break
            except Exception:
                continue

        # Disk volumes
        try:
            data = zima_get("/v1/disks")
            volumes = []
            for disk in data.get("data", []):
                for child in disk.get("children", []):
                    mount = child.get("mount_point", "")
                    csize = child.get("size", 0)
                    avail = child.get("avail", 0)
                    if csize > 0 and mount:
                        volumes.append({
                            "label": mount,
                            "used_pct": round(((csize - avail) / csize) * 100, 1),
                            "total_gb": round(csize / (1024 ** 3), 1),
                            "free_gb": round(avail / (1024 ** 3), 1),
                        })
            if volumes:
                info["volumes"] = volumes
        except Exception:
            pass

        return info
    except Exception as e:
        return {"error": str(e)}


# ─── Plex API ───────────────────────────────────────────────────────────────

def get_plex_info(node):
    """Get Plex activity and library stats via the X-Plex-Token."""
    ip = node.get("ip", "")
    token = node.get("api_key", "")
    if not token:
        return {"error": "No API token configured"}
    host = ip.split(":")[0] if ":" in ip else ip
    base_url = f"http://{host}:32400"
    try:
        info = {"type": "plex"}

        def plex_get(path):
            req = urllib.request.Request(f"{base_url}{path}?X-Plex-Token={token}")
            req.add_header("Accept", "application/json")
            resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
            return json.loads(resp.read().decode("utf-8"))

        sessions = plex_get("/status/sessions")
        info["streams"] = sessions.get("MediaContainer", {}).get("size", 0)

        libraries = plex_get("/library/sections")
        for sec in libraries.get("MediaContainer", {}).get("Directory", []):
            sec_type = sec.get("type", "")
            sec_key = sec.get("key", "")
            try:
                if sec_type == "artist":
                    # type=9 returns albums in Plex music libraries
                    req = urllib.request.Request(
                        f"{base_url}/library/sections/{sec_key}/all"
                        f"?X-Plex-Token={token}&type=9"
                        f"&X-Plex-Container-Size=0&X-Plex-Container-Start=0"
                    )
                    req.add_header("Accept", "application/json")
                    resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
                    d = json.loads(resp.read().decode("utf-8"))
                    info["albums"] = info.get("albums", 0) + d.get("MediaContainer", {}).get("totalSize", 0)
                else:
                    req = urllib.request.Request(
                        f"{base_url}/library/sections/{sec_key}/all"
                        f"?X-Plex-Token={token}"
                        f"&X-Plex-Container-Size=0&X-Plex-Container-Start=0"
                    )
                    req.add_header("Accept", "application/json")
                    resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
                    d = json.loads(resp.read().decode("utf-8"))
                    count = d.get("MediaContainer", {}).get("totalSize", 0)
                    if sec_type == "movie":
                        info["movies"] = info.get("movies", 0) + count
                    elif sec_type == "show":
                        info["tv_shows"] = info.get("tv_shows", 0) + count
            except Exception:
                pass

        return info
    except Exception as e:
        return {"error": str(e)}


# ─── *arr API (Sonarr / Radarr / Lidarr) ────────────────────────────────────

def _arr_get(base_url, endpoint, api_key, api_ver="v3"):
    req = urllib.request.Request(f"{base_url}/api/{api_ver}/{endpoint}")
    req.add_header("X-Api-Key", api_key)
    resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
    return json.loads(resp.read().decode("utf-8"))


def _arr_base_url(node, default_port):
    ip = node.get("ip", "")
    if ":" in ip and not ip.startswith("["):
        host, port = ip.rsplit(":", 1)
    else:
        host, port = ip, str(default_port)
    return f"http://{host}:{port}"


def get_sonarr_info(node):
    """Get Sonarr series and queue stats."""
    api_key = node.get("api_key", "")
    if not api_key:
        return {"error": "No API key configured"}
    base_url = _arr_base_url(node, 8989)
    try:
        info = {"type": "sonarr"}
        series = _arr_get(base_url, "series", api_key)
        info["series_count"] = len(series)
        queue = _arr_get(base_url, "queue", api_key)
        info["queue_count"] = queue.get("totalRecords", 0)
        try:
            wanted = _arr_get(base_url, "wanted/missing?pageSize=0", api_key)
            info["wanted"] = wanted.get("totalRecords", 0)
        except Exception:
            info["wanted"] = 0
        return info
    except Exception as e:
        return {"error": str(e)}


def get_radarr_info(node):
    """Get Radarr movie and queue stats."""
    api_key = node.get("api_key", "")
    if not api_key:
        return {"error": "No API key configured"}
    base_url = _arr_base_url(node, 7878)
    try:
        info = {"type": "radarr"}
        movies = _arr_get(base_url, "movie", api_key)
        info["movie_count"] = len(movies)
        monitored = sum(1 for m in movies if m.get("monitored"))
        downloaded = sum(1 for m in movies if m.get("hasFile"))
        info["wanted"] = max(0, monitored - downloaded)
        info["missing"] = max(0, info["movie_count"] - downloaded)
        info["downloaded"] = downloaded
        queue = _arr_get(base_url, "queue", api_key)
        info["queue_count"] = queue.get("totalRecords", 0)
        return info
    except Exception as e:
        return {"error": str(e)}


def get_lidarr_info(node):
    """Get Lidarr artist and queue stats. Lidarr uses /api/v1/ not /api/v3/."""
    api_key = node.get("api_key", "")
    if not api_key:
        return {"error": "No API key configured"}
    base_url = _arr_base_url(node, 8686)
    try:
        info = {"type": "lidarr"}
        artists = _arr_get(base_url, "artist", api_key, api_ver="v1")
        info["artist_count"] = len(artists)
        queue = _arr_get(base_url, "queue", api_key, api_ver="v1")
        info["queue_count"] = queue.get("totalRecords", 0)
        try:
            wanted = _arr_get(base_url, "wanted/missing?pageSize=0", api_key, api_ver="v1")
            info["wanted"] = wanted.get("totalRecords", 0)
        except Exception:
            info["wanted"] = 0
        return info
    except Exception as e:
        return {"error": str(e)}


# ─── SABnzbd API ─────────────────────────────────────────────────────────────

def get_sabnzbd_info(node):
    """Get SABnzbd queue and speed info."""
    ip = node.get("ip", "")
    api_key = node.get("api_key", "")
    if not api_key:
        return {"error": "No API key configured"}
    if ":" in ip and not ip.startswith("["):
        host, port = ip.rsplit(":", 1)
    else:
        host, port = ip, "8080"
    base_url = f"http://{host}:{port}"
    try:
        url = f"{base_url}/api?mode=queue&output=json&apikey={api_key}"
        resp = urllib.request.urlopen(urllib.request.Request(url), timeout=10, context=_ssl_ctx)
        data = json.loads(resp.read().decode("utf-8"))
        q = data.get("queue", {})
        return {
            "type": "sabnzbd",
            "status": q.get("status", "Unknown"),
            "speed": q.get("speed", "0"),
            "queue_count": int(q.get("noofslots", 0)),
            "queue_mb": round(float(q.get("mbleft", 0) or 0), 1),
            "eta": q.get("eta", "N/A"),
        }
    except Exception as e:
        return {"error": str(e)}


# ─── Immich API ──────────────────────────────────────────────────────────────

def get_immich_info(node):
    """Get Immich photo/video counts, storage usage, and user count."""
    ip = node.get("ip", "")
    api_key = node.get("api_key", "")
    if not api_key:
        return {"error": "No API key configured"}
    if ":" in ip and not ip.startswith("["):
        host, port = ip.rsplit(":", 1)
    else:
        host, port = ip, "2283"
    base_url = f"http://{host}:{port}"
    try:
        def immich_get(path):
            req = urllib.request.Request(f"{base_url}{path}")
            req.add_header("x-api-key", api_key)
            resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
            return json.loads(resp.read().decode("utf-8"))

        # Try v2 endpoint first, fall back to v1
        try:
            data = immich_get("/api/server/statistics")
        except Exception:
            data = immich_get("/api/server-info/statistics")

        usage_bytes = data.get("usage", 0)
        info = {
            "type": "immich",
            "photos": data.get("photos", 0),
            "videos": data.get("videos", 0),
            "usage_bytes": usage_bytes,
            "usage_gb": round(usage_bytes / (1024 ** 3), 1),
        }
        # User count from usageByUser list or a separate endpoint
        by_user = data.get("usageByUser", [])
        if by_user:
            info["users"] = len(by_user)
        else:
            try:
                users = immich_get("/api/user")
                info["users"] = len(users) if isinstance(users, list) else 0
            except Exception:
                info["users"] = 0
        return info
    except Exception as e:
        return {"error": str(e)}


# ─── NOC Agent (Windows / Linux PC system info) ──────────────────────────────

def _agent_base_url(node):
    """Return the base URL for the noc_agent running on this node."""
    ip = node.get("ip", "")
    host = ip.split(":")[0] if ":" in ip and not ip.startswith("[") else ip
    # Look for a custom port in connections; default 9182
    port = 9182
    for c in node.get("connections", []):
        if str(c.get("port", "")) not in ("", "0"):
            port = int(c["port"])
            break
    # Allow manage_url override
    mu = node.get("manage_url", "")
    if mu and ("9182" in mu or "noc-agent" in mu.lower()):
        return mu.rstrip("/")
    return f"http://{host}:{port}"


def get_noc_agent_info(node):
    """Query a NOC Agent and return its system info dict."""
    api_key = node.get("api_key", "")
    if not api_key:
        return {"error": "No API key configured — copy the key printed by noc_agent.py"}
    base = _agent_base_url(node)
    try:
        url = f"{base}/info?key={urllib.parse.quote(api_key)}"
        req = urllib.request.Request(url)
        req.add_header("Accept", "application/json")
        resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
        data = json.loads(resp.read().decode("utf-8"))
        data["type"] = "noc-agent"   # ensure type field is set
        return data
    except Exception as e:
        return {"error": str(e)}


# ─── Glances (nicolargo/glances REST API v4) ────────────────────────────────

_RAW_DISK_RE = re.compile(r'^(sd[a-z]|hd[a-z]|xvd[a-z]|vd[a-z]|nvme\d+n\d+|mmcblk\d+|PhysicalDrive\d+)$')

def _ip_setting(name):
    """A {ip: value} table from noc_settings.json, or {} when it is missing or malformed."""
    table = _cfg.get(name)
    return table if isinstance(table, dict) else {}


# Glances' diskio plugin (where physical disk names come from) reports I/O activity only, never
# capacity, and a RAID/SHR member disk's own size is not in any API. It never changes, so it can
# be written down once in noc_settings.json (size in GB, from /sys/block/<dev>/size on the host):
#   "disk_capacity_gb": {"192.168.1.10": {"sda": 4000.8, "sdb": 4000.8}}


def _glances_base_url(node):
    """Return the base URL for the Glances agent running on this node."""
    ip = node.get("ip", "")
    host = ip.split(":")[0] if ":" in ip and not ip.startswith("[") else ip
    return f"http://{host}:61208"


def get_glances_info(node):
    """Query a Glances agent's combined /api/4/all endpoint and normalize it."""
    base = _glances_base_url(node)
    try:
        req = urllib.request.Request(f"{base}/api/4/all")
        req.add_header("Accept", "application/json")
        resp = urllib.request.urlopen(req, timeout=8)
        d = json.loads(resp.read().decode("utf-8"))

        cpu = d.get("cpu") or {}
        mem = d.get("mem") or {}
        load = d.get("load") or {}
        proccount = d.get("processcount") or {}
        system = d.get("system") or {}

        # Docker/Glances often bind-mounts the same underlying disk at several
        # paths (e.g. /DATA, /etc/hostname, /etc/resolv.conf all showing the
        # same size+used). Dedupe by (size, used) and keep the most readable
        # mount label — never one of the leaked /etc/* passthrough paths.
        by_disk = {}
        for fsx in d.get("fs") or []:
            mnt = fsx.get("mnt_point", "/")
            size = fsx.get("size", 0) or 0
            used = fsx.get("used", 0) or 0
            if not size:
                continue
            key = (size, used)
            candidate = {
                "label": mnt,
                "fstype": fsx.get("fs_type", ""),
                "used_pct": round(fsx.get("percent", 0) or 0, 1),
                "used_gb": round(used / (1024 ** 3), 1),
                "total_gb": round(size / (1024 ** 3), 1),
                "free_gb": round((size - used) / (1024 ** 3), 1),
            }
            existing = by_disk.get(key)
            is_leaked = mnt.startswith("/etc/")
            if existing is None or (existing["label"].startswith("/etc/") and not is_leaked) \
                    or (is_leaked == existing["label"].startswith("/etc/") and len(mnt) < len(existing["label"])):
                by_disk[key] = candidate
        volumes = sorted(by_disk.values(), key=lambda v: -v["total_gb"])

        # Synology (and similar) NASes pool all bays into one RAID/SHR volume,
        # so the "fs" list above only ever shows one logical mount no matter
        # how many physical drives are installed. The diskio plugin sees the
        # raw block devices instead — use it to surface real per-drive counts
        # and activity even though it can't report capacity/health.
        host_ip = node.get("ip", "").split(":")[0]
        known_sizes = _ip_setting("disk_capacity_gb").get(host_ip) or {}
        physical_disks = []
        for io in d.get("diskio") or []:
            name = io.get("disk_name", "")
            if _RAW_DISK_RE.match(name):
                physical_disks.append({
                    "name": name,
                    "size_gb": known_sizes.get(name),
                    "read_bps": io.get("read_bytes_rate_per_sec", 0) or 0,
                    "write_bps": io.get("write_bytes_rate_per_sec", 0) or 0,
                    "read_gb": round((io.get("read_bytes_gauge", 0) or 0) / (1024 ** 3), 2),
                    "write_gb": round((io.get("write_bytes_gauge", 0) or 0) / (1024 ** 3), 2),
                })
        physical_disks.sort(key=lambda x: x["name"])

        net_rx = net_tx = 0.0
        net_ifaces = []
        for n in d.get("network") or []:
            if n.get("interface_name") == "lo":
                continue
            rx = n.get("bytes_recv_rate_per_sec", 0) or 0
            tx = n.get("bytes_sent_rate_per_sec", 0) or 0
            net_rx += rx
            net_tx += tx
            net_ifaces.append({"name": n.get("interface_name", "?"), "rx_bps": rx, "tx_bps": tx})

        containers = []
        for c in d.get("containers") or []:
            img = c.get("image")
            containers.append({
                "name": c.get("name", "?"),
                "status": c.get("status", "?"),
                "cpu_pct": round(c.get("cpu_percent") or 0, 1),
                "mem_mb": round((c.get("memory_usage") or 0) / (1024 ** 2), 1),
                "image": img[0] if isinstance(img, list) and img else (img or "?"),
            })

        top_processes = []
        for p in (d.get("processlist") or [])[:10]:
            top_processes.append({
                "pid": p.get("pid"),
                "name": p.get("name", "?"),
                "cpu_pct": round(p.get("cpu_percent", 0) or 0, 1),
                "mem_pct": round(p.get("memory_percent", 0) or 0, 1),
                "mem_mb": round((p.get("memory_info", {}) or {}).get("rss", 0) / (1024 ** 2), 1),
                "user": p.get("username", ""),
            })

        return {
            "type": "glances",
            "cpu_pct": round(cpu.get("total", 0) or 0, 1),
            "cpu_cores": cpu.get("cpucore"),
            "ram_pct": round(mem.get("percent", 0) or 0, 1),
            "ram_used_gb": round(mem.get("used", 0) / (1024 ** 3), 1) if mem.get("used") else None,
            "ram_total_gb": round(mem.get("total", 0) / (1024 ** 3), 1) if mem.get("total") else None,
            "uptime_str": d.get("uptime", "?"),
            "hostname": system.get("hostname", ""),
            "os_name": system.get("linux_distro") or system.get("os_name", ""),
            "load_avg": [load.get("min1"), load.get("min5"), load.get("min15")] if load else None,
            "proc_count": proccount.get("total"),
            "volumes": volumes,
            "physical_disks": physical_disks,
            "net_ifaces": net_ifaces,
            "net_rx_bps": round(net_rx),
            "net_tx_bps": round(net_tx),
            "containers": containers,
            # Glances reports a container's Docker healthcheck state ("healthy"/
            # "starting") instead of "running" whenever one is configured, so
            # count both — otherwise hosts using healthchecks undercount badly.
            "containers_running": sum(1 for c in containers if c["status"] in ("running", "healthy", "starting")),
            "top_processes": top_processes,
        }
    except Exception as e:
        return {"error": str(e)}


# ─── Share Usage (SSH + du, background-cached) ──────────────────────────────
# Per-share disk usage isn't available anywhere fast: Glances' diskio plugin
# has no capacity/usage data at all, and DSM's own API only tracks it live
# for shares with a quota assigned. A real `du` scan is the only accurate
# source, but it can take a minute on a small NAS, far too slow to run on
# every ~30s poll. So this runs on its own long interval in the
# background and caches the result; the dashboard shows the last scan plus
# its age rather than blocking on a live one.

# Off by default. Turn it on per host in noc_settings.json with the folder to measure:
#   "share_scan_hosts": {"192.168.1.10": "/volume1"}
# It signs in with the user / password of the first share on that server's card.
SHARE_SCAN_INTERVAL = 1800  # 30 min — usage doesn't change fast enough to need more
share_usage_cache = {}  # ip -> {"shares": [{"name","gb"}], "updated": iso_str, "error": None}


def _parse_du_size_gb(size_str):
    """Convert a `du -h` size like '629G', '3.9M', '64K' to a GB float."""
    size_str = size_str.strip()
    try:
        if size_str.endswith("T"):
            return round(float(size_str[:-1]) * 1024, 2)
        if size_str.endswith("G"):
            return round(float(size_str[:-1]), 2)
        if size_str.endswith("M"):
            return round(float(size_str[:-1]) / 1024, 3)
        if size_str.endswith("K"):
            return round(float(size_str[:-1]) / (1024 * 1024), 5)
        return round(float(size_str) / (1024 ** 3), 5)  # bare bytes, unlikely
    except ValueError:
        return 0.0


def _scan_shares_for_node(node):
    """SSH in with this node's stored share credentials and du each top-level
    shared folder. Runs in its own thread; never touches the main scan loop."""
    ip = node.get("ip", "").split(":")[0]
    path = str(_ip_setting("share_scan_hosts").get(ip) or "").rstrip("/")
    if not path or not PARAMIKO_OK:
        return
    shares_cfg = node.get("shares") or []
    if not shares_cfg or not shares_cfg[0].get("user"):
        log_event(f"Share scan skipped for {ip}: no share login on its card", "WARN")
        return
    user = shares_cfg[0]["user"]
    passwd = shares_cfg[0].get("pass", "")

    log_event(f"Share scan starting for {ip} ({path}) as {user}", "INFO")
    client = paramiko.SSHClient()
    # Trust a host key the first time and remember it; a changed key is refused, so the
    # password is never sent to a machine that only took over the address.
    known_hosts = os.path.join(DATA_DIR, "noc_known_hosts")
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        open(known_hosts, "a").close()
        client.load_host_keys(known_hosts)
        client.connect(ip, username=user, password=passwd, timeout=15,
                        look_for_keys=False, allow_agent=False)
        stdin, stdout, stderr = client.exec_command(
            f"du -h --max-depth=1 {shlex.quote(path)} 2>/dev/null", timeout=120
        )
        out = stdout.read().decode("utf-8", errors="replace")
        shares = []
        for line in out.strip().splitlines():
            parts = line.split("\t")
            if len(parts) != 2:
                continue
            size_str, full_path = parts
            name = full_path.rstrip("/").rsplit("/", 1)[-1]
            if not name or name.startswith("@") or full_path.rstrip("/") == path:
                continue  # skip Synology's hidden system folders and the root itself
            shares.append({"name": name, "gb": _parse_du_size_gb(size_str)})
        shares.sort(key=lambda s: -s["gb"])
        share_usage_cache[ip] = {
            "shares": shares, "updated": datetime.now().strftime("%Y-%m-%d %H:%M"), "error": None,
        }
        log_event(f"Share scan finished for {ip}: {len(shares)} shares found", "INFO")
    except Exception as e:
        prev = share_usage_cache.get(ip, {})
        share_usage_cache[ip] = {
            "shares": prev.get("shares", []), "updated": prev.get("updated"), "error": str(e),
        }
        log_event(f"Share scan FAILED for {ip}: {e}", "ERROR")
    finally:
        client.close()


def share_scan_loop():
    """Background thread: rescans every SHARE_SCAN_INTERVAL, one host at a
    time (sequential: these are slow SSH + du calls)."""
    if not PARAMIKO_OK:
        log_event("Share-usage scanner disabled — paramiko not installed", "WARN")
        return
    while True:
        for node in list(nodes):
            ip = node.get("ip", "").split(":")[0]
            if ip in _ip_setting("share_scan_hosts"):
                _scan_shares_for_node(node)
        time.sleep(SHARE_SCAN_INTERVAL)


# ─── Inline Stats Builder ────────────────────────────────────────────────────

def _fmt(n):
    """Format a number with thousands separator, or return 'N/A'."""
    if n is None:
        return "N/A"
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return str(n)


def _fmt_bytes(b):
    """Format bytes into a human-readable string."""
    try:
        b = int(b)
    except (TypeError, ValueError):
        return "0 B"
    if b == 0:
        return "0 B"
    if b < 1024:
        return f"{b} B"
    if b < 1024 ** 2:
        return f"{b / 1024:.1f} KB"
    if b < 1024 ** 3:
        return f"{b / 1024 ** 2:.1f} MB"
    return f"{b / 1024 ** 3:.1f} GB"


def _build_stats_from_info(info):
    """Convert a service info dict to a [{val, lbl}] list for inline card display."""
    if not info or "error" in info:
        return []
    t = info.get("type", "")
    stats = []

    if t == "synology":
        if "uptime_days" in info:
            days = info["uptime_days"]
            stats.append({"val": f"{int(days)}d" if days >= 1 else f"{int(days*24)}h", "lbl": "UPTIME"})
        if info.get("volumes"):
            free_pct = round(100 - info["volumes"][0]["used_pct"], 1)
            stats.append({"val": f"{free_pct}%", "lbl": "AVAILABLE"})
        if "cpu_pct" in info:
            stats.append({"val": f"{info['cpu_pct']}%", "lbl": "CPU"})
        if "ram_pct" in info:
            stats.append({"val": f"{info['ram_pct']}%", "lbl": "MEM"})

    elif t == "zimaos":
        if "uptime_days" in info:
            days = info["uptime_days"]
            stats.append({"val": f"{int(days)}d" if days >= 1 else f"{int(days * 24)}h", "lbl": "UPTIME"})
        if info.get("volumes"):
            free_pct = round(100 - info["volumes"][0]["used_pct"], 1)
            stats.append({"val": f"{free_pct}%", "lbl": "AVAILABLE"})
        if "cpu_pct" in info:
            stats.append({"val": f"{info['cpu_pct']}%", "lbl": "CPU"})
        if "ram_pct" in info:
            stats.append({"val": f"{info['ram_pct']}%", "lbl": "MEM"})

    elif t == "plex":
        stats.append({"val": _fmt(info.get("streams", 0)), "lbl": "ACTIVE STREAMS"})
        if "albums" in info:
            stats.append({"val": _fmt(info["albums"]), "lbl": "ALBUMS"})
        if "movies" in info:
            stats.append({"val": _fmt(info["movies"]), "lbl": "MOVIES"})
        if "tv_shows" in info:
            stats.append({"val": _fmt(info["tv_shows"]), "lbl": "TV SHOWS"})

    elif t == "sonarr":
        stats.append({"val": _fmt(info.get("wanted", 0)), "lbl": "WANTED"})
        stats.append({"val": _fmt(info.get("queue_count", 0)), "lbl": "QUEUED"})
        stats.append({"val": _fmt(info.get("series_count", 0)), "lbl": "SERIES"})

    elif t == "radarr":
        stats.append({"val": _fmt(info.get("wanted", 0)), "lbl": "WANTED"})
        stats.append({"val": _fmt(info.get("missing", 0)), "lbl": "MISSING"})
        stats.append({"val": _fmt(info.get("queue_count", 0)), "lbl": "QUEUED"})
        stats.append({"val": _fmt(info.get("movie_count", 0)), "lbl": "MOVIES"})

    elif t == "lidarr":
        stats.append({"val": _fmt(info.get("wanted", 0)), "lbl": "WANTED"})
        stats.append({"val": _fmt(info.get("queue_count", 0)), "lbl": "QUEUED"})
        stats.append({"val": _fmt(info.get("artist_count", 0)), "lbl": "ARTISTS"})

    elif t == "sabnzbd":
        speed = info.get("speed", "0") or "0"
        stats.append({"val": f"{speed} B/s", "lbl": "RATE"})
        stats.append({"val": _fmt(info.get("queue_count", 0)), "lbl": "QUEUE"})
        stats.append({"val": info.get("eta", "0:00:00") or "0:00:00", "lbl": "TIME LEFT"})

    elif t == "immich":
        stats.append({"val": _fmt(info.get("users", 0)), "lbl": "USERS"})
        stats.append({"val": _fmt(info.get("photos", 0)), "lbl": "PHOTOS"})
        stats.append({"val": _fmt(info.get("videos", 0)), "lbl": "VIDEOS"})
        stats.append({"val": _fmt_bytes(info.get("usage_bytes", 0)), "lbl": "STORAGE"})

    elif t in ("noc-agent", "windows"):
        if "cpu_pct" in info:
            stats.append({"val": f"{info['cpu_pct']}%", "lbl": "CPU"})
        if "ram_pct" in info:
            stats.append({"val": f"{info['ram_pct']}%", "lbl": "MEM"})
        if info.get("volumes"):
            # show the least-free volume's free %
            worst = min(info["volumes"], key=lambda v: v.get("free_gb", 999))
            stats.append({"val": f"{worst['free_gb']}GB", "lbl": "FREE"})
        if "uptime_str" in info:
            stats.append({"val": info["uptime_str"], "lbl": "UPTIME"})

    elif t == "glances":
        if "cpu_pct" in info:
            stats.append({"val": f"{info['cpu_pct']}%", "lbl": "CPU"})
        if "ram_pct" in info:
            stats.append({"val": f"{info['ram_pct']}%", "lbl": "MEM"})
        if info.get("volumes"):
            worst = min(info["volumes"], key=lambda v: v.get("free_gb", 999))
            stats.append({"val": f"{worst['free_gb']}GB", "lbl": "FREE"})
        if info.get("containers"):
            stats.append({"val": f"{info['containers_running']}/{len(info['containers'])}", "lbl": "CONTAINERS"})
        elif "uptime_str" in info:
            stats.append({"val": info["uptime_str"].split(",")[0], "lbl": "UPTIME"})

    return stats


def _add_synology_storage(node, tags, info):
    """Glances only sees what is mounted into its own container. On a Synology NAS that is often a
    single volume, while DSM's Storage API knows every volume and the model, size, temperature and
    health of each disk, so prefer DSM's storage data when the card is tagged for both."""
    if "synology" not in tags or not info or "error" in info:
        return
    try:
        syno = get_synology_info(node)
    except Exception:
        return
    if syno and "error" not in syno:
        if syno.get("volumes"):
            info["volumes"] = syno["volumes"]
        if syno.get("disks"):
            info["synology_disks"] = syno["disks"]


def _fetch_node_stats(node):
    """Fetch and cache inline stats for a single node."""
    ip = node.get("ip", "")
    tags = {t.lower() for t in node.get("tags", [])}
    tag_dispatch = {
        "plex":      get_plex_info,
        "sonarr":    get_sonarr_info,
        "radarr":    get_radarr_info,
        "lidarr":    get_lidarr_info,
        "sabnzbd":   get_sabnzbd_info,
        "immich":    get_immich_info,
        "glances":   get_glances_info,
        "noc-agent": get_noc_agent_info,
    }
    for tag, fn in tag_dispatch.items():
        if tag in tags:
            info = fn(node)
            if tag == "glances":
                _add_synology_storage(node, tags, info)
            service_stats[ip] = _build_stats_from_info(info)
            service_info[ip] = info or {}
            return
    # Synology / ZimaOS
    if any(t in tags for t in ("synology", "nas", "zima")):
        info = get_synology_info(node) or get_zimaos_info(node)
        if info:
            service_stats[ip] = _build_stats_from_info(info)
            service_info[ip] = info


def _fetch_windows(node):
    """CPU, memory and disks of a Windows PC without an agent (only when the NOC runs on Windows)."""
    ip = node["ip"]
    info = noc_windows.ask(ip)
    if "error" in info:
        noc_windows.note_failure(ip)
        if service_info.pop(ip, None):       # old numbers must not look like new ones
            service_stats.pop(ip, None)
        return info
    service_stats[ip] = _build_stats_from_info(info)
    service_info[ip] = info
    return info


def fetch_all_service_stats():
    """Refresh inline stats for all nodes that support it, in parallel."""
    AGENT_TAGS = {"plex","sonarr","radarr","lidarr","sabnzbd","immich","glances","noc-agent"}
    threads = []
    for node in list(nodes):
        tags = {t.lower() for t in node.get("tags", [])}
        has_api = bool(node.get("api_key")) or any(
            t in tags for t in ("synology", "nas", "zima", "glances", "noc-agent")
        )
        work = _fetch_node_stats
        if not has_api:
            if not (noc_windows.is_candidate(node) and node_statuses.get(node["ip"], {}).get("online")
                    and noc_windows.is_due(node["ip"])):
                continue
            work = _fetch_windows
        t = threading.Thread(target=work, args=(node,), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=20)
    # The numbers are fresh now: save them (runs after every scan)
    _record_history()
    check_level_alerts()


# ─── Port Scanner ────────────────────────────────────────────────────────────

COMMON_PORTS = {
    21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS",
    80: "HTTP", 110: "POP3", 135: "RPC", 139: "NetBIOS", 143: "IMAP",
    443: "HTTPS", 445: "SMB", 993: "IMAPS", 990: "FTPS", 995: "POP3S",
    3306: "MySQL", 3389: "RDP", 5432: "PostgreSQL", 5900: "VNC",
    5000: "Synology HTTP", 5001: "Synology HTTPS",
    8006: "Proxmox", 8080: "HTTP-Alt", 8443: "HTTPS-Alt",
    8686: "Lidarr", 8989: "Sonarr", 7878: "Radarr",
    9090: "WebUI", 9182: "NOC Agent", 32400: "Plex",
}


def scan_ports(host, ports=None, timeout=1):
    """Scan common ports on a host. Returns list of {port, name, open}."""
    if ports is None:
        ports = sorted(COMMON_PORTS.keys())
    host = host.split(":")[0] if ":" in host else host
    results = []
    results_lock = threading.Lock()

    def check(port):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            result = s.connect_ex((host, port))
            s.close()
            is_open = result == 0
        except Exception:
            is_open = False
        with results_lock:
            results.append({
                "port": port,
                "name": COMMON_PORTS.get(port, "Unknown"),
                "open": is_open
            })

    threads = []
    for port in ports:
        t = threading.Thread(target=check, args=(port,))
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=timeout + 2)

    return sorted(results, key=lambda x: x["port"])


# ─── Wake-on-LAN ────────────────────────────────────────────────────────────

def send_wol(mac_address):
    mac = mac_address.replace(":", "").replace("-", "").replace(".", "")
    if len(mac) != 12:
        return False, "Invalid MAC address"
    try:
        mac_bytes = bytes.fromhex(mac)
        magic = b'\xff' * 6 + mac_bytes * 16
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(magic, ('<broadcast>', 9))
        sock.close()
        return True, "Magic packet sent"
    except Exception as e:
        return False, str(e)


# ─── Auth Decorator ──────────────────────────────────────────────────────────

users = noc_users.Users(lambda: USERS_FILE, lambda: _cfg)
login_guard = noc_users.LoginGuard()
_new_2fa = {}               # login id -> (secret, unix time): 2FA that waits for its first code
PENDING_SECONDS = 5 * 60    # time to type the 2FA code after the password

# What a viewer may open. Everything not in these lists is for administrators, new pages too.
VIEWER_GET = {"home", "dashboard", "overview", "api_overview", "api_history", "api_calendar", "api_status",
              "master_report", "server_report", "export_servers", "export_outages", "api_account"}
VIEWER_POST = {"api_refresh", "api_my_password", "api_2fa_start", "api_2fa_enable", "api_2fa_disable"}


def _visitor():
    """Address of the visitor, also behind a proxy named in the "trusted_proxies" setting."""
    return noc_users.client_ip(request.remote_addr, request.headers.get("X-Forwarded-For"),
                               _cfg.get("trusted_proxies", ["127.0.0.1", "::1"]))


def session_for(user):
    """What the session of a signed-in person holds."""
    return {"logged_in": True, "uid": user["id"], "username": user["name"],
            "stamp": users.stamp(user, app.secret_key)}


def sign_in(user):
    """Start (or renew) the session of this person."""
    session.clear()
    session.update(session_for(user))
    session.permanent = True


def _signed_in_user():
    """The person this session belongs to. None after a new password, changed 2FA or a deleted login."""
    user = users.get(session.get("uid")) if session.get("logged_in") else None
    if user and hmac.compare_digest(users.stamp(user, app.secret_key), str(session.get("stamp"))):
        return user
    return None


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = _signed_in_user()
        if not user:
            return redirect(url_for("login"))
        g.user = user
        allowed = VIEWER_GET if request.method in ("GET", "HEAD", "OPTIONS") else VIEWER_POST
        if user["role"] != "admin" and f.__name__ not in allowed:
            return jsonify({"error": "Your login can look, but not change or run anything"}), 403
        return f(*args, **kwargs)
    return decorated


# ─── Routes ──────────────────────────────────────────────────────────────────

def check_login(username, password):
    """The person with this username and password, or None. Uses the current settings: no restart needed.

    A password changed in Settings is kept only as a hash ("auth_pass_hash"); a first-run
    password that was never changed is still the plain "auth_pass" the launcher shows.
    """
    user = users.by_name(username)
    return user if users.password_ok(user, password) else None


MIN_PASSWORD_LEN = noc_users.MIN_PASSWORD_LEN


def _guard_keys(name):
    """A name is locked only for the address that keeps getting it wrong, so a stranger
    cannot lock everybody out by typing their names."""
    ip = _visitor()
    return ((("name", str(name).strip().lower()[:80], ip), noc_users.MAX_FAILS),
            (("ip", ip), noc_users.IP_MAX_FAILS))


def _code_key(uid):
    """Wrong 2FA codes count for the person, from everywhere: whoever gets here knows the password."""
    return ((("code", uid), noc_users.MAX_FAILS),)


def _locked_text(seconds):
    minutes = max(1, int(-(-seconds // 60)))
    return f"Too many wrong tries. Try again in {minutes} minute{'s' if minutes != 1 else ''}."


def _failed(keys, what):
    if login_guard.fail(*keys):
        log_event(f"🔒 Sign-in locked for {noc_users.LOCK_SECONDS // 60} minutes: {what} from {_visitor()}", "WARN")
    else:
        log_event(f"Failed login attempt from {_visitor()} ({what})", "WARN")


def _confirm_password(user, password):
    """Ask for the password again before a change to a login. Returns the error answer, or None."""
    keys = _guard_keys(user["name"])
    wait = login_guard.wait(*keys)
    if wait:
        return jsonify({"error": _locked_text(wait)}), 429
    if not users.password_ok(user, password):
        _failed(keys, "wrong current password")
        return jsonify({"error": "The current password is not right"}), 403
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html", error=None)
    keys = _guard_keys(request.form.get("username", ""))
    wait = login_guard.wait(*keys)
    if wait:            # not even the right password gets in now
        return render_template("login.html", error=_locked_text(wait)), 429
    user = check_login(request.form.get("username", ""), request.form.get("password", ""))
    if not user:
        _failed(keys, "wrong username or password")
        return render_template("login.html", error="Invalid credentials")
    login_guard.clear(keys[0])
    if user.get("totp"):
        session.clear()
        session["pending"] = {"uid": user["id"], "stamp": users.stamp(user, app.secret_key), "at": time.time()}
        return redirect(url_for("login_code"))
    sign_in(user)
    log_event(f"User '{user['name']}' logged in from {_visitor()}", "INFO")
    return redirect(url_for("home"))


@app.route("/login/code", methods=["GET", "POST"])
def login_code():
    """Second step: the code from the authenticator app, or a backup code."""
    pending = session.get("pending") or {}
    user = users.get(pending.get("uid"))
    if (not user or not user.get("totp") or time.time() - pending["at"] > PENDING_SECONDS
            or not hmac.compare_digest(users.stamp(user, app.secret_key), pending["stamp"])):
        session.clear()
        return redirect(url_for("login"))
    if request.method == "GET":
        return render_template("login.html", error=None, code_step=True)
    keys = _code_key(user["id"])
    wait = login_guard.wait(*keys)
    if wait:
        return render_template("login.html", error=_locked_text(wait), code_step=True), 429
    how = users.code_ok(user, request.form.get("code", ""))
    if not how:
        _failed(keys, f"wrong 2FA code for '{user['name']}'")
        return render_template("login.html", error="That code is not right", code_step=True)
    login_guard.clear(*keys)
    sign_in(user)
    log_event(f"User '{user['name']}' logged in from {_visitor()}" + (" with a backup code" if how == "backup" else ""),
              "WARN" if how == "backup" else "INFO")
    return redirect(url_for("home"))


# ─── My login and other people's logins ──────────────────────────────────────

def _person(user):
    """What the browser may know about a login: never a password, hash or 2FA key."""
    return {"id": user["id"], "name": user["name"], "role": user["role"], "twofa": bool(user.get("totp")),
            "backup_left": len(user.get("backup") or []), "is_owner": user["id"] == noc_users.OWNER_ID,
            "is_me": user["id"] == g.user["id"]}


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


@app.route("/api/account")
@login_required
def api_account():
    return jsonify(_person(g.user))


@app.route("/api/account/password", methods=["POST"])
@login_required
def api_my_password():
    data = _body()
    problem = _confirm_password(g.user, data.get("current_pass"))
    if problem:
        return problem
    new = str(data.get("new_pass") or "")
    if noc_users.password_problem(new):
        return jsonify({"error": noc_users.password_problem(new)}), 400
    if g.user["id"] == noc_users.OWNER_ID:
        saved = _load_app_settings()
        saved.pop("auth_pass", None)
        saved["auth_pass_hash"] = generate_password_hash(new)
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(saved, f, indent=2, ensure_ascii=False)
        except OSError as e:
            return jsonify({"error": str(e)}), 500
        _cfg["auth_pass_hash"] = saved["auth_pass_hash"]
        _cfg.pop("auth_pass", None)
    else:
        users.set_password(g.user["id"], new)
    sign_in(users.get(g.user["id"]))           # this browser stays signed in, the others do not
    log_event(f"'{g.user['name']}' changed their password from {_visitor()}", "INFO")
    return jsonify({"ok": True})


@app.route("/api/account/2fa/start", methods=["POST"])
@login_required
def api_2fa_start():
    """A new key for the authenticator app. 2FA is on only after a code from the app was right."""
    if g.user.get("totp"):
        return jsonify({"error": "Two-step sign-in is already on"}), 400
    problem = _confirm_password(g.user, _body().get("current_pass"))
    if problem:
        return problem
    secret = noc_users.new_secret()
    _new_2fa[g.user["id"]] = (secret, time.time())
    uri = noc_users.otp_uri(secret, g.user["name"])
    return jsonify({"ok": True, "secret": secret, "uri": uri, "qr": noc_users.qr_svg(uri)})


@app.route("/api/account/2fa/enable", methods=["POST"])
@login_required
def api_2fa_enable():
    secret, at = _new_2fa.get(g.user["id"], (None, 0))
    if not secret or time.time() - at > 15 * 60:
        return jsonify({"error": "That took too long. Start again."}), 400
    step = noc_users.totp_step(secret, _body().get("code"))
    if step is None:
        return jsonify({"error": "That code is not right. Check that your phone sets its clock automatically."}), 400
    _new_2fa.pop(g.user["id"], None)
    codes = users.turn_on_2fa(g.user["id"], secret)
    users.note_code(g.user["id"], step)
    sign_in(users.get(g.user["id"]))
    log_event(f"'{g.user['name']}' turned on two-step sign-in", "INFO")
    return jsonify({"ok": True, "backup_codes": codes})


@app.route("/api/account/2fa/disable", methods=["POST"])
@login_required
def api_2fa_disable():
    problem = _confirm_password(g.user, _body().get("current_pass"))
    if problem:
        return problem
    users.turn_off_2fa(g.user["id"])
    sign_in(users.get(g.user["id"]))
    log_event(f"'{g.user['name']}' turned off two-step sign-in from {_visitor()}", "WARN")
    return jsonify({"ok": True})


@app.route("/api/users", methods=["GET", "POST", "PUT", "DELETE"])
@login_required
def api_users():
    """The people who can sign in. Administrators only. Everybody changes their own login in My Login."""
    if request.method == "GET":
        return jsonify([_person(u) for u in users.all()])
    data = _body()
    try:
        if request.method == "POST":
            user = users.add(data.get("name"), data.get("password"), data.get("role"))
            log_event(f"'{g.user['name']}' added the login '{user['name']}' ({user['role']})", "WARN")
            return jsonify({"ok": True, "user": _person(user)})
        user = users.get(data.get("id"))
        if not user:
            return jsonify({"error": "That login does not exist any more"}), 404
        if user["id"] == g.user["id"]:
            return jsonify({"error": "Use My Login to change your own login"}), 400
        if user["id"] == noc_users.OWNER_ID:
            return jsonify({"error": "The owner's login can only be changed by the owner"}), 403
        if request.method == "DELETE":
            users.remove(user["id"])
            log_event(f"'{g.user['name']}' deleted the login '{user['name']}'", "WARN")
            return jsonify({"ok": True})
        done = []
        if data.get("password"):
            users.set_password(user["id"], data["password"])
            done.append("new password")
        if data.get("role") and data["role"] != user["role"]:
            users.set_role(user["id"], data["role"])
            done.append(f"now {data['role']}")
        if data.get("reset_2fa"):
            users.turn_off_2fa(user["id"])
            done.append("two-step sign-in reset")
        if done:
            log_event(f"'{g.user['name']}' changed the login '{user['name']}': {', '.join(done)}", "WARN")
        return jsonify({"ok": True})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400


# Links shown under the NOC name in the page headers (setting "header_links"; [] hides them).
DEFAULT_HEADER_LINKS = [
    {"label": "REGTeches.com", "url": "https://www.regteches.com/"},
    {"label": "Software", "url": "https://www.bayareatech.com/"},
    {"label": "Weather", "url": "https://www.regteches.com/weather/"},
]


def header_links():
    """The header links from the settings: a list of {label, url}; bad entries are skipped."""
    links = _cfg.get("header_links", DEFAULT_HEADER_LINKS)
    if not isinstance(links, list):
        return []
    good = []
    for link in links:
        if isinstance(link, dict):
            label, url = str(link.get("label", "")).strip(), str(link.get("url", "")).strip()
            if label and url.lower().startswith(("https://", "http://")):
                good.append({"label": label, "url": url})
    return good


@app.context_processor
def _brand_context():
    return {"header_links": header_links()}


@app.route("/favicon.ico")
def favicon():
    return app.send_static_file("img/favicon.ico")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def home():
    """Landing page: the Overview (numbers, graphs, speed test, optional calendar)."""
    return render_template("overview.html", app_version=APP_VERSION, scan_interval=SCAN_INTERVAL,
                           show_calendar=_cfg.get("show_calendar") is True)


@app.route("/console")
@login_required
def dashboard():
    """The live server console."""
    return render_template("dashboard.html", app_version=APP_VERSION, scan_interval=SCAN_INTERVAL,
                           rdp_link=_cfg.get("rdp_button") == "link", role=g.user["role"])


@app.route("/overview")
@login_required
def overview():
    """Old address of the Overview page."""
    return redirect(url_for("home"))


@app.route("/api/overview")
@login_required
def api_overview():
    """Data for the Overview page: how things are right now."""
    ov = _compute_overview()
    node_list = []
    for node in nodes:
        ip = node.get("ip", "")
        st = node_statuses.get(ip, {})
        node_list.append({
            "name": node.get("name", ip),
            "group": node.get("group", "Ungrouped"),
            "online": bool(st.get("online", False)),
            "ms": st.get("ms", 0),
            "in_maintenance": ip in maintenance_ips,
            "chart_hidden": bool(node.get("chart_hidden")),
        })
    hosts = []       # CPU and RAM per server, for those that report them
    for node in nodes:
        info = service_info.get(node.get("ip", "")) or {}
        if "error" not in info and isinstance(info.get("cpu_pct"), (int, float)):
            hosts.append({"name": node.get("name") or node.get("ip", ""), "cpu": info["cpu_pct"],
                          "ram": info.get("ram_pct")})

    return jsonify({
        "summary": {
            **ov,
            "internet": last_speedtest,
            "internet_history": speedtest_history[-12:],
            "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "scan_interval": SCAN_INTERVAL,
        },
        "nodes": node_list,
        "hosts": hosts,
        "disks": _all_disks()[:14],
        "problems": _current_problems(),
        "calendar": calendar_events,
    })


# ─── Network page (DHCP, DNS, filtering, devices) ────────────────────────────
# For administrators only: it shows which websites and devices are used at home.

network = noc_network.Network(lambda: DATA_DIR, lambda: saved_history, ping_host, log_event)
SIGN_IN_WORDS = ("Failed login attempt", "Sign-in locked", "Login password changed", "with a backup code")


def _sign_in_events():
    """Failed and unusual sign-ins to the NOC itself: the security events it knows without a DNS filter."""
    return [{"time": e["ts"], "event": e["msg"], "severity": "High" if "locked" in e["msg"] else "Medium"}
            for e in list(event_log) if any(w in e["msg"] for w in SIGN_IN_WORDS)][::-1]


@app.route("/network")
@login_required
def network_page():
    """DHCP, DNS, DNS filtering and the devices of the network on one screen."""
    return render_template("network.html", app_version=APP_VERSION, user_name=g.user["name"])


@app.route("/api/network")
@login_required
def api_network():
    known = {}          # the machine itself first, then a service on it (its address has a port)
    for n in sorted(list(nodes), key=lambda n: ":" in str(n.get("ip", ""))):
        known.setdefault(str(n.get("ip", "")).split(":")[0], n.get("name") or n.get("ip", ""))
    data = network.view(known)
    ov = _compute_overview()
    data["servers"] = {k: ov[k] for k in ("online", "offline", "maintenance", "total")}
    data["problems"] = _current_problems()
    data["sign_ins"] = _sign_in_events()[:20]
    data["day"] = saved_history.net_day() if saved_history else {}
    return jsonify(data)


@app.route("/api/network/history")
@login_required
def api_network_history():
    name = request.args.get("range", "24h")
    if name not in HISTORY_RANGES:
        return jsonify({"error": "range must be one of " + ", ".join(HISTORY_RANGES)}), 400
    if not saved_history:
        return jsonify({"error": "No history yet"}), 503
    return jsonify(saved_history.net_view(name))


@app.route("/api/network/countries", methods=["POST"])
@login_required
def api_network_countries():
    """Download the list of countries (DB-IP Lite) for the map: only when somebody presses the button."""
    try:
        network.countries.download()
    except (OSError, ValueError) as e:
        return jsonify({"error": f"The country list was not downloaded: {e}"}), 502
    log_event("Country list for the Network page downloaded from db-ip.com", "INFO")
    return jsonify({"ok": True, "list": network.countries.date()})


@app.route("/api/network/route", methods=["POST"])
@login_required
def api_network_route():
    """The way to an outside address, with the country of every step."""
    host = _tool_host()
    try:
        good = ipaddress.ip_address(host or "").is_global
    except ValueError:
        good = False
    if not good:
        return jsonify({"error": "Only for addresses on the internet"}), 400
    output = _traceroute(host)
    hops = noc_places.parse_route(output)
    if not any(hops):
        return jsonify({"error": output.strip()[:200]}), 502
    return jsonify({"host": host, "hops": [{"ip": ip, "country": network.countries.find(ip) if ip else ""} for ip in hops]})


@app.route("/api/network/setup", methods=["GET", "POST"])
@login_required
def api_network_setup():
    """Read or change where the Network page gets its numbers."""
    if request.method == "POST":
        config, problem = noc_network.clean_config(request.get_json(silent=True), network.config)
        if problem:
            return jsonify({"error": problem}), 400
        try:
            if config["router"]["host"]:
                noc_network.make_key(network.key_file)
            network.save(config)
        except ImportError:
            return jsonify({"error": "The router connection needs paramiko: pip install paramiko"}), 400
        except (OSError, ValueError) as e:
            return jsonify({"error": f"Not saved: {e}"}), 500
        log_event("Network page settings saved", "INFO")
    config = network.public_config()
    config["suggest"] = noc_network.suggest(n.get("ip", "") for n in nodes)
    if config["router"]["host"] and os.path.exists(network.key_file):
        try:
            config["router"]["command"] = noc_network.setup_command(noc_network.make_key(network.key_file))
        except (ImportError, OSError, ValueError) as e:
            config["router"]["key_error"] = f"The key of the NOC cannot be read: {e}"
    return jsonify(config)


@app.route("/api/history")
@login_required
def api_history():
    """Uptime by group and average load over time, from the saved history."""
    name = request.args.get("range", "24h")
    if name not in HISTORY_RANGES:
        return jsonify({"error": "range must be one of " + ", ".join(HISTORY_RANGES)}), 400
    if not saved_history:
        return jsonify({"error": "No history yet"}), 503
    groups = {}
    for node in nodes:
        groups.setdefault(node.get("group") or "Ungrouped", []).append(node.get("ip", ""))
    return jsonify(saved_history.view(name, groups))


@app.route("/api/calendar", methods=["GET", "POST"])
@login_required
def api_calendar():
    """Get all scheduled events, or replace the events for one date."""
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        date = str(data.get("date") or "").strip()
        events = data.get("events", [])
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            return jsonify({"error": "date must look like 2026-01-31"}), 400
        # sanitise
        clean = []
        for e in events if isinstance(events, list) else []:
            if not isinstance(e, dict):
                continue
            text = str(e.get("text", "")).strip()[:200]
            if not text:
                continue
            clean.append({"type": str(e.get("type", "Note"))[:20], "text": text})
        if clean:
            calendar_events[date] = clean
        else:
            calendar_events.pop(date, None)
        if not _save_calendar():
            return jsonify({"error": "Could not save the calendar"}), 500
        log_event(f"📅 Calendar updated for {date} ({len(clean)} item(s))", "INFO")
        return jsonify({"ok": True, "date": date, "events": calendar_events.get(date, [])})
    return jsonify({"calendar": calendar_events})


def _check_note(node, status):
    """Short extra text on the card of a web page or check-in."""
    kind = noc_checks.check_type(node)
    if kind == "url" and status.get("cert_days") is not None:
        days = status["cert_days"]
        return f"🔐 Certificate: {days} days left" if days >= 0 else "🔐 Certificate has expired"
    if kind == "checkin":
        last = checkins.get(node["check"].get("token"))
        return ("⏰ Last check-in: " + datetime.fromtimestamp(last[0]).strftime("%Y-%m-%d %H:%M")
                if last and last[1] else "⏰ Waiting for the first check-in")
    return ""


@app.route("/checkin/<token>", methods=["GET", "POST"])
def job_checkin(token):
    """A job reports that it ran. No login: the long random token is the key."""
    node = next((n for n in nodes if noc_checks.check_type(n) == "checkin" and n["check"].get("token") == token), None)
    if not node:
        abort(404)
    first = not checkins.get(token, (0, False))[1]
    _save_checkin(token)
    if first:
        log_event(f"⏰ First check-in of {node.get('name')}", "OK")
    return "OK\n", 200, {"Content-Type": "text/plain", "Cache-Control": "no-store"}


@app.route("/status")
def public_status():
    """Status page without a login. Shows only servers that were ticked for it, and never an address."""
    shown = [n for n in nodes if n.get("public_status") and n.get("ip")]
    if not shown:
        abort(404)
    days = saved_history.daily([n["ip"] for n in shown]) if saved_history else {}
    rows = []
    for node in shown:
        ip = node["ip"]
        online = node_statuses.get(ip, {}).get("online")
        total = uptime_data.get(ip, {"up": 0, "total": 0})
        rows.append({
            "name": node.get("name") or "Server", "days": days.get(ip, []),
            "state": "maint" if ip in maintenance_ips else "unknown" if online is None else "up" if online else "down",
            "uptime": int(total["up"] / total["total"] * 1000) / 10 if total["total"] else None,
        })
    return render_template("status.html", rows=rows, app_name=APP_NAME,
                           down=sum(row["state"] == "down" for row in rows),
                           checked=datetime.now().strftime("%Y-%m-%d %H:%M"))


@app.route("/api/status")
@login_required
def api_status():
    """Return full status data for the dashboard."""
    result_nodes = []
    for node in nodes:
        ip = node.get("ip", "")
        status = node_statuses.get(ip, {})
        conns = _get_connections(node)

        # Sub-hosts status
        host_statuses = []
        for h in node.get("hosts", []):
            h_ip = h.get("ip", "")
            h_port = h.get("port")
            h_proto = h.get("protocol", "")
            if h_port:
                h_key = f"{h_ip}:{h_port}"
            elif h_proto:
                default_port = {"http": 80, "https": 443}.get(h_proto.lower(), 80)
                h_key = f"{h_ip}:{default_port}"
            else:
                h_key = h_ip
            h_status = node_statuses.get(h_key, {})
            host_statuses.append({
                "label": h.get("label", h_ip),
                "ip": h_ip,
                "port": h_port or "",
                "protocol": h_proto,
                "online": h_status.get("online", False),
                "ms": h_status.get("ms", 0),
                "key": h_key,
            })

        # Sparkline data
        hist = list(ping_history.get(ip, []))

        # Uptime
        ud = uptime_data.get(ip, {"up": 0, "total": 0})
        uptime_pct = round((ud["up"] / ud["total"] * 100), 1) if ud["total"] > 0 else 0

        # Full Glances detail for the expandable row, only for hosts tagged for it
        node_tags = {t.lower() for t in node.get("tags", [])}
        glances_info = service_info.get(ip) if "glances" in node_tags else None
        if glances_info and glances_info.get("type") != "glances":
            glances_info = None   # offline or erroring agent: show the plain card

        result_nodes.append({
            "name": node.get("name", ip),
            "ip": ip,
            "group": node.get("group", ""),
            "description": node.get("description", ""),
            "connections": conns,
            "manage_url": node.get("manage_url", ""),
            "manage_label": node.get("manage_label", "Manage"),
            "tags": node.get("tags", []),
            "icon": node.get("icon", ""),
            "api_key": node.get("api_key", ""),
            "shares": node.get("shares", []),
            "hosts": host_statuses,
            "mac": node.get("mac", ""),
            "online": status.get("online", False),
            "ms": status.get("ms", 0),
            "last_check": status.get("last_check", "never"),
            "reason": status.get("reason", ""),
            "check": node.get("check"),
            "check_note": _check_note(node, status),
            "public_status": bool(node.get("public_status")),
            "in_maintenance": ip in maintenance_ips,
            "maint_until": maintenance_timers.get(ip, {}).get("end") if ip in maintenance_ips else None,
            "maint_since": maintenance_timers.get(ip, {}).get("since") if ip in maintenance_ips else None,
            "maint_note": maintenance_timers.get(ip, {}).get("note", "") if ip in maintenance_ips else "",
            "sparkline": hist,
            "uptime_pct": uptime_pct,
            "stats": service_stats.get(ip, []),
            "glances_info": glances_info,
            "share_usage": share_usage_cache.get(ip.split(":")[0]),
            "show_sysmon": node.get("show_sysmon", False),
            "has_info": (service_info.get(ip) or {}).get("type") == "windows",
            "notes":       node.get("notes", ""),
            "card_color":  node.get("card_color", ""),
            "favorite":    node.get("favorite", False),
            "chart_hidden": node.get("chart_hidden", False),
            "rustdesk_id": node.get("rustdesk_id", ""),
        })

    if g.user["role"] != "admin":
        for n in result_nodes:       # logins and keys of the servers are for administrators only
            n.update(api_key="", shares=[], rustdesk_id="", mac="")
            if n["check"]:
                n["check"] = {k: v for k, v in n["check"].items() if k != "token"}

    online_count = sum(1 for n in result_nodes if n["online"] and not n["in_maintenance"])
    maint_count = sum(1 for n in result_nodes if n["in_maintenance"])
    total = len(result_nodes)

    return jsonify({
        "nodes": result_nodes,
        "problems": _current_problems(),
        "summary": {
            "online": online_count,
            "total": total,
            "maintenance": maint_count,
            "internet": last_speedtest,
            "internet_history": speedtest_history[-12:],
            "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "scan_interval": SCAN_INTERVAL,
        },
        "events": list(event_log)[-50:],
    })


@app.route("/api/refresh", methods=["POST"])
@login_required
def api_refresh():
    """Force an immediate scan."""
    threading.Thread(target=do_scan, daemon=True).start()
    return jsonify({"ok": True, "message": "Scan triggered"})


@app.route("/api/port-scan", methods=["POST"])
@login_required
def api_port_scan():
    """Scan ports on a host."""
    host = request.json.get("host", "")
    if not host:
        return jsonify({"error": "No host specified"}), 400
    results = scan_ports(host)
    return jsonify({"host": host, "results": results})


@app.route("/api/wol", methods=["POST"])
@login_required
def api_wol():
    """Send Wake-on-LAN packet."""
    mac = request.json.get("mac", "")
    if not mac:
        return jsonify({"error": "No MAC address"}), 400
    ok, msg = send_wol(mac)
    return jsonify({"ok": ok, "message": msg})


@app.route("/api/maintenance", methods=["POST"])
@login_required
def api_maintenance():
    """Turn maintenance on/off for an IP. duration = minutes; missing or 0 = until turned off."""
    body = request.get_json(silent=True) or {}
    ip = str(body.get("ip", "")).strip()
    action = body.get("action", "toggle")
    minutes = _maint_minutes(body.get("duration"))

    if not ip:
        return jsonify({"error": "No IP"}), 400

    name = _find_name_for_ip(ip)
    if action == "enter" or (action == "toggle" and ip not in maintenance_ips):
        _set_maintenance(ip, minutes, body.get("note", ""))
        _save_maintenance()
        log_event(f"🔧 Maintenance mode ON for {name} ({ip}) — {_maint_text(minutes)}", "WARN")
        return jsonify({"ok": True, "status": "entered", "until": maintenance_timers[ip]["end"]})
    _clear_maintenance(ip)
    _save_maintenance()
    log_event(f"🔧 Maintenance mode OFF for {name} ({ip})", "INFO")
    return jsonify({"ok": True, "status": "exited"})


@app.route("/api/system-info", methods=["POST"])
@login_required
def api_system_info():
    """Get system info for a node — dispatches by tag then auto-detects."""
    ip = request.json.get("ip", "")
    node = None
    for n in nodes:
        if n.get("ip") == ip:
            node = n
            break
    if not node:
        return jsonify({"error": "Node not found"}), 404

    tags = {t.lower() for t in node.get("tags", [])}

    tag_dispatch = {
        "plex":      get_plex_info,
        "sonarr":    get_sonarr_info,
        "radarr":    get_radarr_info,
        "lidarr":    get_lidarr_info,
        "sabnzbd":   get_sabnzbd_info,
        "immich":    get_immich_info,
        "glances":   get_glances_info,
        "noc-agent": get_noc_agent_info,
    }
    for tag, fn in tag_dispatch.items():
        if tag in tags:
            info = fn(node)
            if tag == "glances":
                _add_synology_storage(node, tags, info)
            if info and "error" not in info:
                return jsonify(info)
            return jsonify(info)  # return error details too

    windows = None
    if noc_windows.is_candidate(node) and not node.get("api_key"):
        windows = _fetch_windows(node)
        if "error" not in windows:
            return jsonify(windows)

    # Auto-detect Synology
    info = get_synology_info(node)
    if info and "error" not in info:
        return jsonify(info)

    # Auto-detect ZimaOS
    info = get_zimaos_info(node)
    if info and "error" not in info:
        return jsonify(info)

    return jsonify({"error": "Could not get system info", "details": windows or info})


@app.route("/api/sms-config", methods=["GET", "POST"])
@login_required
def api_sms_config():
    global sms_config
    if request.method == "POST":
        sms_config = request.json
        save_sms_config()
        log_event("SMS config updated", "INFO")
        return jsonify({"ok": True})
    return jsonify(sms_config)


@app.route("/api/sms-test", methods=["POST"])
@login_required
def api_sms_test():
    """Send a test SMS to all configured SMS recipients."""
    if not sms_config.get("enabled"):
        return jsonify({"ok": False, "error": "SMS alerts are disabled — enable them first and save."}), 400
    if not sms_config.get("recipients"):
        return jsonify({"ok": False, "error": "No SMS recipients configured."}), 400
    if not sms_config.get("smtp_user") or not sms_config.get("smtp_pass"):
        return jsonify({"ok": False, "error": "SMTP credentials not set — enter your Gmail address and App Password."}), 400
    send_sms_alert("NOC Test", f"[NOC] Test alert from {APP_NAME} at {datetime.now():%I:%M %p}")
    return jsonify({"ok": True, "message": "Test SMS sent"})


@app.route("/api/email-test", methods=["POST"])
@login_required
def api_email_test():
    """Send a test email to all configured email recipients."""
    if not sms_config.get("email_enabled"):
        return jsonify({"ok": False, "error": "Email alerts are disabled — enable them first and save."}), 400
    if not sms_config.get("email_recipients"):
        return jsonify({"ok": False, "error": "No email recipients configured."}), 400
    if not sms_config.get("smtp_user") or not sms_config.get("smtp_pass"):
        return jsonify({"ok": False, "error": "SMTP credentials not set — enter your Gmail address and App Password."}), 400
    subject = f"NOC Test — {APP_NAME}"
    body = (
        f"This is a test alert from {APP_NAME}.\n\n"
        f"Your email notifications are configured correctly.\n"
        f"Sent at {datetime.now():%Y-%m-%d %I:%M %p}.\n\n"
        f"— REGTeches NOC Dashboard"
    )
    send_email_alert(subject, body)
    return jsonify({"ok": True, "message": "Test email sent"})


@app.route("/api/ntfy-test", methods=["POST"])
@login_required
def api_ntfy_test():
    """Send a test notification to the configured ntfy topic."""
    if not (sms_config.get("ntfy_topic") or "").strip():
        return jsonify({"ok": False, "error": "No ntfy topic configured — enter a topic name and save first."}), 400
    send_ntfy_alert(
        f"NOC Test: {APP_NAME}",
        f"ntfy notifications are working! Sent at {datetime.now():%Y-%m-%d %I:%M %p}.",
        online=True,
    )
    return jsonify({"ok": True, "message": "Test ntfy notification sent"})


@app.route("/api/push-test", methods=["POST"])
@login_required
def api_push_test():
    """Send a test message to Telegram, Pushover and the custom webhook, and wait for the answers."""
    results = _post_push(f"NOC Test: {APP_NAME}", f"This works! Sent at {datetime.now():%I:%M %p}.", online=True)
    if not results:
        return jsonify({"ok": False, "error": "Telegram, Pushover and the webhook are empty: "
                                              "fill one in and save first."}), 400
    failed = "; ".join(f"{name}: {error}" for name, error in results.items() if error)
    if failed:
        return jsonify({"ok": False, "error": failed}), 502
    return jsonify({"ok": True, "message": "Sent to " + ", ".join(results)})


@app.route("/api/events")
@login_required
def api_events():
    return jsonify(list(event_log)[-100:])


@app.route("/api/nodes", methods=["GET", "POST", "PUT", "DELETE"])
@login_required
def api_nodes():
    """CRUD for nodes/servers."""
    global nodes
    if request.method == "GET":
        return jsonify(nodes)

    if request.method == "POST":
        # Add new node
        node = request.json
        error = noc_checks.clean_node(node, nodes)
        if error:
            return jsonify({"error": error}), 400
        nodes.append(node)
        save_config()
        log_event(f"Server added: {node.get('name', '?')}", "INFO")
        return jsonify({"ok": True})

    if request.method == "PUT":
        # Update node by index
        idx = request.json.get("index")
        node = request.json.get("node")
        if idx is not None and 0 <= idx < len(nodes):
            error = noc_checks.clean_node(node, nodes[:idx] + nodes[idx + 1:])
            if error:
                return jsonify({"error": error}), 400
            nodes[idx] = node
            save_config()
            log_event(f"Server updated: {node.get('name', '?')}", "INFO")
            return jsonify({"ok": True})
        return jsonify({"error": "Invalid index"}), 400

    if request.method == "DELETE":
        idx = request.json.get("index")
        if idx is not None and 0 <= idx < len(nodes):
            name = nodes[idx].get("name", "?")
            nodes.pop(idx)
            save_config()
            log_event(f"Server deleted: {name}", "WARN")
            return jsonify({"ok": True})
        return jsonify({"error": "Invalid index"}), 400


@app.route("/api/config/export")
@login_required
def api_config_export():
    return jsonify({"version": 2, "saved": datetime.now().isoformat(), "nodes": nodes})


# ─── Reports ─────────────────────────────────────────────────────────────────

def _report_sparkline(hist, width=120, height=30):
    """Inline SVG sparkline from a list of ms values (-1 = offline). Numbers only, so it is safe HTML."""
    if len(hist) < 2:
        return Markup('<span class="dim small">no data</span>')
    valid = [v for v in hist if v >= 0]
    if not valid:
        return Markup('<span class="bad small">all offline</span>')
    max_v = max(valid)
    min_v = min(valid)
    pad = 3
    usable_h = height - pad * 2
    usable_w = width - pad * 2
    step = usable_w / max(len(hist) - 1, 1)

    def _y(v):
        if max_v == min_v:
            return pad + usable_h // 2
        return int(pad + usable_h - ((v - min_v) / (max_v - min_v)) * usable_h)

    points = []
    for i, v in enumerate(hist):
        x = int(pad + i * step)
        y = _y(v) if v >= 0 else height - pad
        points.append((x, y))

    poly = " ".join(f"{x},{y}" for x, y in points)
    fill_pts = (f"{pad},{height - pad} " +
                " ".join(f"{x},{y}" for x, y in points) +
                f" {int(pad + (len(hist)-1)*step)},{height - pad}")
    last_color = "#22c55e" if hist[-1] >= 0 else "#ef4444"

    return Markup(f'<svg width="{width}" height="{height}" xmlns="http://www.w3.org/2000/svg">'
            f'<rect width="{width}" height="{height}" fill="#0f172a" rx="3"/>'
            f'<polygon points="{fill_pts}" fill="#1e3a5f" opacity="0.5"/>'
            f'<polyline points="{poly}" fill="none" stroke="#3b82f6" stroke-width="1.5" stroke-linejoin="round"/>'
            f'<circle cx="{points[-1][0]}" cy="{points[-1][1]}" r="2.5" fill="{last_color}"/>'
            f'</svg>')


def _report_volume(v):
    """One disk volume for a report. Collectors do not all fill in every field."""
    free, total = v.get("free_gb"), v.get("total_gb")
    has_size = isinstance(free, (int, float)) and isinstance(total, (int, float))
    return {
        "label": v.get("label") or v.get("path") or "?",
        "used_pct": v["used_pct"] if isinstance(v.get("used_pct"), (int, float)) else None,
        "free_text": f"{free:.0f} of {total:.0f} GB free" if has_size else "",
    }


def _report_data(node):
    """Everything the reports show about one server, from the data already in memory."""
    ip = node.get("ip", "")
    # Agents on a card without a port, and cards written as ip:port, are keyed differently
    keys = (ip, ip.split(":")[0])
    look = lambda table: next((table[k] for k in keys if table.get(k)), {})   # noqa: E731
    status, uptime, info = look(node_statuses), look(uptime_data), look(service_info)
    history = list(look(ping_history) or [])
    valid = [v for v in history if v >= 0]
    online = status.get("online")
    if ip in maintenance_ips:
        label, css = "MAINTENANCE", "maint"
    elif online is None:
        label, css = "UNKNOWN", "unknown"
    else:
        label, css = ("ONLINE", "good") if online else ("OFFLINE", "bad")
    number = lambda v: v if isinstance(v, (int, float)) else None   # noqa: E731
    used, total = number(info.get("ram_used_gb")), number(info.get("ram_total_gb"))
    return {
        "name": node.get("name") or ip, "ip": ip, "tags": node.get("tags") or [],
        "status": label, "css": css,
        "ms": status.get("ms") if online else None,
        "last_check": status.get("last_check", "never"),
        "checks": uptime.get("total", 0), "checks_up": uptime.get("up", 0),
        "uptime_pct": round(uptime["up"] / uptime["total"] * 100, 1) if uptime.get("total") else None,
        "history": history, "sparkline": _report_sparkline(history),
        "avg_ms": round(sum(valid) / len(valid), 1) if valid else None,
        "min_ms": min(valid) if valid else None, "max_ms": max(valid) if valid else None,
        "info": info, "cpu": number(info.get("cpu_pct")), "ram": number(info.get("ram_pct")),
        "ram_text": f"{used:.1f} / {total:.1f} GB" if used is not None and total is not None else "",
        "volumes": [_report_volume(v) for v in info.get("volumes") or [] if isinstance(v, dict)],
    }


@app.route("/report")
@login_required
def master_report():
    """Printable report of every server, offline ones first."""
    rows = [_report_data(node) for node in nodes if node.get("ip")]
    order = {"OFFLINE": 0, "ONLINE": 1, "MAINTENANCE": 2, "UNKNOWN": 3}
    rows.sort(key=lambda r: order[r["status"]])
    counts = {status: sum(r["status"] == status for r in rows) for status in order}
    return render_template(
        "report.html", rows=rows, counts=counts, app_name=APP_NAME, app_version=APP_VERSION,
        offline=[r for r in rows if r["status"] == "OFFLINE"],
        health=round(counts["ONLINE"] / len(rows) * 100) if rows else 0,
        timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


def _csv_file(name, header, rows):
    """A spreadsheet download. Text that a spreadsheet would run as a formula gets a ' in front."""
    def safe(v):
        return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

    out = io.StringIO()
    csv.writer(out).writerows([header] + [[safe(v) for v in row] for row in rows])
    return "\ufeff" + out.getvalue(), 200, {        # the mark makes Excel read it as UTF-8
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": f'attachment; filename="{name}-{datetime.now():%Y-%m-%d}.csv"'}


@app.route("/export/servers.csv")
@login_required
def export_servers():
    rows = []
    for node in nodes:
        if node.get("ip"):
            d = _report_data(node)
            rows.append([d["name"], d["ip"], node.get("group") or "", d["status"], d["last_check"], d["uptime_pct"],
                         d["checks"], d["avg_ms"], d["cpu"], d["ram"],
                         max((v["used_pct"] for v in d["volumes"] if v["used_pct"] is not None), default=None)])
    return _csv_file("noc-servers", ["Server", "Address", "Group", "Status", "Last check", "Uptime % (30 days)",
                                     "Checks", "Average ms", "CPU %", "RAM %", "Fullest disk %"], rows)


@app.route("/export/outages.csv")
@login_required
def export_outages():
    def when(t):
        return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")

    return _csv_file("noc-outages", ["Server", "Address", "Down from", "Until", "Minutes", "Still down"],
                     [[o["name"], o["ip"], when(o["start"]), when(o["end"]), round((o["end"] - o["start"]) / 60, 1),
                       "yes" if o["open"] else "no"]
                      for o in (saved_history.all_outages() if saved_history else [])])


@app.route("/report/<path:ip>")
@login_required
def server_report(ip):
    """Printable report of one server."""
    node = next((n for n in nodes if n.get("ip") == ip), None)
    if not node:
        abort(404)
    data = _report_data(node)
    hosts = []
    for h in node.get("hosts") or []:
        address, port = h.get("ip", ""), h.get("port")
        if not port and h.get("protocol"):
            port = {"http": 80, "https": 443}.get(h["protocol"].lower(), 80)
        key = f"{address}:{port}" if port else address      # same key do_scan() uses
        hosts.append({"label": h.get("label") or address, "address": key,
                      "online": node_statuses.get(key, {}).get("online")})
    outages = []
    for o in saved_history.outages(ip) if saved_history else []:
        minutes = int((o["end"] - o["start"]) / 60)
        outages.append({
            "start": datetime.fromtimestamp(o["start"]).strftime("%Y-%m-%d %H:%M"), "open": o["open"],
            "length": f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{max(1, minutes)} min"})
    manage_url = node.get("manage_url") or ""
    if not manage_url.lower().startswith(("http://", "https://")):
        manage_url = ""
    return render_template(
        "server_report.html", r=data, hosts=hosts, outages=outages, manage_url=manage_url, app_version=APP_VERSION,
        connections=[{"type": c.get("type", "?"), "port": c.get("port", "?"),
                      "icon": CONNECTION_TYPES.get(c.get("type"), {}).get("icon", "🔌")}
                     for c in _get_connections(node)],
        disks=data["info"].get("disks") or data["info"].get("synology_disks")
        or data["info"].get("physical_disks") or [],
        block_width=max(4, min(12, 600 // max(len(data["history"]), 1))),
        timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


@app.route("/api/config/import", methods=["POST"])
@login_required
def api_config_import():
    global nodes
    data = request.json
    nodes = data.get("nodes", [])
    save_config()
    log_event(f"Config imported — {len(nodes)} nodes", "INFO")
    return jsonify({"ok": True, "count": len(nodes)})


@app.route("/api/backups", methods=["GET"])
@login_required
def api_backups():
    """List available backup files, newest first."""
    entries = []
    for f in reversed(_backup_names()):
        try:
            size = os.path.getsize(os.path.join(BACKUP_DIR, f))
        except OSError:
            size = 0
        entries.append({"filename": f, "size": size})
    return jsonify(entries[:MAX_BACKUPS])


@app.route("/api/backup", methods=["POST"])
@login_required
def api_backup():
    """Create a manual zip backup of all data files, with the history."""
    filename = _create_backup("manual")
    if filename:
        return jsonify({"ok": True, "filename": filename})
    return jsonify({"ok": False, "error": "Backup failed"}), 500


@app.route("/api/restore", methods=["POST"])
@login_required
def api_restore():
    """Put the data files of a backup back into the data folder, then load them."""
    filename = (request.get_json(silent=True) or {}).get("filename")
    if not isinstance(filename, str) or not BACKUP_NAME.fullmatch(filename):
        return jsonify({"error": "Invalid filename"}), 400
    path = os.path.join(BACKUP_DIR, filename)
    if not os.path.exists(path):
        return jsonify({"error": "Backup not found"}), 404
    try:
        restored, damaged = _restore_backup(path)
    except Exception as e:
        log_event(f"Restore error: {e}", "ERROR")
        return jsonify({"error": str(e)}), 500
    if damaged:
        log_event(f"Damaged in {filename}, not restored: {', '.join(damaged)}", "WARN")
    if not restored:
        return jsonify({"error": "There are no usable NOC data files in this backup"}), 400
    log_event(f"Restored from backup: {filename} ({', '.join(restored)})", "INFO")
    return jsonify({"ok": True, "restored": restored, "damaged": damaged})


# ─── Speed Test ──────────────────────────────────────────────────────────────

def _speedtest_via_cli():
    """Try the real Ookla CLI first, then speedtest-cli, and return result dict.

    The pip package `speedtest-cli` installs its own console scripts named
    `speedtest` AND `speedtest-cli` — both are the same single-threaded tool,
    not the official multi-threaded Ookla client, and it noticeably
    under-reports on fast connections (a single HTTP stream can't saturate a
    real link the way Ookla's parallel-connection client does). The genuine
    binary is installed separately at this exact path specifically so PATH
    lookups can't accidentally resolve back to the pip version.
    """
    for cmd in (
        ["/usr/local/bin/speedtest-ookla", "--format=json", "--accept-license", "--accept-gdpr"],
        ["speedtest", "--format=json"],   # in case a real Ookla install ever lands on PATH
        ["speedtest", "--json"],
        ["speedtest-cli", "--json"],
    ):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if r.returncode == 0 and r.stdout.strip():
                data = json.loads(r.stdout)
                # Ookla CLI nests under "download"/"upload" as dicts
                if isinstance(data.get("download"), dict):
                    dl = data["download"].get("bandwidth", 0) * 8 / 1_000_000
                    ul = data["upload"].get("bandwidth", 0) * 8 / 1_000_000
                    pg = data.get("ping", {}).get("latency", 0)
                    srv_name = data.get("server", {}).get("name", "?")
                    srv_loc  = data.get("server", {}).get("location", "?")
                    srv = f"{srv_name}, {srv_loc}"
                else:
                    dl  = data.get("download", 0) / 1_000_000
                    ul  = data.get("upload",   0) / 1_000_000
                    pg  = data.get("ping",     0)
                    srv_d = data.get("server", {})
                    srv = f"{srv_d.get('name','?')}, {srv_d.get('country','?')}"
                return {
                    "download_mbps": round(dl, 2),
                    "upload_mbps":   round(ul, 2),
                    "ping_ms":       round(float(pg), 1),
                    "server":        srv,
                }
        except Exception:
            pass
    return None


@app.route("/api/speedtest", methods=["POST"])
@login_required
def api_speedtest():
    """Run a speed test and return download/upload/ping results."""
    result = None
    err_msg = ""

    # Try the real (multi-threaded, accurate) Ookla CLI first — the Python
    # speedtest-cli module below is single-threaded and reliably under-reports
    # on fast connections, so it's now only a last-resort fallback rather than
    # the default. See _speedtest_via_cli()'s docstring for why.
    result = _speedtest_via_cli()

    if result is None and SPEEDTEST_OK:
        try:
            st = _speedtest_mod.Speedtest(secure=True)
            st.get_best_server()
            download = st.download() / 1_000_000
            upload   = st.upload()   / 1_000_000
            ping     = st.results.ping
            srv      = st.results.server
            result = {
                "download_mbps": round(download, 2),
                "upload_mbps":   round(upload,   2),
                "ping_ms":       round(ping,      1),
                "server":        f"{srv.get('name','?')}, {srv.get('country','?')}",
            }
        except Exception as e:
            err_msg = str(e)
            log_event(f"CLI speedtest unavailable, speedtest-cli module also failed ({e})", "WARN")

    if result is None:
        msg = f"Speed test failed — {err_msg}. Install speedtest-cli: pip install speedtest-cli  or  apt install speedtest-cli"
        log_event(msg, "ERROR")
        return jsonify({"error": msg}), 503

    global last_speedtest
    last_speedtest = {
        "down":   result["download_mbps"],
        "up":     result["upload_mbps"],
        "ping":   result["ping_ms"],
        "server": result["server"],
        "ts":     datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    speedtest_history.append(last_speedtest)
    del speedtest_history[:-SPEEDTEST_HISTORY_MAX]
    _save_speedtest_history()
    return jsonify(result)


# ─── Live Ping ───────────────────────────────────────────────────────────────

@app.route("/api/ping", methods=["POST"])
@login_required
def api_ping():
    """Ping a host N times, return min/avg/max/loss stats."""
    host  = request.json.get("host", "")
    count = max(1, min(int(request.json.get("count", 4)), 10))
    if not host:
        return jsonify({"error": "No host specified"}), 400
    host = host.split(":")[0] if ":" in host and not host.startswith("[") else host
    results = []
    for _ in range(count):
        try:
            if platform.system() == "Windows":
                cmd = ["ping", "-n", "1", "-w", str(PING_TIMEOUT * 1000), host]
            else:
                cmd = ["ping", "-c", "1", "-W", str(PING_TIMEOUT), host]
            r = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=PING_TIMEOUT + 3)
            # Permission / capability errors (Docker, restricted Linux) are not "host down"
            stderr = (r.stderr or "").lower()
            if r.returncode != 0 and ("permission" in stderr or "not permitted" in stderr):
                return jsonify({
                    "error": "ICMP ping is blocked on this server (Docker/Linux permissions). "
                             "Fix: sudo setcap cap_net_raw+ep $(which ping), "
                             "or add --cap-add=NET_RAW to your docker run command."
                }), 503
            if r.returncode == 0:
                for line in r.stdout.splitlines():
                    if "time=" in line or "time<" in line:
                        try:
                            part = line.split("time=")[-1].split("time<")[-1]
                            ms = float(part.split()[0].replace("ms", "").replace("<", ""))
                            results.append(round(ms, 1))
                            break
                        except (ValueError, IndexError):
                            results.append(1.0)
                            break
                else:
                    results.append(1.0)
            else:
                results.append(None)
        except Exception:
            results.append(None)
    online = [r for r in results if r is not None]
    return jsonify({
        "host":     host,
        "sent":     count,
        "received": len(online),
        "lost":     count - len(online),
        "loss_pct": round((count - len(online)) / count * 100),
        "min_ms":   round(min(online), 1) if online else None,
        "max_ms":   round(max(online), 1) if online else None,
        "avg_ms":   round(sum(online) / len(online), 1) if online else None,
        "results":  results,
    })


_HOST_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._:%-]*")


def _tool_host():
    """Host from the request body, without a port. None when it is missing or not a plain
    host name / IP (so it can never be read as a command-line option)."""
    data = request.get_json(silent=True) or {}
    host = str(data.get("host", "")).strip()
    if host.count(":") == 1:
        host = host.split(":")[0]
    return host if _HOST_RE.fullmatch(host) else None


@app.route("/api/traceroute", methods=["POST"])
@login_required
def api_traceroute():
    host = _tool_host()
    if not host:
        return jsonify({"error": "No valid host specified"}), 400
    return jsonify({"host": host, "output": _traceroute(host)})


def _traceroute(host):
    try:
        if platform.system() == "Windows":
            cmd = ["tracert", "-d", "-w", "1000", "-h", "20", host]
        else:
            cmd = ["traceroute", "-n", "-m", "20", "-w", "2", host]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        output = r.stdout or r.stderr or "No output"
    except FileNotFoundError:
        output = "traceroute/tracert is not installed on the NOC server (Debian/Ubuntu: apt install traceroute)."
    except subprocess.TimeoutExpired:
        output = "Traceroute timed out after 60 seconds."
    except Exception as e:
        output = f"Error: {e}"
    return output


@app.route("/api/nslookup", methods=["POST"])
@login_required
def api_nslookup():
    host = _tool_host()
    if not host:
        return jsonify({"error": "No valid host specified"}), 400

    # Try system nslookup first; fall back to Python socket (works in Docker)
    output = None
    try:
        cmd = ["nslookup", host]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if r.returncode == 0 or r.stdout.strip():
            output = r.stdout or r.stderr
    except (OSError, subprocess.SubprocessError):
        pass

    if not output:
        # Pure-Python DNS resolution — always available
        lines = [f"DNS lookup for: {host}", "=" * 40]
        try:
            # Forward lookup — hostname → addresses
            infos = socket.getaddrinfo(host, None)
            addrs = sorted({i[4][0] for i in infos})
            lines.append(f"Addresses ({len(addrs)} found):")
            for a in addrs:
                lines.append(f"  {a}")
        except socket.gaierror as e:
            lines.append(f"Forward lookup failed: {e}")

        try:
            # Reverse lookup — IP → hostname
            fqdn = socket.getfqdn(host)
            hostname = socket.gethostbyaddr(host)[0]
            lines.append("\nReverse lookup:")
            lines.append(f"  Hostname : {hostname}")
            lines.append(f"  FQDN     : {fqdn}")
        except (socket.herror, socket.gaierror, OSError):
            pass

        try:
            lines.append(f"\nServer hostname (this NOC host): {socket.gethostname()}")
        except Exception:
            pass

        output = "\n".join(lines)

    return jsonify({"host": host, "output": output})


# ─── Bulk Maintenance ─────────────────────────────────────────────────────────

@app.route("/api/bulk-maintenance", methods=["POST"])
@login_required
def api_bulk_maintenance():
    """Enter or exit maintenance for a list of IPs."""
    body   = request.get_json(silent=True) or {}
    ips    = [str(ip) for ip in body.get("ips", []) if ip]
    action = body.get("action", "enter")
    minutes = _maint_minutes(body.get("duration"))
    for ip in ips:
        if action == "enter":
            _set_maintenance(ip, minutes, body.get("note", ""))
        else:
            _clear_maintenance(ip)
    _save_maintenance()
    when = f" — {_maint_text(minutes)}" if action == "enter" else ""
    log_event(f"🔧 Bulk maintenance {action} for {len(ips)} servers{when}", "WARN")
    return jsonify({"ok": True})


@app.route("/api/bulk-group", methods=["POST"])
@login_required
def api_bulk_group():
    """Move a list of IPs to a new group."""
    global nodes
    ips   = request.json.get("ips", [])
    group = request.json.get("group", "")
    changed = 0
    for node in nodes:
        if node.get("ip") in ips:
            node["group"] = group
            changed += 1
    if changed:
        save_config()
        log_event(f"Moved {changed} servers to group '{group}'", "INFO")
    return jsonify({"ok": True, "changed": changed})


@app.route("/api/bulk-delete", methods=["POST"])
@login_required
def api_bulk_delete():
    """Delete multiple servers by IP."""
    global nodes
    ips = set(request.json.get("ips", []))
    before = len(nodes)
    nodes = [n for n in nodes if n.get("ip") not in ips]
    if len(nodes) < before:
        save_config()
        log_event(f"Bulk deleted {before - len(nodes)} servers", "WARN")
    return jsonify({"ok": True, "deleted": before - len(nodes)})


# ─── Toggle Favorite ──────────────────────────────────────────────────────────

@app.route("/api/favorite", methods=["POST"])
@login_required
def api_favorite():
    """Toggle the favorite flag for a server IP."""
    global nodes
    ip = request.json.get("ip", "")
    for node in nodes:
        if node.get("ip") == ip:
            node["favorite"] = not node.get("favorite", False)
            save_config(backup=False)
            return jsonify({"ok": True, "favorite": node["favorite"]})
    return jsonify({"error": "Not found"}), 404


# ─── Remote Power Control (via noc_agent) ────────────────────────────────────

@app.route("/api/power", methods=["POST"])
@login_required
def api_power():
    """Proxy a power action to the noc_agent running on the target PC."""
    ip     = request.json.get("ip", "")
    action = request.json.get("action", "")
    if not ip or not action:
        return jsonify({"error": "ip and action required"}), 400

    node = next((n for n in nodes if n.get("ip") == ip), None)
    if not node:
        return jsonify({"error": "Node not found"}), 404

    api_key = node.get("api_key", "")
    if not api_key:
        return jsonify({"error": "No API key — add the noc_agent key to this server"}), 400

    # Build agent URL
    host = ip.split(":")[0] if ":" in ip and not ip.startswith("[") else ip
    port = 9182
    for c in node.get("connections", []):
        if str(c.get("port", "")) not in ("", "0"):
            port = int(c["port"])
            break
    url = f"http://{host}:{port}/power?key={urllib.parse.quote(api_key)}"
    try:
        payload = json.dumps({"action": action}).encode()
        req = urllib.request.Request(url, data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        resp = urllib.request.urlopen(req, timeout=10, context=_ssl_ctx)
        data = json.loads(resp.read().decode())
        log_event(f"Power action '{action}' sent to {node.get('name', ip)}", "WARN")
        return jsonify(data)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── Network Discovery ────────────────────────────────────────────────────────

@app.route("/api/network-scan", methods=["POST"])
@login_required
def api_network_scan():
    """Scan a subnet for live hosts. Returns list of discovered devices."""
    subnet = request.json.get("subnet", "")     # e.g. "10.0.0"  or  "192.168.1"
    ports_to_try = [80, 443, 22, 3389, 445, 8080, 8006, 5000, 9182]
    if not subnet:
        return jsonify({"error": "subnet required (e.g. 10.0.0)"}), 400

    # Strip trailing dot/zero if user passed full CIDR-ish string
    subnet = subnet.rstrip(".").rsplit(".", 1)[0] if subnet.count(".") == 3 else subnet.rstrip(".")

    results = []
    results_lock = threading.Lock()

    def probe(last_octet):
        host = f"{subnet}.{last_octet}"
        open_ports = []
        hostname = ""
        for port in ports_to_try:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.4)
                if s.connect_ex((host, port)) == 0:
                    open_ports.append(port)
                s.close()
            except Exception:
                pass
        if not open_ports:
            return
        try:
            hostname = socket.gethostbyaddr(host)[0]
        except Exception:
            hostname = ""
        # Detect likely type from open ports
        tags = []
        if 9182 in open_ports: tags.append("noc-agent")
        if 3389 in open_ports: tags.append("windows")
        if 22 in open_ports:   tags.append("linux")
        if 8006 in open_ports: tags.append("proxmox")
        if 5000 in open_ports: tags.append("synology")
        if 445 in open_ports:  tags.append("smb")
        if 32400 in open_ports: tags.append("plex")

        with results_lock:
            results.append({
                "ip":       host,
                "hostname": hostname,
                "ports":    open_ports,
                "tags":     tags,
                "known":    any(n.get("ip","").split(":")[0] == host for n in nodes),
            })

    threads = []
    for i in range(1, 255):
        t = threading.Thread(target=probe, args=(i,))
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=3)

    results.sort(key=lambda x: int(x["ip"].split(".")[-1]))
    log_event(f"Network scan of {subnet}.x — {len(results)} hosts found", "INFO")
    return jsonify({"subnet": subnet, "hosts": results})


# ─── RustDesk Launcher ───────────────────────────────────────────────────────

RUSTDESK_PATHS = [
    r"C:\Program Files\RustDesk\rustdesk.exe",
    r"C:\Program Files (x86)\RustDesk\rustdesk.exe",
    os.path.expanduser(r"~\AppData\Local\Programs\RustDesk\rustdesk.exe"),
    "/usr/bin/rustdesk",
    "/usr/local/bin/rustdesk",
    "/opt/rustdesk/rustdesk",
    "/snap/bin/rustdesk",
]

@app.route("/api/launch-rustdesk", methods=["POST"])
@login_required
def api_launch_rustdesk():
    """Launch RustDesk on the NOC server machine pointing at a target ID/IP."""
    target = request.json.get("target", "")   # RustDesk peer ID or IP
    if not target:
        return jsonify({"error": "target ID/IP required"}), 400

    exe = None
    for path in RUSTDESK_PATHS:
        if os.path.isfile(path):
            exe = path
            break

    if not exe:
        return jsonify({
            "error": "RustDesk not found",
            "searched": RUSTDESK_PATHS,
            "tip": "Install RustDesk or set the path in noc_settings.json → rustdesk_path",
        }), 404

    try:
        subprocess.Popen([exe, "--connect", target],
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        log_event(f"RustDesk launched → {target}", "INFO")
        return jsonify({"ok": True, "target": target, "exe": exe})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── RDP File Download ────────────────────────────────────────────────────────

@app.route("/api/server/<path:ip>/rdp")
@login_required
def api_rdp_file(ip):
    """Generate and return a .rdp file for the given server."""
    node = next((n for n in nodes if n.get("ip") == ip), None)
    if not node:
        return "Server not found", 404
    rdp_conn = next((c for c in node.get("connections", []) if c.get("type") == "RDP"), None)
    port = int(rdp_conn.get("port", 3389)) if rdp_conn else 3389
    name = node.get("name", ip).replace('"', '')
    content = "\r\n".join([
        f"full address:s:{ip}:{port}",
        "prompt for credentials:i:1",
        "desktopwidth:i:1920",
        "desktopheight:i:1080",
        "session bpp:i:32",
        "connection type:i:7",
        "networkautodetect:i:1",
        "bandwidthautodetect:i:1",
        "displayconnectionbar:i:1",
        "disable wallpaper:i:0",
        "allow font smoothing:i:1",
        "disableclipboardredirection:i:0",
        "redirectprinters:i:0",
        "smartsizing:i:0",
        "",
    ])
    safe_name = "".join(c for c in name if c.isalnum() or c in " _-")
    return content, 200, {
        "Content-Type": "application/octet-stream",
        "Content-Disposition": f'attachment; filename="{safe_name}.rdp"',
    }


# ─── App Settings ────────────────────────────────────────────────────────────

@app.route("/api/settings", methods=["GET", "POST"])
@login_required
def api_settings():
    """Read or write noc_settings.json."""
    global SCAN_INTERVAL, PING_TIMEOUT
    if request.method == "POST":
        data = request.json or {}
        # coerce numeric fields
        for key in ("scan_interval", "ping_timeout", "port", "disk_alert_pct",
                    "load_alert_pct", "load_alert_minutes", "cert_alert_days", "alert_after_fails",
                    "maint_reminder_hours"):
            if key in data:
                try:
                    data[key] = int(data[key])
                except (ValueError, TypeError):
                    pass
        # The password is changed only through new_pass + current_pass, and stored as a hash
        for key in ("auth_pass", "auth_pass_hash", "auth_pass_set", "is_owner"):
            data.pop(key, None)
        if not data.get("secret_key"):
            data.pop("secret_key", None)     # empty = keep the current one
        new_pass = str(data.pop("new_pass", "") or "")
        current_pass = str(data.pop("current_pass", "") or "")
        if "auth_user" in data:
            data["auth_user"] = str(data["auth_user"] or "").strip()
            if not data["auth_user"]:
                return jsonify({"error": "The username cannot be empty"}), 400
        if new_pass or (data.get("auth_user") and data["auth_user"] != str(_cfg.get("auth_user") or AUTH_USER)):
            owner = users.get(noc_users.OWNER_ID)
            if g.user["id"] != noc_users.OWNER_ID:
                return jsonify({"error": "Only the owner can change the owner's login"}), 403
            problem = _confirm_password(owner, current_pass)
            if problem:
                return problem
            if any(u["name"].lower() == str(data.get("auth_user", "")).lower() for u in users.all()[1:]):
                return jsonify({"error": "That username is already used"}), 400
        if new_pass:
            if len(new_pass) < MIN_PASSWORD_LEN:
                return jsonify({"error": f"The new password needs at least {MIN_PASSWORD_LEN} characters"}), 400
            data["auth_pass_hash"] = generate_password_hash(new_pass)
        try:
            # Keep settings the dialog does not show instead of dropping them
            data = {**_load_app_settings(), **data}
            if new_pass:
                data.pop("auth_pass", None)      # the old plain password is not kept
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            _cfg.update(data)
            if new_pass:
                _cfg.pop("auth_pass", None)
                log_event(f"Login password changed from {_visitor()}", "INFO")
                sign_in(users.get(noc_users.OWNER_ID))       # this window stays signed in, others do not
            # apply runtime-safe values immediately (no restart needed)
            SCAN_INTERVAL = data.get("scan_interval", SCAN_INTERVAL)
            PING_TIMEOUT  = data.get("ping_timeout",  PING_TIMEOUT)
            log_event("App settings saved", "INFO")
            return jsonify({"ok": True})
        except IOError as e:
            return jsonify({"error": str(e)}), 500
    # GET — return current file contents, filling in defaults for any missing keys
    cfg = {}
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            pass
    cfg.setdefault("title",         APP_NAME)
    cfg.setdefault("auth_user",     AUTH_USER)
    cfg.setdefault("scan_interval", SCAN_INTERVAL)
    cfg.setdefault("ping_timeout",  PING_TIMEOUT)
    cfg.setdefault("rdp_button",    "file")
    cfg.setdefault("header_links",  DEFAULT_HEADER_LINKS)
    cfg.setdefault("disk_alert_pct", 90)
    cfg.setdefault("load_alert_pct", 90)
    cfg.setdefault("load_alert_minutes", 10)
    cfg.setdefault("cert_alert_days", 14)
    cfg.setdefault("alert_after_fails", 2)
    cfg.setdefault("maint_reminder_hours", 24)
    cfg.setdefault("show_calendar", False)
    cfg.setdefault("port",          int(_cfg.get("port", 8082)))
    # never send the password (or its hash) back to the browser
    has_plain = bool(cfg.pop("auth_pass", None))
    has_hash = bool(cfg.pop("auth_pass_hash", None))
    cfg["auth_pass_set"] = has_plain or has_hash
    cfg.pop("secret_key", None)      # with this key anybody could make a sign-in without a password or 2FA
    cfg["is_owner"] = g.user["id"] == noc_users.OWNER_ID
    return jsonify(cfg)





@app.route("/api/cameras", methods=["GET", "POST"])
@login_required
def api_cameras():
    """Read or write the camera list (noc_cameras.json)."""
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        cams = data.get("cameras")
        if not isinstance(cams, list):
            return jsonify({"error": "cameras must be a list"}), 400
        cleaned = []
        for c in cams:
            if not isinstance(c, dict):
                continue
            text = {k: str(c.get(k) or "").strip()
                    for k in ("id", "name", "group", "type", "url", "snapshot", "notes")}
            if not text["name"]:
                continue
            for key in ("url", "snapshot"):
                # These end up in links, iframes and images: web addresses only
                if text[key] and not text[key].lower().startswith(("http://", "https://")):
                    return jsonify({"error": f"{text['name']}: the {key} must start with http:// or https://"}), 400
            cleaned.append({
                **text,
                "id":    text["id"] if re.fullmatch(r"[A-Za-z0-9_-]{1,32}", text["id"]) else uuid.uuid4().hex[:8],
                "group": text["group"] or "Cameras",
                "type":  text["type"] if text["type"] in CAMERA_TYPES else "iframe",
            })
        if save_cameras(cleaned):
            log_event(f"Cameras saved — {len(cleaned)} configured", "INFO")
            return jsonify({"ok": True, "cameras": cleaned})
        return jsonify({"error": "Failed to save cameras"}), 500
    return jsonify({"cameras": load_cameras()})


# ─── Main ────────────────────────────────────────────────────────────────────

def main(options=None):
    options = options if options is not None else _parse_bind_args()
    if getattr(options, "reset_2fa", None):
        user = users.by_name(options.reset_2fa)
        if not user:
            raise SystemExit(f"There is no login named {options.reset_2fa}")
        users.turn_off_2fa(user["id"])
        print(f"Two-step sign-in is off for {user['name']}. Sign in with the password and turn it on again.")
        return
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except OSError:
        pass  # status file directory unavailable on this platform — non-fatal
    load_config()
    load_sms_config()
    _load_maintenance()
    _start_history()
    log_event(f"{APP_NAME} v{APP_VERSION} starting — {len(nodes)} nodes configured", "INFO")

    # Start scanner in background thread
    scanner = threading.Thread(target=scan_loop, daemon=True)
    scanner.start()

    network.load()
    threading.Thread(target=network.loop, daemon=True).start()

    if _ip_setting("share_scan_hosts"):
        threading.Thread(target=share_scan_loop, daemon=True).start()

    app.run(host=options.host, port=options.port, debug=False, threaded=True)


if __name__ == "__main__":
    main(_startup_options)
