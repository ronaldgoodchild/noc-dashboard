"""
REGTeches NOC Dashboard - Desktop edition 3
Shows the web edition in its own Windows window and adds what only a desktop program can do:
open and map network shares, start Remote Desktop / SSH, and sound an alarm when a server goes down.

First start asks: watch servers from this PC, or connect to a NOC that is already running.
Author: Ronald Goodchild - REGTeches
"""
import argparse
import ctypes
import functools
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

APP_VERSION = "3.1.0"
APP_NAME = "REGTeches NOC Dashboard"
LOCAL_PORT = 47082          # fixed, so the page keeps its saved theme and "Got it" list
HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLE = getattr(sys, "_MEIPASS", None)
PROGRAM_DIR = os.path.dirname(os.path.abspath(sys.executable)) if BUNDLE else HERE
DATA_DIR = os.environ.get("NOC_DESKTOP_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "REGTeches", "NOC Dashboard")
CONFIG_FILE = os.path.join(DATA_DIR, "desktop.json")

DEFAULT_PORTS = {"FTP": 21, "RDP": 3389, "SSH": 22, "Telnet": 23, "HTTP": 80, "HTTPS": 443}


# ─── Settings ────────────────────────────────────────────────────────────────

def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def resource(name):
    """A file that ships with the program."""
    return os.path.join(BUNDLE or HERE, name)


# ─── Checks on everything the page asks for ──────────────────────────────────

def clean_host(value):
    """Host name or IP without a port. Only characters a host can have, so it is safe on a command line."""
    host = str(value or "").strip()
    try:
        return str(ipaddress.ip_address(host.strip("[]")))
    except ValueError:
        pass
    host = host.split(":")[0]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,252}", host):
        raise ValueError(f"Not a valid address: {str(value)[:60]!r}")
    return host


def clean_port(value, default=0):
    try:
        port = int(value or default)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        raise ValueError("The port must be a number from 1 to 65535.")
    return port


def clean_share(value):
    """Share name, with folders below it if given. Empty = the list of shares on that server."""
    share = str(value or "").strip().replace("/", "\\").strip("\\")
    parts = share.split("\\") if share else []
    if any(p in ("", ".", "..") or re.search(r'[\x00-\x1f:*?"<>|]', p) for p in parts):
        raise ValueError(f"Not a valid share name: {share[:60]!r}")
    return share


def unc_path(host, share=""):
    host = clean_host(host)
    if ":" in host:          # Windows writes IPv6 addresses in share paths this way
        host = host.replace(":", "-") + ".ipv6-literal.net"
    share = clean_share(share)
    return f"\\\\{host}\\{share}" if share else f"\\\\{host}"


def clean_url(value):
    """Address typed by the user -> list of addresses to try."""
    text = str(value or "").strip()
    if not text:
        raise ValueError("Type the address of the NOC first.")
    tries = [text] if "://" in text else [f"https://{text}", f"http://{text}"]
    try:
        parts = urlsplit(tries[0])
        ok = parts.scheme in ("http", "https") and parts.hostname and "@" not in parts.netloc and parts.port != 0
    except ValueError:
        ok = False
    if not ok or re.search(r"\s", text):
        raise ValueError("That address does not look right. Example: http://192.168.1.50:8082")
    return [origin(t) for t in tries]


def origin(url):
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}".lower()


def find_noc(address):
    """Return the base address of a running NOC, or raise ValueError with a plain reason."""
    context = ssl._create_unverified_context()     # only a check; the window itself verifies certificates
    reason = "no answer"
    for base in clean_url(address):
        request = urllib.request.Request(base + "/login", headers={"User-Agent": "Mozilla/5.0 NOC-Desktop"})
        try:
            with urllib.request.urlopen(request, timeout=8, context=context) as reply:
                if "NOC" in reply.read(200_000).decode("utf-8", "replace"):
                    return origin(reply.geturl())
                reason = "something answers there, but it is not a NOC"
        except urllib.error.HTTPError as e:
            reason = f"it answered with error {e.code}"
        except (OSError, ValueError) as e:
            reason = str(getattr(e, "reason", e))
    raise ValueError(f"No NOC found at {address}: {reason}")


# ─── Server list of desktop edition 2 ────────────────────────────────────────

