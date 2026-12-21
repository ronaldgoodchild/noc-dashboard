"""CPU, memory and disks of other Windows PCs without installing anything on them.

Works only when the NOC itself runs on Windows. It asks through Windows' own management service
(CIM over DCOM), signed in as the person who runs the NOC: that account needs administrator
rights on the other PC, and its firewall must allow "Windows Management Instrumentation".
Desktop edition 2 worked the same way.
"""
import json
import os
import re
import socket
import subprocess
import threading
import time

AVAILABLE = os.name == "nt"
EVERY = 5 * 60              # seconds between two questions to the same PC
AFTER_FAILURE = 60 * 60     # a NAS or a PC that refuses is left alone for this long
OWN_COLLECTORS = {"plex", "sonarr", "radarr", "lidarr", "sabnzbd", "immich", "glances", "noc-agent",
                  "synology", "nas", "zima"}

# The host comes in through the environment, never as part of the script text
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$s = New-CimSession -ComputerName $env:NOC_ASK_HOST -SessionOption (New-CimSessionOption -Protocol Dcom) -OperationTimeoutSec 12
try {
  $o = Get-CimInstance Win32_OperatingSystem -CimSession $s
  $c = (Get-CimInstance Win32_Processor -CimSession $s | Measure-Object LoadPercentage -Average).Average
  $d = @(Get-CimInstance Win32_LogicalDisk -CimSession $s -Filter 'DriveType=3' |
         ForEach-Object { @{ id = $_.DeviceID; free = $_.FreeSpace; size = $_.Size } })
  @{ host = $o.CSName; os = $o.Caption; up = ($o.LocalDateTime - $o.LastBootUpTime).TotalSeconds; cpu = $c
     ram = $o.TotalVisibleMemorySize; ramfree = $o.FreePhysicalMemory; disks = $d } | ConvertTo-Json -Depth 4 -Compress
} finally { Remove-CimSession $s }
"""

_next_time = {}             # ip -> unix time from which it may be asked again
_state_lock = threading.Lock()
_few_at_once = threading.Semaphore(4)


def is_candidate(node):
    """A server with a Windows share or Remote Desktop that nothing else reports on."""
    tags = {str(t).lower() for t in node.get("tags") or []}
    kinds = {c.get("type") for c in node.get("connections") or [] if isinstance(c, dict)}
    return AVAILABLE and bool(node.get("ip")) and not tags & OWN_COLLECTORS and (
        "windows" in tags or bool(kinds & {"SMB", "RDP"}))


def is_due(ip):
    """True once per period: the next question is only allowed after note_result or EVERY seconds."""
    now = time.time()
    with _state_lock:
        if now < _next_time.get(ip, 0):
            return False
        _next_time[ip] = now + EVERY
        return True


def note_failure(ip):
    with _state_lock:
        _next_time[ip] = time.time() + AFTER_FAILURE


def parse(text):
    """The answer of the script in the form the cards, reports and disk alerts use."""
    raw = json.loads(text)
    gb = 1024 ** 3
    total, free = (float(raw.get(k) or 0) / 1024 ** 2 for k in ("ram", "ramfree"))     # these two are in KB
    minutes = int(float(raw.get("up") or 0) // 60)
    info = {"type": "windows", "hostname": raw.get("host") or "", "os": raw.get("os") or "",
            "uptime_str": f"{minutes // 1440}d {minutes // 60 % 24}h" if minutes >= 1440 else f"{minutes // 60}h {minutes % 60}m",
            "volumes": []}
    if isinstance(raw.get("cpu"), (int, float)):
        info["cpu_pct"] = round(raw["cpu"], 1)
    if total:
        info.update(ram_pct=round((total - free) / total * 100, 1), ram_total_gb=round(total, 1),
                    ram_used_gb=round(total - free, 1))
    disks = raw.get("disks") or []
    for disk in disks if isinstance(disks, list) else [disks]:
        size, left = float(disk.get("size") or 0), float(disk.get("free") or 0)
        if size:
            info["volumes"].append({"label": disk.get("id") or "?", "used_pct": round((size - left) / size * 100, 1),
                                    "total_gb": round(size / gb, 1), "free_gb": round(left / gb, 1)})
    return info


def ask(ip):
    """Ask one PC. Returns its numbers, or {"error": why not}."""
    host = str(ip).split(":")[0]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,252}", host):
        return {"error": "Not a Windows address"}
    try:
        socket.create_connection((host, 135), timeout=2).close()      # cheap: most other devices stop here
    except OSError:
        return {"error": "No answer from Windows management (port 135). Is it a Windows PC, and does its "
                         "firewall allow Windows Management Instrumentation?"}
    with _few_at_once:
        try:
            done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
                                  env={**os.environ, "NOC_ASK_HOST": host},
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"error": f"Windows did not answer: {type(e).__name__}"}
    try:
        return parse(done.stdout)
    except (ValueError, TypeError, AttributeError):
        lines = [line.strip() for line in (done.stderr or "").splitlines() if line.strip()]
        return {"error": (lines[0] if lines else "Windows gave no numbers")[:200]}
