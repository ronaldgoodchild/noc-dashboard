# NOC Dashboard

A free, self-hosted **Network Operations Center** for home labs and small IT shops: see at a glance whether your servers, NAS boxes, cameras and services are up, get **text-message alerts** the second something drops, and jump straight into RDP / SMB / SSH / web UIs.

> Built by a working IT technician who wanted to know a server was down *before* the client called. Two editions, both free.

| Edition | Folder | Stack | Best for |
|---------|--------|-------|----------|
| **Desktop** (v2.5.0) | [`desktop/`](desktop/) | Python + Tkinter, Windows | A wall-display PC or your admin workstation |
| **Web** (v5.17.1) | [`web/`](web/) | Python + Flask, any OS | Always-on box (NAS, mini-PC), view from any browser |

Plus light **agents** in [`web/`](web/) that report CPU / RAM / disks / processes from any Windows or Linux PC.

## Screenshots

![Demo](docs/screenshots/demo.gif)
*Web edition: Overview, server details, an outage with the pop-up, light theme. [Watch the full 90-second tour](https://www.bayareatech.com/apps/noc-dashboard.html).*

![Web edition: the Overview page](docs/screenshots/web.png)
*Web edition: the Overview page with 30 days of history*

| | |
|---|---|
| ![Pop-up when a server goes down](docs/screenshots/web-popup.png)<br>*Pop-up for outages and full disks* | ![Problems in red at the top of the console](docs/screenshots/web-attention.png)<br>*Problems go to the top in red* |
| ![Console with all groups open](docs/screenshots/web-console.png)<br>*The server console* | ![CPU, RAM, disks and containers of one server](docs/screenshots/web-details.png)<br>*Live details of one server (Glances)* |
| ![Report of one server with its outages](docs/screenshots/web-report.png)<br>*Server report with recent outages* | ![Desktop edition (Tkinter)](docs/screenshots/desktop.png)<br>*Desktop edition (Tkinter)* |

The web edition pictures use made-up servers.

## Download (Windows desktop edition)

Grab **NOC-Dashboard-2.5.0-win64.exe** from the [desktop 2.5.0 release](https://github.com/ronaldgoodchild/noc-dashboard/releases/tag/v2.5.0) - no Python needed. (The "Latest" release on GitHub is the web edition, which has no EXE.)

The EXE is unsigned, so Windows SmartScreen or your antivirus may warn about it. Verify the download against the `.sha256` file on the release (`certutil -hashfile <file> SHA256`), or run it from source as described below.

## Features

- Real-time ping monitoring (15 s to 10 min), uptime %, latency sparklines
- **SMS alerts** through carrier email gateways (13+ carriers) - just a Gmail app password, no paid API
- Email, Discord, Slack and **ntfy** push alerts (web edition)
- Multi-protocol server cards: SMB, RDP, SSH, FTP/FTPS, Telnet, HTTP/HTTPS, Plex, custom ports
- Network share browser, saved credentials and one-click drive mapping (desktop)
- **Overview page** (web): online / offline, average CPU and RAM, storage, response times and internet speed, with graphs over time
- **Saved history** (web): uptime by group, outages and average load for the last 30 days, kept through restarts
- **Low-disk and high-load alerts** (web) on your phone, by email, Discord or Slack, with limits you choose
- **Pop-up alert** in the browser for outages, nearly full disks and busy servers, and a red "Needs attention" list on the console (web)
- **Camera grid**, optional maintenance **calendar** and printable **reports** (web)
- [Glances](https://github.com/nicolargo/glances) hosts: CPU, RAM, disks, containers and network in one click (web)
- Sub-hosts (VMs, clusters, multi-service boxes) under one card, tags, filters, search
- Maintenance mode with timed windows (alerts suppressed)
- Built-in tools: port scanner, traceroute, nslookup, Wake-on-LAN
- Remote system info (WMI, Synology DSM API, ZimaOS/CasaOS API), disk usage bars, HTML master report
- JSON config import/export and automatic backups
- Dark theme designed for wall displays

## Quick start

**Desktop (Windows):**
```powershell
git clone https://github.com/ronaldgoodchild/noc-dashboard.git
cd noc-dashboard
copy desktop\noc_config.example.json desktop\noc_config.json   # sample targets
python desktop\noc_dashboard.py
```

**Web:**
```bash
pip install -r web/requirements.txt
python web/noc_web.py        # then open http://localhost:8082
python web/noc_web.py --host 127.0.0.1 --port 9000  # local access on port 9000
```
`--port` takes precedence over `NOC_PORT`, then the `port` in
`web/noc_settings.json`, then the default `8082`. Ports must be integers from
1 to 65535. `--host` defaults to `0.0.0.0` (all interfaces); use `127.0.0.1` for
local-only access. These launch options do not rewrite saved settings.
Run `python web/noc_web.py --help` to see the options without starting the app.

**Docker:**
```bash
docker compose up -d --build     # then open http://localhost:8082
docker compose logs noc          # first run prints the generated admin password here
```
Settings, the server list, logs and status are kept in the `noc-data` volume (`/data` in the container, set via `NOC_DATA_DIR`). To start from your own server list, uncomment the `noc_servers.json` bind mount in `docker-compose.yml`. Use `network_mode: host` instead of `ports` if you need to reach hosts that are only visible on the Docker host's network.

On first run the web app **generates a random admin password** and prints it in the console (also saved to `noc_settings.json` - change it under Settings). Copy `web/noc_servers.example.json` to `web/noc_servers.json` and edit it to list your own servers.

**Agent** (on each PC you want CPU/RAM/disk stats from): `pip install psutil` then `python web/noc_agent.py` - it prints an API key on first run to paste into the server card.

**Glances:** run [Glances](https://github.com/nicolargo/glances) as a web server (`glances -w`, port 61208) on a machine and add the tag `glances` to its card. Click the card to open a row with CPU, RAM, disks, containers and network. Tag a Synology NAS `synology` as well to get its volumes and disk health from DSM. Two optional tables in `noc_settings.json` (restart to apply):

```json
"disk_capacity_gb": {"192.168.1.10": {"sda": 4000.8, "sdb": 4000.8}},
"share_scan_hosts": {"192.168.1.10": "/volume1"}
```
`disk_capacity_gb` fills in disk sizes that Glances cannot report. `share_scan_hosts` measures each shared folder every 30 minutes over SSH (`du`), using the login of the first share on that card.

**Cameras:** the 📹 button opens a camera grid; add cameras under *Manage cameras*. A camera can be a link that opens in a new tab, an embedded player page (for example [go2rtc](https://github.com/AlexxIT/go2rtc) `stream.html?src=NAME`, which also bridges RTSP and Nest cameras), an HLS `.m3u8` stream or an MJPEG / snapshot URL. Nothing streams until you click a tile, so battery cameras stay asleep. Camera URLs (including any login in them) are stored in plain text in `noc_cameras.json`.

**Speed test:** `speedtest-cli` (installed with the requirements) uses a single connection and reads low on fast lines. For accurate numbers install the official [Ookla Speedtest CLI](https://www.speedtest.net/apps/cli) (check its licence first) as `speedtest` on the PATH or as `/usr/local/bin/speedtest-ookla`; the app uses it automatically.

### Updating the web edition from 5.13 or older

- The Overview is now the first page; the server console moved from `/` to `/console`.
- A server whose chosen port is closed now counts as **down**, even if the machine still answers ping. Use a port that is always open, or remove the port to go by ping only.

## Security notes

- Server lists, share passwords and SMS/email settings are stored in **plain-text JSON** next to the app and are git-ignored. Never commit or share them. (Moving secrets into an encrypted store is on the [roadmap](ROADMAP.md).)
- Run the web edition on a trusted LAN or behind a reverse proxy with HTTPS. Do not expose it directly to the internet.

## Launching other REGTeches tools

The desktop app can launch [DriveMapper Pro](https://github.com/ronaldgoodchild/drivemapper-pro), [BackupPro](https://github.com/ronaldgoodchild/backuppro), [Tech Sentinel Monitor](https://github.com/ronaldgoodchild/tech-sentinel-monitor), [Technician's Toolkit](https://github.com/ronaldgoodchild/technicians-toolkit), [AppForge](https://github.com/ronaldgoodchild/appforge) and [Nmap Studio](https://github.com/ronaldgoodchild/cyberscan), [REGWinTool](https://github.com/ronaldgoodchild/regwintool) if you clone them next to this repo (or set `REGTECHES_TOOLS_DIR`).

## Contributing

Ideas, bug reports and pull requests are welcome - see [CONTRIBUTING.md](CONTRIBUTING.md) and [ROADMAP.md](ROADMAP.md).

## License

[MIT](LICENSE) (c) 2026 Ronald Goodchild / REGTeches
