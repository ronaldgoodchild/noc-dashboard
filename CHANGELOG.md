# Changelog

Reconstructed from the original development history (March - June 2026).

## [Unreleased]
- Web **5.21.0**: **changing the login now works at once and is safer.** Before, a new username or password saved in App Settings was written to the settings file, but sign-in kept checking the old one until the NOC was restarted. Now the change works straight away, the new password is kept only as a hash (`auth_pass_hash`; the plain `auth_pass` is removed), and changing the username or password needs the current password. App Settings no longer sends the password to the browser. A first-run password that was never changed still works as before (and the portable window still shows it); after a change the portable window says to use the password you set.
- Web **5.20.0**: the REGTeches **griffin logo** replaces the 📡 emoji in the console, Overview and login headers, and is the browser-tab icon (`/favicon.ico` plus 48 px and 180 px icons in `web/static/img/`). Small **site links** under the NOC name (default: REGTeches.com · Software · Weather) tie the NOC to the other REGTeches sites. Change them with the `header_links` setting (a list of `{"label", "url"}`; only http/https links are shown; `[]` hides the row). The links are hidden on phones.
- README: a narrated **video tour** on YouTube (https://youtu.be/G7gqv_Z9LRM), with a picture that opens it.
- New **one-command Linux install** (`linux/install.sh`): `curl -fsSL https://raw.githubusercontent.com/ronaldgoodchild/noc-dashboard/main/linux/install.sh | sudo bash` installs the web edition as a systemd service on Debian/Ubuntu or RHEL-family servers (user `noc`, code in `/opt/noc-dashboard`, data in `/var/lib/noc-dashboard`) and prints the first login. Options: `--port`, `--lan`, `--nginx DOMAIN` / `--apache DOMAIN` (with an offer to get HTTPS from certbot), `--update`, `--uninstall` (keeps the data unless `--purge`). Safe to run again. Example systemd, nginx and Apache files and a guide are in `linux/`; CI installs it for real on Ubuntu, Debian 12 and Rocky 9.

## Desktop 3.2.0 and Portable 1.2.0 - 2026-12-31
- Both now contain web edition **5.25.0** (below): the Network page, on one screen, with the world map of the countries your network connects to.

## Web 5.23.0 to 5.25.0 - 2026-12-31
- Web **5.25.0**: the Network page **fits on one screen**. The tiles share the window, text and graphs grow or shrink with it (from a small laptop to a 4K wall screen), and long lists scroll inside their own tile. **Long Page** in the sidebar brings the scrolling page back; every browser remembers its choice. Phones and small windows scroll as before. Brighter text, a colour for every tile, and the world map as the eye-catcher.
- Web **5.24.2**: the world map after the first day with a real router:
  - no more row of dots across the Arctic Ocean, a smaller map, and a connection list that fits;
  - a switch that hides the background checks of Tailscale, ZeroTier and calls, which reach servers all over the world and are not places you visit;
  - the router's own tries to reach a private address were wrongly marked "from outside"; Cloudflare's 1.1.1.1 is no longer drawn in Australia.
- Web **5.24.1**: the world map is always visible. Before, the panel showed no map until the router and the country list were both connected; now it shows what is still missing beside the map.
  - **After an update, browsers now load the new scripts at once.** Behind Cloudflare they could keep the old ones for 4 hours, which left parts of a page empty.
- Web **5.24.0**: a **world map** on the Network page: the countries your network connected to in the last 24 hours, with lines from home and the newest one highlighted, and a list of which device connected where. Click a country to filter, or an address to draw the way to it (traceroute).
  - It uses the open connections of the OpenWrt or GL.iNet router. **Run the router command from ⚙️ Settings again**, also if the router was connected before; it replaces the old line and leaves other keys alone.
  - The country comes from a list on the NOC (DB-IP Lite, about 5 MB, downloaded when you press the button; new file `noc_countries.csv.gz`), so addresses are not sent to a look-up service. Connections stay in memory only.
  - A country is where the server is, not who owns it: big sites often answer from nearby, and a VPN shows only its own exit.
- Web **5.23.0**: new **Network page** (🌐 Network, administrators only) with DHCP, DNS, DNS filtering, service health and devices on one dark screen: stat cards with the change since yesterday, graphs for 5 hours to 30 days, search (Ctrl+K) and a list that says where every number comes from. It has three optional, read-only sources, chosen under ⚙️ Settings on the page:
  - the **NOC itself** (no login): look-up time, DNSSEC and ad blocking of your DNS servers every minute, and which addresses of your networks answer a ping every 10 minutes;
  - an **OpenWrt or GL.iNet router**: DHCP leases, use of the address pools, DHCP and DNS requests. The NOC makes its own SSH key and shows one command for the router; that key can only read these numbers, and no router password is asked or stored;
  - **AdGuard Home**: query types, top domains and clients, blocked names, cache hit ratio.

  A panel without a source says "not connected" and what it needs; nothing is made up. New files in the data folder: `noc_network.json` (in backups) and `noc_router_key` (not in backups: after moving to another machine, run the router command again).

## Desktop 3.1.0 and Portable 1.1.0 - 2026-12-21
- Both now contain web edition **5.22.0** (below): logins for more people, two-step sign-in, the lock after wrong passwords, and CPU, memory and disks of Windows PCs without an agent.
- Desktop **3.1.0** gets back what only edition 2.5 could do: **My programs** (start your own tools from the 🖥️ Desktop menu; a `noc_tools.json` next to the EXE fills the list the first time), copy the path of a share, and open the folder with the event log.
- Desktop: the 🖥️ Desktop button could be missing after a quick change of page. Fixed.
- Portable: the logins and 2FA are kept in `noc_users.json` in the data folder and are part of its backups.

## Web 5.22.0 - 2026-12-21
- **CPU, memory and disks of Windows PCs without an agent**, as in desktop 2.5: when the NOC runs on Windows it asks servers that have an SMB or RDP connection every 5 minutes, with the Windows account that runs the NOC. The numbers feed the cards, reports, history and disk alerts. A device that refuses is left alone for an hour.
- **Logins for more people** (Setup → 👥 People): every person has their own username, password and role. An *administrator* can do everything; a *viewer* sees the servers, history and reports but cannot change or run anything and is never sent server logins, API keys or check-in tokens. The login you already have stays, as the *owner*, and cannot be deleted by others.
- **Two-step sign-in (2FA)** (Setup → 👤 My Login): works with any authenticator app; the QR picture is made by the NOC itself. Ten one-time backup codes. An administrator can reset it for somebody else; for the owner: `python web/noc_web.py --reset-2fa USERNAME`.
- **Lock after wrong passwords:** 5 wrong tries lock that name for that address for 15 minutes; wrong 2FA codes lock the person. Behind a proxy that is not on the same machine, put its address in the new `trusted_proxies` setting (a list of addresses or networks; default `127.0.0.1` and `::1`), otherwise all visitors count as one address.
- A new password or changed 2FA signs that person out on other devices. **Everybody has to sign in again once after this update.** App Settings no longer shows the secret key.

## Desktop 3.0.4 and Portable 1.0.5 - 2026-12-20
- Both now contain web edition **5.21.0**: a new username or password saved in App Settings works straight away (no restart), the new password is stored only as a hash, changing it needs the current password, and App Settings no longer sends the password to the browser.
- Portable: after you change the password, **Show login** says to use the password you set instead of showing the old one.
- No other changes.

## Desktop 3.0.3 and Portable 1.0.4 - 2026-12-20
- Both now contain web edition **5.20.0**: the REGTeches griffin logo in the headers and as the tab icon, and the site links under the NOC name (`header_links` setting).
- No other changes.

## Portable 1.0.3 - 2026-12-20
- Security update: built with **Pillow 13.0.0**, which fixes the Pillow advisories published in October and November 2026 (including the critical FlashPix decoder bug GHSA-5x8w-8jj5-q52h). The portable edition only uses Pillow to load its own tray icon, so it was not exposed in practice, but the EXE no longer contains the old library. `portable/requirements.txt` now asks for `pillow>=13.0.0`. Dependabot now also watches `portable/requirements.txt`.
- No other changes: still web edition 5.19.0.

## Portable 1.0.2 - 2026-12-17
- New **portable edition** (`portable/`): the web edition 5.19.0 in one Windows EXE with a small control window. It runs the NOC on this PC and opens it in the browser; other devices on the network can open it too. Data is kept in `NOC-Data` next to the EXE, so the folder can be copied to another PC or a USB stick.
- First start: a random login (shown in the window) and sample **test servers** to try it out, removed in one click with **Remove Test Servers**.
- Control window: open the dashboard, copy the address, show the login, open the data folder, import a server list or a NOC backup, back up now, port and network options; it keeps running in the system tray.

## Desktop 3.0.2 - 2026-12-17
- Contains web edition **5.19.0** (the maintenance fix): when the program watches the servers from this PC, maintenance mode now stays on until you turn it off (or for the time you pick), survives closing and reopening the program, shows an orange card, header reminder and sidebar entry, and sends one combined reminder a day instead of down/up alerts.

## Web 5.19.0 - 2026-12-17
- Web **maintenance mode stays on until you turn it off**. Before, the 🔧 button always ended it after 30 minutes without saying so, and any restart or update cleared it. Now you pick how long (until turned off, 30 minutes, 1 hour, 4 hours, 24 hours or a week) and can add a note; it is saved in `noc_maintenance.json` (also in backups), so it survives restarts.
- Web: servers in maintenance are easy to see: an orange striped card that says since when and until when, an orange **"N in maintenance"** reminder in the header (click it to show only those servers), and a **Maintenance** entry in the sidebar. A group whose only problem is maintenance no longer shows red.
- Web: no down/up alerts for a server in maintenance, only **one reminder a day** that it is still in maintenance (all due servers in one message). The interval is in App Settings (*Maintenance reminder*, hours, 0 = off).

## Desktop 3.0.1 - 2026-12-13
- Contains web edition **5.18.1**: when the program watches the servers from this PC, its backups now hold your data, and web page and certificate checks, check-ins, Telegram / Pushover / webhook alerts, the status page and CSV downloads are there too. **Make a new backup after updating.**

## Web 5.18.1 - 2026-12-13
- Web **backup and restore fixed**: a backup now holds your data (servers, settings, alerts, cameras, calendar, speed tests) and is stored in `backups/` in the data folder. Before, in Docker and in the desktop 3.0 program, it held the program files instead, and it was lost when the container was replaced. **Make a new backup after updating**: older ones from Docker or desktop 3.0 do not contain your data.
- Web: **Create Backup Now** also saves the 30-day history. The automatic backup before each edit leaves it out, so saving stays fast.
- Web: a restore only writes the NOC's own data files, never program files, and skips damaged ones. The settings, calendar and history are loaded at once; name, login and port apply after a restart.

## Web 5.18.0 - 2026-12-13
- Web **web page checks**: under Edit server > "What to check", watch an address instead of a port. It is down when there is no answer, the wrong answer code, or the words you chose are not on the page. The alert and the card say which.
- Web **certificate warning**: 14 days before the certificate of a watched https page ends (also a self-signed one), once, and again when it is renewed. The number of days is in App Settings (0 = off).
- Web **check-in monitoring** for backups and scripts: the job opens its own `/checkin/...` address when it is done, and you get an alert when that does not happen in time.
- Web **Telegram**, **Pushover** and **custom webhook** alerts (JSON, for Home Assistant, n8n and others), with a test button that shows the answer.
- Web **status page** at `/status` that opens without a login. It shows only the servers you tick for it, with name, state and 30 days of uptime, never an address. It does not exist until you tick one.
- Web: **CSV downloads** of the servers and of all outages of the last 30 days, on the Master Report.
- Web: an outage message is now sent after **2 failed checks in a row** (App Settings; 1 = at once, as before), and a "back online" message only for an outage that was reported. A server that is still down when its maintenance ends is now reported.

## Desktop 3.0.0 - 2026-12-13
- The desktop edition now **shows the web edition in its own window** (`desktop/noc_desktop.py`), so it has the same screens and features. On the first start you choose: connect to a NOC that is already running, or watch the servers from this PC.
- Desktop extras on the server cards: open shares, map them to a drive letter, and start Remote Desktop, SSH, Telnet, FTP or RustDesk directly. Reports open in a second window, and an alarm sounds when a server goes down.
- Brings over the server list and alert settings of desktop 2.x. Share passwords are no longer put on a command line.
- The 2.5 program stays available as `desktop/noc_dashboard.py`. Not in 3.0: system info of Windows PCs over WMI (use the agent instead) and the menu that starts other REGTeches tools.

## Web 5.17.1 - 2026-12-13
- Web Overview on phones and tablets: all buttons at the top fit on the screen, and the status has its own line.

## Web 5.17.0 - 2026-12-13
- Web **low-disk and high-load alerts** by ntfy, SMS, email, Discord and Slack: one message when a disk passes the limit (90% full) or a server's CPU or RAM stays over 90% for 10 minutes, and one when it is over. No repeats, also not after a restart. Limits are in App Settings (0 = off); switch the messages on or off under Notifications > Alert Triggers. They are on by default if you already have alerts set up.
- Web: busy servers also show in the pop-up and in the red list on the console.

## Web 5.16.0 - 2026-12-13
- Web **saved history**: outages, uptime and average CPU / RAM are kept for 30 days in `noc_history.db` and survive a restart. The Overview uptime strips show the last 5 hours, 24 hours, 7 days or 30 days, and the CPU & RAM graph can switch between every server now and the average over time.
- Web: the uptime on the cards and in the reports covers up to 30 days instead of starting again at every restart, and each server report lists its recent outages. Time in maintenance is not counted.

## Web 5.15.0 - 2026-12-13
- Web **pop-up** on both pages when a server is down (two failed checks in a row) or a disk is nearly full. "Got it" hides it until the problem is solved and comes back. The disk limit is in App Settings (90% by default, 0 turns it off).
- Web console: groups start folded. A group with a server down opens by itself, moves to the top and shows only that server, with the whole line in red. A red **Needs attention** list above the groups names every problem; click one to go to it.
- Web Overview in bar graphs: servers by group, CPU and RAM by server, storage, response time and recent speed tests. **Uptime by group** replaces the flat "online servers over time" line: one strip per group, red where something was down (hover for the name).
- Web: a server can be left out of the response time graph (Edit server), so one slow device does not squash all the other bars.
- Web **calendar** is now off by default. Turn it on in App Settings; saved items are kept.

## Web 5.14.0 - 2026-12-13
- Agents: `noc_agent.py` leaves `/boot`, tiny system partitions and duplicate bind mounts out of the Linux disk list (`hide_boot`, `min_volume_gb`, `dedupe_devices`) and `allow_ips` accepts networks such as `192.168.1.0/24`. `noc_local.py` runs without a desktop (`--headless`, or automatically when there is no display).
- Web scan: a server whose chosen port is closed is now shown as **down** even if it still answers ping (ping decides only when no port is set). Response times keep one decimal, fast LAN checks use the real ping round trip, and a blocked ping (container without `NET_RAW`) is reported instead of looking like a dead host.
- Web alerts: **ntfy** push notifications (ntfy.sh or your own server) next to SMS, email, Discord and Slack, with a test button under Setup > Notifications.
- Web cards: **Trace** (traceroute) and **NS** (DNS lookup) buttons. The lookup falls back to Python when `nslookup` is not installed; the Docker image now includes `traceroute`.
- Web console layout: three columns (navigation, servers, activity panel), one wide row per server, and a header **health pill** that names the servers that are down. New About box. The RustDesk button appears only when a RustDesk ID is set, and App Settings can switch the RDP button from an `.rdp` download to an `rdp://` link. Saving App Settings no longer drops settings the dialog does not show.
- Web speed test: results are kept (last 48, in `noc_speedtest.json`) and shown in a new **Internet** panel with a small trend graph. The official Ookla CLI is used when it is installed, because `speedtest-cli` reads low on fast lines.
- Web cameras: a 📹 **Cameras** grid with groups, and an editor for link-out, embedded page, HLS and MJPEG cameras. Video starts only when a tile is clicked and stops when it is closed.
- Web stats: new **Glances** support (tag `glances`). Click a card to open a detail row with system, storage, containers and network; the Info window shows processes too. The collectors now keep the raw numbers, not only the text on the cards. Optional per-share disk usage over SSH.
- Web **Overview** is now the landing page (`/`) and the server console moved to `/console` (`/overview` still works). New tiles for internet speed, average CPU and RAM, Plex streams and downloads; new graphs for CPU / RAM over time and storage use per disk; a speed test card.
- Web **calendar** on the Overview page for planned maintenance, upgrades, reminders and notes. Click a day to add or remove items; they are kept in `noc_calendar.json`.
- Web **reports**: a printable Master Report (Setup menu, offline servers first) and a report per server (📋 Report on each card) with status, uptime, ping history, CPU, RAM and disks.

## Web 5.13.0 - 2026-12-01
- Docker: a `Dockerfile` and `docker-compose.yml` (data kept in the `noc-data` volume), with a CI job that builds the image and checks the login page.
- The web page code is split into templates and static files instead of one big `noc_web.py`.
- New launch options for the web host and port.
- `ping_host` now works on Windows.
- 38 unit tests for the ping / uptime logic, run in CI.
- Web edition: new **Overview** page (`/overview`, linked from the header) with KPI tiles (online / offline / maintenance / average response / total), a status doughnut, a "servers online over time" graph and a per-server response-time chart. Backed by a new `/api/overview` endpoint and a rolling history recorded on every scan (about 5 hours at the default 30 s interval; kept in memory, so it resets on restart). Charts use Chart.js 4.4.1 from the jsDelivr CDN with an integrity hash; the tiles still work offline.
- Web edition: left navigation sidebar. One click filters the cards by group (with a live online/total count and a status dot), Favorites or Offline; click the active item again to clear. The ☰ button hides it, light and dark themes are supported, and it is hidden on narrow screens.
- Web edition: the header now names the servers that are down under the Offline counter (up to 3, then "+N more", full list on hover) so you can find them without scanning every card.
- Windows desktop EXE (2.5.0) published on the Releases page with SHA-256.
- Security: web edition no longer ships default `admin` / `changeme` credentials or a fixed session key - random ones are generated on first run and saved to `noc_settings.json`
- Desktop tool launcher uses portable paths (sibling folders or `REGTECHES_TOOLS_DIR`) instead of `C:\code\...`
- Example server list added; example IPs use the 192.168.1.x documentation range

## Web 5.12.0 - 2026-06-02
- Flask web dashboard with login, SMS/ntfy-style alerts, speed test, sub-hosts, maintenance windows, remote reboot/shutdown via agent
- `noc_agent.py` (psutil over HTTP), `noc_local.py` (agent + desktop widget), `noc_sysmon.py` (local monitor)

## Desktop 2.5.0 - 2026-03-29
- Remote system info (WMI / Synology / ZimaOS), disk usage charts, full server report, HTML master report, disk-space alerts, tool launcher
- Earlier 2.x: SMS alerts, maintenance mode, network tools, share browser, sub-hosts, JSON editor