def convert_old_nodes(old):
    """Server list of desktop edition 2 (noc_config.json) -> the web edition's format.

    The web edition keeps the login of a server in shares[0] (no name), so named shares move one place up.
    """
    result = []
    for item in old if isinstance(old, list) else (old or {}).get("nodes", []):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        node = {"group": "Servers", "description": "", "ip": "", "manage_url": "", "manage_label": "Manage",
                "tags": [], "hosts": [], "mac": "", "notes": "", **{k: v for k, v in item.items() if v is not None}}
        shares = [s for s in node.get("shares") or [] if isinstance(s, dict)]
        if shares and shares[0].get("name"):
            login = next((s for s in shares if s.get("user")), {})
            shares.insert(0, {"user": login.get("user", ""), "pass": login.get("pass", "")})
        node["shares"] = shares
        result.append(node)
    return result


def merge_nodes(current, new):
    """Add the servers that are not in the list yet. Returns how many were added."""
    known = {(n.get("name"), n.get("ip")) for n in current}
    fresh = [n for n in new if (n.get("name"), n.get("ip")) not in known]
    current.extend(fresh)
    return len(fresh)


# ─── Windows ─────────────────────────────────────────────────────────────────

class _NetResource(ctypes.Structure):
    _fields_ = [("scope", ctypes.c_uint32), ("type", ctypes.c_uint32), ("display", ctypes.c_uint32),
                ("usage", ctypes.c_uint32), ("local", ctypes.c_wchar_p), ("remote", ctypes.c_wchar_p),
                ("comment", ctypes.c_wchar_p), ("provider", ctypes.c_wchar_p)]


def connect_share(path, user="", password="", drive=None):
    """Sign in to a share, on a drive letter if given. Windows asks for a login itself when it needs one.

    Uses the Windows API instead of `net use`, so the password never appears on a command line.
    """
    interactive, remember = 0x8, 0x1
    target = _NetResource(type=1, local=drive, remote=path)
    return ctypes.windll.mpr.WNetAddConnection2W(ctypes.byref(target), password if user else None, user or None,
                                                 interactive | (remember if drive else 0))


def free_drive_letter():
    import winreg
    in_use = ctypes.windll.kernel32.GetLogicalDrives()
    used = {chr(65 + i) for i in range(26) if in_use >> i & 1}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Network") as key:    # mapped, but not connected now
            for i in range(winreg.QueryInfoKey(key)[0]):
                used.add(winreg.EnumKey(key, i).upper())
    except OSError:
        pass
    return next((f"{c}:" for c in "ZYXWVUTSRQPONMLKJIHGFED" if c not in used), None)


def quiet_subprocesses():
    """The web part starts ping.exe all the time; without this every ping would flash a black window."""
    class QuietPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            if not kwargs.get("creationflags"):
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)
    subprocess.Popen = QuietPopen


def message(text):
    ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x40)


