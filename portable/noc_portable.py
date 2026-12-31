"""
REGTeches NOC Portable — runs the NOC web dashboard on this PC and opens it in the browser.

Ronald Goodchild / REGTeches — Bay Area Tech

The web edition (../web/noc_web.py) runs inside this program.
Everything it saves (server list, settings, login, history, logs) goes into the
NOC-Data folder next to the EXE, so the whole folder can be copied to a USB stick or
another PC and keeps working.

Run from source:   py -3.13 portable/noc_portable.py      (pip install -r portable/requirements.txt)
Build the EXE:     py -3.13 portable/build_portable.py
"""
import argparse
import ctypes
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
import zipfile
from datetime import datetime

APP_NAME = "REGTeches NOC Portable"
APP_VERSION = "1.2.0"
COMPANY = "REGTeches"
AUTHOR = "Ronald Goodchild"

FROZEN = getattr(sys, "frozen", False)
BUNDLE = getattr(sys, "_MEIPASS", None)
HERE = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
REPO = os.path.dirname(HERE)          # from source: the web edition and the icons live next door
DATA_DIR = os.environ.get("NOC_DATA_DIR") or os.path.join(HERE, "NOC-Data")
LAUNCHER_FILE = os.path.join(DATA_DIR, "portable.json")
LAUNCHER_LOG = os.path.join(DATA_DIR, "portable.log")
DATA_FILES = ("noc_servers.json", "noc_settings.json", "noc_cameras.json", "noc_calendar.json", "noc_maintenance.json",
              "noc_sms.json", "noc_speedtest.json", "noc_history.db", "noc_users.json", "noc_network.json")

DEFAULTS = {"port": 8082, "lan": True, "open_browser": True}
TEST_TAG = "test-server"          # first-run sample devices carry this tag so they can be removed in one go

# Colours: REGTeches dark + blue
BG, PANEL, BLUE, BLUE_HOVER, TEXT, MUTED, GREEN, RED = (
    "#0f1623", "#172234", "#1f6feb", "#388bfd", "#e6edf3", "#8b949e", "#3fb950", "#f85149")


# ─── Helpers ─────────────────────────────────────────────────────────────────

def resource(name):
    return os.path.join(BUNDLE, name) if BUNDLE else os.path.join(REPO, "desktop", name)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_launcher_settings():
    cfg = dict(DEFAULTS)
    cfg.update(read_json(LAUNCHER_FILE, {}))
    try:
        cfg["port"] = int(cfg["port"])
        if not 1 <= cfg["port"] <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        cfg["port"] = DEFAULTS["port"]
    return cfg