def already_running(wait=0):
    """True if another window of this program is open (it is brought to the front)."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    name = "REGTeches-NOC-" + re.sub(r"\W", "_", DATA_DIR)[-180:]
    end = time.time() + wait
    while True:
        handle = kernel.CreateMutexW(None, False, name)     # Windows keeps it until the program ends
        if ctypes.get_last_error() != 183:                  # 183: it already exists
            return False
        kernel.CloseHandle(ctypes.c_void_p(handle))
        if time.time() >= end:
            break
        time.sleep(0.3)
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    window = user.FindWindowW(None, APP_NAME)
    if window:
        user.ShowWindow(ctypes.c_void_p(window), 9)
        user.SetForegroundWindow(ctypes.c_void_p(window))
    return True


# ─── Other programs, started from the Desktop menu ───────────────────────────

TOOL_TYPES = (".exe", ".lnk", ".bat", ".cmd", ".py", ".pyw")


def clean_tools(found):
    """Usable entries of a tool list: [{"name", "path"}]."""
    return [{"name": str(t.get("name") or os.path.splitext(os.path.basename(t["path"]))[0])[:60], "path": t["path"]}
            for t in (found if isinstance(found, list) else [])
            if isinstance(t, dict) and isinstance(t.get("path"), str) and os.path.isabs(t["path"])
            and t["path"].lower().endswith(TOOL_TYPES)]


def start_tool(path):
    if not os.path.isfile(path):
        raise ValueError(f"Cannot find {path}")
    if path.lower().endswith((".py", ".pyw")):
        # .exe: a py.bat earlier on the PATH would get the file name wrong
        python = next((p for p in map(shutil.which, ("py.exe", "python.exe")) if p), None)
        if not python:
            raise ValueError("Python is not installed on this PC.")
        # Not the settings of the Python inside this program: the tool runs with its own
        env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI", "PYTHON", "TCL_", "TK_"))}
        subprocess.Popen([python, path], cwd=os.path.dirname(path), env=env,
                         creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        os.startfile(path, cwd=os.path.dirname(path))


# ─── The web edition inside this program ─────────────────────────────────────

class LocalNoc:
    """Runs the web edition on this PC only (127.0.0.1), with its own data folder."""

    def __init__(self, data_dir=DATA_DIR, port=LOCAL_PORT):
        self.data_dir, self.port = data_dir, port
        self.web, self.base = None, None
        self.key = secrets.token_urlsafe(32)

    def servers(self):
        found = read_json(os.path.join(self.data_dir, "noc_servers.json"), [])
        return found.get("nodes", []) if isinstance(found, dict) else found

    def import_old(self, path):
        """Take over the server list (and alert settings) of desktop edition 2. Returns how many servers."""
        new = convert_old_nodes(read_json(path, {}))
        if not new:
            raise ValueError("There are no servers in that file.")
        if self.web:
            count = merge_nodes(self.web.nodes, new)
            self.web.save_config()
            return count
        current = self.servers()
        count = merge_nodes(current, new)
        write_json(os.path.join(self.data_dir, "noc_servers.json"), current)
        alerts = os.path.join(self.data_dir, "noc_sms.json")
        old_alerts = read_json(os.path.join(os.path.dirname(path), "noc_sms_config.json"), None)
        if isinstance(old_alerts, dict) and not os.path.exists(alerts):
            write_json(alerts, old_alerts)
        return count

    def start(self):
        if self.base:
            return self.base
        os.makedirs(self.data_dir, exist_ok=True)
        os.environ["NOC_DATA_DIR"] = self.data_dir
        if not BUNDLE:
            sys.path.insert(0, os.path.join(os.path.dirname(HERE), "web"))
        import noc_web
        from flask import abort, redirect, request
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        # Cookies are shared between ports, so use a name no other program on this PC has
        noc_web.app.config.update(SESSION_COOKIE_NAME="noc_desktop", SESSION_COOKIE_SAMESITE="Lax")

        @noc_web.app.route("/desktop-login")
        def desktop_login():
            """The window signs itself in with a key that only this run of the program knows."""
            if not secrets.compare_digest(request.args.get("key", "").encode(), self.key.encode()):
                abort(403)
            noc_web.sign_in(noc_web.users.get("owner"))
            return redirect("/")

        port = self._free_port()
        failed = []

        def run():
            try:
                noc_web.main(argparse.Namespace(host="127.0.0.1", port=port))
            except BaseException as e:     # SystemExit too: the server ends that way when the port is taken
                failed.append(e)
        threading.Thread(target=run, daemon=True).start()
        end = time.time() + 20
        while time.time() < end and not failed:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                self.web, self.base = noc_web, f"http://127.0.0.1:{port}"
                return self.base
            except OSError:
                time.sleep(0.1)
        raise RuntimeError(f"The NOC could not start on this PC. {failed[0] if failed else 'It took too long.'}")

    def _free_port(self):
        for port in (self.port, 0):
            with socket.socket() as s:
                try:
                    s.bind(("127.0.0.1", port))
                    return s.getsockname()[1]
                except OSError:
                    continue
        raise RuntimeError("No free network port on this PC.")


# ─── What the page may ask this program to do ────────────────────────────────

def answer(choosing=False):
    """Every call answers {ok, error, ...}, and only works from the page it is meant for."""
    def wrap(function):
        @functools.wraps(function)
        def call(self, *args):
            try:
                self._check(choosing)
                return {"ok": True, **(function(self, *args) or {})}
            except Exception as e:
                return {"ok": False, "error": str(e) or type(e).__name__}
        return call
    return wrap


class Bridge:
    """Available in the page as window.pywebview.api (names starting with _ are not)."""

    def __init__(self, config, local):
        self._config, self._local = config, local
        self._window, self._base, self._choosing = None, None, False
        self._last_alarm = 0

    def _check(self, choosing):
        if choosing:
            if not self._choosing:
                raise PermissionError("Not available here.")
        elif self._choosing or not self._base or origin(self._window.get_current_url()) != self._base:
            raise PermissionError("Only the NOC page can do that.")

    def _save(self):
        write_json(CONFIG_FILE, self._config)

    # ── Start page ──
    def _choose(self, error=""):
        old = os.path.join(PROGRAM_DIR, "noc_config.json")
        data = {"version": APP_VERSION, "error": error, "url": self._config.get("url", ""),
                "old": old if os.path.isfile(old) else "", "servers": len(self._local.servers())}
        with open(resource("start.html"), encoding="utf-8") as f:
            page = f.read().replace("/*DATA*/null", json.dumps(data).replace("<", "\\u003c"))
        self._choosing, self._base = True, None
        self._window.load_html(page)

    def _open_noc(self):
        """Open what the settings say; ask when there is nothing yet or the NOC cannot be reached."""
        try:
            if self._config.get("mode") == "local":
                base = self._local.start()
                page = f"{base}/desktop-login?key={self._local.key}"
            elif self._config.get("mode") == "remote":
                base = find_noc(self._config.get("url"))
                page = base + "/"
            else:
                return self._choose()
        except Exception as e:
            return self._choose(str(e))
        self._choosing, self._base = False, base
        self._window.load_url(page)

    @answer(choosing=True)
    def pick_old_list(self):
        import webview
        found = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("Server list (*.json)",))
        return {"path": found[0] if found else ""}

    @answer(choosing=True)
    def use_local(self, old_list):
        if old_list:
            self._local.import_old(str(old_list))
        self._config["mode"] = "local"
        self._save()
        threading.Thread(target=self._open_noc, daemon=True).start()

    @answer(choosing=True)
    def use_remote(self, address):
        self._config.update(mode="remote", url=find_noc(address))
        self._save()
        if self._local.base:      # stop watching from this PC, or both would send alerts
            command = [sys.executable] if BUNDLE else [sys.executable, os.path.abspath(__file__)]
            subprocess.Popen([*command, "--restarted"], env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
            threading.Timer(0.3, self._window.destroy).start()
        else:
            threading.Thread(target=self._open_noc, daemon=True).start()

    # ── NOC pages ──
    @answer()
    def info(self):
        return {"version": APP_VERSION, "mode": self._config.get("mode"), "base": self._base,
                "data": self._local.data_dir, "sound": self._config.get("sound", True)}

    @answer()
    def change_noc(self):
        threading.Thread(target=self._choose, daemon=True).start()

    @answer()
    def set_sound(self, on):
        self._config["sound"] = bool(on)
        self._save()

    @answer()
    def full_screen(self):
        self._window.toggle_fullscreen()

    @answer()
    def open_page(self, path):
        """A report of this NOC, in a second window."""
        import webview
        path = str(path)
        if not path.startswith("/") or path.startswith("//") or "\\" in path:
            raise ValueError("Not a page of this NOC.")
        webview.create_window("NOC Report", self._base + path, width=1100, height=850, background_color="#0a0f1a")

    @answer()
    def alarm(self, test=False):
        if not test and (not self._config.get("sound", True) or time.time() - self._last_alarm < 5):
            return
        self._last_alarm = time.time()

        def beep():
            import winsound
            for tone in (3000, 2200, 1500):
                winsound.Beep(tone, 400)
        threading.Thread(target=beep, daemon=True).start()

    @answer()
    def connect(self, kind, host, port):
        """Start the Windows program for a connection: Remote Desktop, SSH, Telnet, FTP or the web browser."""
        kind = str(kind)
        if kind not in DEFAULT_PORTS:
            raise ValueError(f"{kind[:20]} cannot be opened from here.")
        host, port = clean_host(host), clean_port(port, DEFAULT_PORTS[kind])
        shown = f"[{host}]" if ":" in host else host
        if kind == "RDP":
            subprocess.Popen(["mstsc", f"/v:{shown}:{port}"])
        elif kind in ("SSH", "Telnet"):
            command = f"ssh -p {port} {host}" if kind == "SSH" else f"telnet {host} {port}"
            subprocess.Popen(["cmd", "/k", command], creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            os.startfile(f"{kind.lower()}://{shown}{'' if port == DEFAULT_PORTS[kind] else f':{port}'}")

    # ── Other programs. The page names an entry of the list, never a file ──
    def _tools(self):
        if "tools" not in self._config:      # first time: a list that was put next to the program
            self._config["tools"] = clean_tools(read_json(os.path.join(PROGRAM_DIR, "noc_tools.json"), []))
            if self._config["tools"]:
                self._save()
        return clean_tools(self._config["tools"])

    @answer()
    def tools(self):
        return {"tools": [{"name": t["name"], "found": os.path.isfile(t["path"])} for t in self._tools()]}

    @answer()
    def run_tool(self, name):
        tool = next((t for t in self._tools() if t["name"] == name), None)
        if not tool:
            raise ValueError("That program is not in the list any more.")
        start_tool(tool["path"])

    @answer()
    def add_tool(self):
        import webview
        found = self._window.create_file_dialog(webview.FileDialog.OPEN,
                                                file_types=("Programs (*.exe;*.lnk;*.bat;*.cmd;*.py;*.pyw)",))
        fresh = clean_tools([{"path": found[0]}] if found else [])
        if fresh:
            self._config["tools"] = [t for t in self._tools() if t["name"] != fresh[0]["name"]] + fresh
            self._save()

    @answer()
    def remove_tool(self, name):
        self._config["tools"] = [t for t in self._tools() if t["name"] != name]
        self._save()

    @answer()
    def open_data(self):
        """The folder with the server list, the event log and the backups."""
        if self._config.get("mode") != "local":
            raise ValueError("The data is on the NOC this window is connected to.")
        os.startfile(self._local.data_dir)

    @answer()
    def copy_share(self, host, share):
        path = unc_path(host, share)
        subprocess.run(["clip"], input=path.encode("utf-16"), check=True, timeout=5)
        return {"path": path}

    @answer()
    def rustdesk(self, target):
        target = re.sub(r"\s", "", str(target))
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:@-]{0,119}", target):
            raise ValueError("Not a valid RustDesk ID.")
        for folder in (os.environ.get("ProgramFiles", ""), os.environ.get("LOCALAPPDATA", "")):
            program = os.path.join(folder, "RustDesk", "rustdesk.exe")
            if os.path.isfile(program):
                subprocess.Popen([program, "--connect", target])
                return
        raise ValueError("RustDesk is not installed on this PC.")

    @answer()
    def open_share(self, host, share, user, password):
        path = unc_path(host, share)
        if user and share:
            code = connect_share(path, str(user), str(password or ""))
            if code == 1223:
                raise ValueError("Cancelled.")
            if code not in (0, 1219):      # 1219: already connected to that server with another login
                raise ValueError(f"Could not sign in to {path}: {ctypes.FormatError(code).strip()}")
        try:
            os.startfile(path)
        except OSError as e:
            raise ValueError(f"Could not open {path}: {e.strerror or e}") from e

    @answer()
    def map_drive(self, host, share, user, password):
        if not clean_share(share):
            raise ValueError("Type the name of the share first.")
        path, drive = unc_path(host, share), free_drive_letter()
        if not drive:
            raise ValueError("No free drive letter on this PC.")
        code = connect_share(path, str(user or ""), str(password or ""), drive)
        if code:
            raise ValueError("Cancelled." if code == 1223 else
                             f"Could not map {path}: {ctypes.FormatError(code).strip()}")
        os.startfile(drive + "\\")
        return {"drive": drive}


# ─── Start ───────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description=f"{APP_NAME} (desktop) {APP_VERSION}")
    parser.add_argument("--restarted", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--debug-port", type=int, help=argparse.SUPPRESS)
    # A program without a console has no output at all, which some libraries do not expect
    sys.stdout = sys.stdout or open(os.devnull, "w", encoding="utf-8")
    sys.stderr = sys.stderr or open(os.devnull, "w", encoding="utf-8")
    options = parser.parse_args()
    if sys.platform != "win32":
        sys.exit("The desktop edition is for Windows. Use web/noc_web.py on other systems.")
    if already_running(wait=15 if options.restarted else 0):
        return
    try:
        import webview
    except ImportError:
        message("pywebview is missing. Run:\n\npip install -r desktop/requirements.txt")
        return
    quiet_subprocesses()
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("REGTeches.NOC.Desktop")
    webview.settings["ALLOW_DOWNLOADS"] = True
    if options.debug_port:
        webview.settings["REMOTE_DEBUGGING_PORT"] = options.debug_port

    config = read_json(CONFIG_FILE, {})
    bridge = Bridge(config, LocalNoc())
    window = webview.create_window(APP_NAME, html="<body style='background:#0a0f1a'></body>", js_api=bridge,
                                   width=1440, height=900, min_size=(420, 500), text_select=True, zoomable=True,
                                   maximized=config.get("maximized", False), background_color="#0a0f1a")
    bridge._window = window
    with open(resource("desktop.js"), encoding="utf-8") as f:
        script = f.read()

    def loaded():
        if bridge._base and origin(window.get_current_url()) == bridge._base:
            window.evaluate_js(script)

    def remember(maximized):
        if config.get("maximized", False) != maximized:
            config["maximized"] = maximized
            bridge._save()

    def first():
        window.events.loaded.wait(20)     # a page opened before the window is ready would be lost
        bridge._open_noc()

    window.events.loaded += loaded
    window.events.maximized += lambda: remember(True)
    window.events.restored += lambda: remember(False)
    window.events.closed += lambda: [w.destroy() for w in list(webview.windows) if w is not window]
    try:
        webview.start(first, private_mode=False, storage_path=os.path.join(DATA_DIR, "window"),
                      icon=resource("noc_icon.ico"))
    except Exception as e:
        message(f"The window could not open.\n\n{e}\n\nInstall the Microsoft Edge WebView2 Runtime and try again.")


if __name__ == "__main__":
    main()