def log(text):
    try:
        with open(LAUNCHER_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError:
        pass


def lan_ip():
    """The address other devices on the network use to reach this PC (no traffic is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 80))       # TEST-NET address: only picks the outgoing interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def default_gateway():
    """The router this PC uses (for the sample "Router" card), or "" if it cannot be found."""
    if sys.platform != "win32":
        return ""
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            "(Get-NetRoute -DestinationPrefix 0.0.0.0/0 -ErrorAction SilentlyContinue | "
                            "Sort-Object RouteMetric | Select-Object -First 1).NextHop"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        gw = r.stdout.strip()
        socket.inet_aton(gw)
        return "" if gw.startswith("0.") else gw
    except Exception:
        return ""


def test_servers(port):
    """Sample devices so a new user sees cards, graphs and an outage right away."""
    def node(group, name, ip, desc, conns, notes="", color="#3b82f6", url="", label="", fav=False):
        return {"group": group, "name": name, "ip": ip, "description": desc,
                "connections": [{"type": t, "port": p} for t, p in conns],
                "manage_url": url, "manage_label": label, "tags": [TEST_TAG], "mac": "", "api_key": "",
                "icon": "", "show_sysmon": False, "card_color": color, "favorite": fav,
                "notes": notes or "Test server - delete it (or use Remove Test Servers) and add your own.",
                "shares": [], "hosts": []}
    nodes = [node("Desktops", "This PC", "127.0.0.1", "The PC running NOC Portable",
                  [("HTTP", port)], color="#22c55e", url=f"http://127.0.0.1:{port}/console",
                  label="Dashboard", fav=True)]
    gw = default_gateway()
    if gw:
        nodes.append(node("Network", "Router (gateway)", gw, "This PC's default gateway",
                          [("HTTP", 80)], color="#0d9488", url=f"http://{gw}", label="Router UI", fav=True))
    nodes += [
        node("Internet", "Google DNS", "8.8.8.8", "Public DNS - checks the internet link", [("DNS", 53)]),
        node("Internet", "Cloudflare DNS", "1.1.1.1", "Public DNS + HTTPS", [("DNS", 53), ("HTTPS", 443)],
             color="#f97316"),
        node("Internet", "Quad9 DNS", "9.9.9.9", "Public DNS", [("DNS", 53)], color="#a855f7"),
        node("Websites", "Example.com", "example.com", "A public website (HTTPS check)", [("HTTPS", 443)],
             color="#6366f1", url="https://example.com", label="Open site"),
        node("Servers", "Offline Example", "192.0.2.10", "Never answers - shows what an outage looks like",
             [("HTTP", 80)], color="#ef4444",
             notes="Test server on a reserved address that never answers, so you can see a DOWN card."),
    ]
    return nodes


def seed_test_servers(port):
    path = os.path.join(DATA_DIR, "noc_servers.json")
    if os.path.isfile(path):
        return False
    write_json(path, test_servers(port))
    log("First run: wrote sample test servers")
    return True


def port_in_use(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return True
    except OSError:
        return False


def message(text, error=False):
    try:
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x10 if error else 0x40)
    except Exception:
        print(text)


def quiet_subprocesses():
    """The NOC runs ping.exe constantly; without this each ping would flash a console window."""
    if sys.platform != "win32":
        return

    class QuietPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            if not kwargs.get("creationflags"):
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)
    subprocess.Popen = QuietPopen


def redirect_output():
    """A windowed EXE has no console: send print()/tracebacks to NOC-Data\\portable.log."""
    if FROZEN or sys.stdout is None:
        try:
            stream = open(LAUNCHER_LOG, "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = stream
        except OSError:
            pass


# ─── The NOC server ──────────────────────────────────────────────────────────

class NocServer:
    def __init__(self, port, lan):
        self.port, self.lan = port, lan
        self.web = None
        self.error = None

    @property
    def local_url(self):
        return f"http://127.0.0.1:{self.port}"

    @property
    def lan_url(self):
        return f"http://{lan_ip()}:{self.port}"

    def start(self, timeout=25):
        os.makedirs(DATA_DIR, exist_ok=True)
        os.environ["NOC_DATA_DIR"] = DATA_DIR
        seed_test_servers(self.port)
        if not BUNDLE:
            sys.path.insert(0, os.path.join(REPO, "web"))
        import noc_web
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        # Cookies are shared between ports on one host: use a name the live NOC does not use
        noc_web.app.config.update(SESSION_COOKIE_NAME="noc_portable", SESSION_COOKIE_SAMESITE="Lax")
        self.web = noc_web
        host = "0.0.0.0" if self.lan else "127.0.0.1"

        def run():
            try:
                noc_web.main(argparse.Namespace(host=host, port=self.port))
            except BaseException as e:      # SystemExit too: werkzeug exits that way if the port is taken
                self.error = e
                log(f"Server stopped: {e!r}\n{traceback.format_exc()}")
        threading.Thread(target=run, daemon=True, name="noc-web").start()

        end = time.time() + timeout
        while time.time() < end and self.error is None:
            if port_in_use(self.port):
                return
            time.sleep(0.15)
        raise RuntimeError(f"The NOC server did not start on port {self.port}. "
                           f"{self.error or 'It took too long.'}")

    def login(self):
        cfg = read_json(os.path.join(DATA_DIR, "noc_settings.json"), {})
        if cfg.get("auth_pass_hash") and not cfg.get("auth_pass"):
            return cfg.get("auth_user", "admin"), "(the password you set in Settings)"
        return cfg.get("auth_user", "admin"), cfg.get("auth_pass", "")

    def remove_test_servers(self):
        """Drop the sample devices from the running NOC (the NOC backs up its list first)."""
        keep = [n for n in self.web.nodes if TEST_TAG not in (n.get("tags") or [])]
        removed = len(self.web.nodes) - len(keep)
        if removed:
            self.web.nodes = keep
            self.web.save_config()
            self.web.log_event(f"NOC Portable: removed {removed} test servers", "INFO")
        return removed

    def node_count(self):
        try:
            return len(self.web.nodes)
        except Exception:
            return 0


# ─── Window ──────────────────────────────────────────────────────────────────

def run_window(server, cfg, first_run=False):
    import customtkinter as ctk

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    root = ctk.CTk(fg_color=BG)
    root.title(f"{APP_NAME} v{APP_VERSION}")
    root.geometry("560x710")
    root.minsize(520, 690)
    try:
        root.iconbitmap(resource("noc_icon.ico"))
    except Exception:
        pass

    def btn(parent, text, cmd, color=BLUE, hover=BLUE_HOVER, **kw):
        return ctk.CTkButton(parent, text=text, command=cmd, fg_color=color, hover_color=hover,
                             height=36, corner_radius=8, font=ctk.CTkFont(size=13, weight="bold"), **kw)

    # Header
    head = ctk.CTkFrame(root, fg_color=PANEL, corner_radius=0)
    head.pack(fill="x")
    ctk.CTkLabel(head, text="🛰️  REGTeches NOC Portable", text_color=TEXT,
                 font=ctk.CTkFont(size=20, weight="bold")).pack(anchor="w", padx=18, pady=(14, 0))
    ctk.CTkLabel(head, text=f"v{APP_VERSION}  •  web {getattr(server.web, 'APP_VERSION', '?')}  •  "
                            f"{AUTHOR}", text_color=MUTED).pack(anchor="w", padx=18, pady=(0, 12))

    # Status
    box = ctk.CTkFrame(root, fg_color=PANEL, corner_radius=10)
    box.pack(fill="x", padx=16, pady=(14, 8))
    status = ctk.CTkLabel(box, text="", text_color=GREEN, font=ctk.CTkFont(size=14, weight="bold"))
    status.pack(anchor="w", padx=14, pady=(10, 2))
    urls = ctk.CTkLabel(box, text="", text_color=TEXT, justify="left", font=ctk.CTkFont(family="Consolas", size=13))
    urls.pack(anchor="w", padx=14, pady=(0, 4))
    counts = ctk.CTkLabel(box, text="", text_color=MUTED, justify="left", anchor="w", wraplength=480)
    counts.pack(anchor="w", padx=14, pady=(0, 10))

    def refresh():
        if server.error:
            status.configure(text="🔴  Server stopped — see NOC-Data\\portable.log", text_color=RED)
        else:
            status.configure(text="🟢  NOC server running", text_color=GREEN)
        lines = f"This PC:   {server.local_url}"
        if server.lan:
            lines += f"\nNetwork:   {server.lan_url}"
        urls.configure(text=lines)
        counts.configure(text=f"📡 {server.node_count()} devices monitored\n📁 {DATA_DIR}")
        root.after(5000, refresh)

    # Buttons
    grid = ctk.CTkFrame(root, fg_color="transparent")
    grid.pack(fill="x", padx=16, pady=4)
    grid.columnconfigure((0, 1), weight=1)

    def open_dash():
        webbrowser.open(server.local_url + "/console")

    def copy_url():
        root.clipboard_clear()
        root.clipboard_append(server.lan_url if server.lan else server.local_url)
        status.configure(text="📋  Address copied", text_color=BLUE_HOVER)

    def show_login():
        user, pw = server.login()
        win = ctk.CTkToplevel(root, fg_color=BG)
        win.title("NOC login")
        win.geometry("380x190")
        win.transient(root)
        win.after(100, win.grab_set)
        ctk.CTkLabel(win, text="🔑  Dashboard login", text_color=TEXT,
                     font=ctk.CTkFont(size=16, weight="bold")).pack(pady=(14, 6))
        for label, value in (("Username", user), ("Password", pw)):
            row = ctk.CTkFrame(win, fg_color="transparent")
            row.pack(fill="x", padx=18, pady=3)
            ctk.CTkLabel(row, text=label, width=80, anchor="w", text_color=MUTED).pack(side="left")
            e = ctk.CTkEntry(row, width=170)
            e.insert(0, value)
            e.configure(state="readonly")
            e.pack(side="left", padx=4)
            btn(row, "📋", lambda v=value: (root.clipboard_clear(), root.clipboard_append(v)), width=40).pack(side="left")
        ctk.CTkLabel(win, text="Change it in the dashboard under ⚙️ Settings.", text_color=MUTED).pack(pady=8)

    def open_data():
        os.startfile(DATA_DIR)

    def import_data():
        from tkinter import filedialog, messagebox
        path = filedialog.askopenfilename(
            title="Pick a NOC backup zip or a noc_servers.json",
            filetypes=[("NOC backup or server list", "*.zip *.json"), ("All files", "*.*")])
        if not path:
            return
        if not messagebox.askyesno(APP_NAME, "Replace this NOC's data with the picked file?\n\n"
                                   "The current data is saved to NOC-Data\\backups first, "
                                   "and the program restarts."):
            return
        try:
            backup_data("pre-import")
            if path.lower().endswith(".zip"):
                with zipfile.ZipFile(path) as z:
                    names = [n for n in z.namelist() if os.path.basename(n) in DATA_FILES]
                    if not names:
                        raise ValueError("That zip has no NOC data files (noc_servers.json etc.).")
                    for n in names:
                        with z.open(n) as src, open(os.path.join(DATA_DIR, os.path.basename(n)), "wb") as dst:
                            shutil.copyfileobj(src, dst)
            else:
                nodes = read_json(path, None)
                if nodes is None:
                    raise ValueError("That file is not valid JSON.")
                shutil.copy2(path, os.path.join(DATA_DIR, "noc_servers.json"))
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Import failed:\n{e}")
            return
        restart()

    btn(grid, "🌐  Open Dashboard", open_dash).grid(row=0, column=0, sticky="ew", padx=4, pady=4)
    btn(grid, "📋  Copy Address", copy_url).grid(row=0, column=1, sticky="ew", padx=4, pady=4)
    btn(grid, "🔑  Show Login", show_login).grid(row=1, column=0, sticky="ew", padx=4, pady=4)
    btn(grid, "📁  Open Data Folder", open_data).grid(row=1, column=1, sticky="ew", padx=4, pady=4)
    btn(grid, "📥  Import Servers / Backup", import_data).grid(row=2, column=0, sticky="ew", padx=4, pady=4)
    btn(grid, "💾  Back Up Data Now", lambda: status.configure(
        text=f"💾  Saved {os.path.basename(backup_data('manual'))}", text_color=BLUE_HOVER)).grid(
        row=2, column=1, sticky="ew", padx=4, pady=4)

    def remove_tests():
        from tkinter import messagebox
        if not messagebox.askyesno(APP_NAME, "Remove all the sample test servers?\n\n"
                                   "Your own servers stay. The NOC saves a backup first."):
            return
        n = server.remove_test_servers()
        status.configure(text=f"🧹  Removed {n} test servers" if n else "🧹  No test servers left",
                         text_color=BLUE_HOVER)

    btn(grid, "🧹  Remove Test Servers", remove_tests).grid(row=3, column=0, sticky="ew", padx=4, pady=4)
    btn(grid, "📌  Hide to Tray", lambda: hide_to_tray()).grid(row=3, column=1, sticky="ew", padx=4, pady=4)

    # Options
    opts = ctk.CTkFrame(root, fg_color=PANEL, corner_radius=10)
    opts.pack(fill="x", padx=16, pady=(10, 6))
    ctk.CTkLabel(opts, text="⚙️  Options (saved; applied on restart)", text_color=TEXT,
                 font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=14, pady=(10, 4))
    row = ctk.CTkFrame(opts, fg_color="transparent")
    row.pack(fill="x", padx=14)
    ctk.CTkLabel(row, text="Port", text_color=MUTED).pack(side="left")
    port_var = ctk.StringVar(value=str(cfg["port"]))
    ctk.CTkEntry(row, textvariable=port_var, width=80).pack(side="left", padx=8)
    lan_var = ctk.BooleanVar(value=cfg["lan"])
    ctk.CTkCheckBox(opts, text="📶  Let other devices on the network open it", variable=lan_var).pack(
        anchor="w", padx=14, pady=4)
    open_var = ctk.BooleanVar(value=cfg["open_browser"])
    ctk.CTkCheckBox(opts, text="🚀  Open the browser when the program starts", variable=open_var).pack(
        anchor="w", padx=14, pady=(0, 10))

    def save_and_restart():
        from tkinter import messagebox
        try:
            port = int(port_var.get())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror(APP_NAME, "Port must be a number from 1 to 65535.")
            return
        write_json(LAUNCHER_FILE, {"port": port, "lan": lan_var.get(), "open_browser": open_var.get()})
        restart()

    bottom = ctk.CTkFrame(root, fg_color="transparent")
    bottom.pack(fill="x", padx=16, pady=(4, 12))
    btn(bottom, "🔄  Save & Restart", save_and_restart).pack(side="left", expand=True, fill="x", padx=4)
    btn(bottom, "⏹  Stop NOC & Exit", lambda: confirm_exit(), color="#8b1a1a", hover="#b62324").pack(
        side="left", expand=True, fill="x", padx=4)
    ctk.CTkLabel(root, text=f"© {datetime.now().year} {COMPANY} • {AUTHOR}", text_color=MUTED,
                 font=ctk.CTkFont(size=11)).pack(pady=(0, 8))

    def confirm_exit():
        from tkinter import messagebox
        if messagebox.askyesno(APP_NAME, "Stop the NOC server and exit?\n\n"
                               "Monitoring and alerts stop until you start it again."):
            quit_all()

    def restart():
        log("Restarting")
        args = [sys.executable] if FROZEN else [sys.executable, os.path.abspath(__file__)]
        subprocess.Popen(args + ["--wait-port", str(server.port)], cwd=HERE, close_fds=True)
        quit_all()

    # ── System tray: closing the window hides it; monitoring keeps running ──
    import queue
    calls = queue.Queue()          # tray menu runs on its own thread: hand work to Tk's thread
    tray = {"icon": None, "told": False}

    def pump():
        while not calls.empty():
            calls.get_nowait()()
        root.after(200, pump)

    def show_window():
        root.deiconify()
        root.lift()
        root.focus_force()

    def quit_all():
        if tray["icon"]:
            tray["icon"].stop()
        root.destroy()

    def start_tray():
        try:
            import pystray
            from PIL import Image
            image = Image.open(resource("noc_icon.png"))
            menu = pystray.Menu(
                pystray.MenuItem("🌐 Open Dashboard", lambda: calls.put(open_dash), default=True),
                pystray.MenuItem("🪟 Show Window", lambda: calls.put(show_window)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("⏹ Stop NOC && Exit", lambda: calls.put(quit_all)))
            tray["icon"] = pystray.Icon("REGTechesNOC", image, f"{APP_NAME} - port {server.port}", menu)
            tray["icon"].run_detached()
        except Exception as e:
            log(f"Tray icon unavailable: {e!r}")

    def hide_to_tray():
        if not tray["icon"]:
            root.iconify()
            return
        root.withdraw()
        if not tray["told"]:
            tray["told"] = True
            try:
                tray["icon"].notify("The NOC keeps monitoring. Right-click the tray icon to open or exit.",
                                    APP_NAME)
            except Exception:
                pass

    root.protocol("WM_DELETE_WINDOW", hide_to_tray)
    start_tray()
    pump()

    refresh()
    if first_run:
        root.after(600, show_login)     # first start: the password was just generated
    root.mainloop()


def backup_data(reason):
    """Zip the data files into NOC-Data\\backups (same layout as the NOC's own backups)."""
    folder = os.path.join(DATA_DIR, "backups")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"backup_{datetime.now():%Y%m%d_%H%M%S}_{reason}.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in DATA_FILES:
            src = os.path.join(DATA_DIR, name)
            if os.path.isfile(src):
                z.write(src, name)
    log(f"Backup saved: {path}")
    return path


# ─── Main ────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--wait-port", type=int, help=argparse.SUPPRESS)   # used by Save & Restart
    parser.add_argument("--port", type=int, help="override the saved port for this run")
    parser.add_argument("--lan", action="store_true", help="allow other devices on the network this run")
    args = parser.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    redirect_output()
    quiet_subprocesses()
    log(f"{APP_NAME} v{APP_VERSION} starting from {HERE}")

    cfg = load_launcher_settings()
    port = args.port or cfg["port"]
    lan = args.lan or cfg["lan"]

    if args.wait_port:                       # let the old copy release the port after a restart
        end = time.time() + 15
        while time.time() < end and port_in_use(args.wait_port):
            time.sleep(0.3)

    if port_in_use(port):
        # Probably already running: just open it
        message(f"Something is already using port {port} on this PC.\n\n"
                f"If it is this NOC, the dashboard opens now. Otherwise pick another port "
                f"(run with --port 8090, or change it in NOC-Data\\portable.json).")
        webbrowser.open(f"http://127.0.0.1:{port}/console")
        return

    first_run = not os.path.isfile(os.path.join(DATA_DIR, "noc_settings.json"))
    server = NocServer(port, lan)
    try:
        server.start()
    except Exception as e:
        log(f"Start failed: {e!r}\n{traceback.format_exc()}")
        message(f"The NOC could not start.\n\n{e}\n\nDetails: {LAUNCHER_LOG}", error=True)
        return
    log(f"Running on {server.local_url} (network access: {lan})")

    if cfg["open_browser"] and not args.wait_port:
        webbrowser.open(server.local_url + "/console")
    run_window(server, cfg, first_run)
    log("Stopped")
    os._exit(0)                                # end the server and scanner threads


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"Crash: {exc!r}\n{traceback.format_exc()}")
        message(f"{APP_NAME} crashed:\n\n{exc}\n\nDetails: {LAUNCHER_LOG}", error=True)
