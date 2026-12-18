# 🐧 NOC Dashboard on a Linux server

Run the **web edition** on your own Linux server: a VPS, home server, NAS or Raspberry Pi with
systemd and `sudo`. It can run on its own or behind the nginx or Apache web server you already
have, on its own subdomain with HTTPS.

## One command

```bash
curl -fsSL https://raw.githubusercontent.com/ronaldgoodchild/noc-dashboard/main/linux/install.sh | sudo bash
```

When it finishes it prints the address and the **first login** (a random password; change it under Settings).

Common variants (options go after `bash -s --`):

```bash
# behind nginx on noc.example.com (offers a free HTTPS certificate with certbot)
curl -fsSL https://raw.githubusercontent.com/ronaldgoodchild/noc-dashboard/main/linux/install.sh | sudo bash -s -- --nginx noc.example.com

# behind Apache
curl -fsSL .../linux/install.sh | sudo bash -s -- --apache noc.example.com

# no web server: open it straight from the LAN on port 9000
curl -fsSL .../linux/install.sh | sudo bash -s -- --lan --port 9000
```

Prefer to read it first? Download, look, run:

```bash
curl -fsSLO https://raw.githubusercontent.com/ronaldgoodchild/noc-dashboard/main/linux/install.sh
less install.sh
sudo bash install.sh --help
```

## What it does

| Step | Where |
|---|---|
| Installs git, Python 3.10+ with venv, `ping`, `traceroute` (apt or dnf) | system packages |
| Creates the system user `noc` (no login shell) | `/etc/passwd` |
| Downloads the code (updates it on a second run) | `/opt/noc-dashboard` (owned by root, read-only for the app) |
| Python venv with `web/requirements.txt` | `/opt/noc-dashboard/.venv` |
| All data: settings, servers, logs, history, backups | `/var/lib/noc-dashboard` |
| Address and port | `/etc/default/noc-dashboard` |
| systemd service `noc-dashboard` (starts at boot, restarts on failure, sandboxed) | `/etc/systemd/system/noc-dashboard.service` |
| With `--nginx` / `--apache`: a site for your domain that forwards to the NOC | `/etc/nginx/...` or `/etc/apache2/...` / `/etc/httpd/...` |

Running it again is safe: it updates the code and keeps your data, login and saved port/address.
Tested on Debian 12 and Ubuntu 24.04; RHEL-family (Rocky, Alma, Fedora) is supported too.

## Options

| Option | What it does |
|---|---|
| `--port N` | Port the NOC listens on (default 8082) |
| `--lan` | Listen on all addresses (`0.0.0.0`) so the LAN opens it directly |
| `--local` | Listen on `127.0.0.1` only (the default; right when a web server is in front) |
| `--nginx DOMAIN` | Write an nginx site for `DOMAIN` (installs nginx if missing) |
| `--apache DOMAIN` | Write an Apache site for `DOMAIN` (installs Apache if missing) |
| `--certbot` | Get the HTTPS certificate without asking |
| `--no-certbot` | Do not offer certbot |
| `--email ADDR` | Email for certbot; runs it without questions (agrees to the Let's Encrypt terms) |
| `--update` | Pull the latest code, update packages, restart. Keeps all settings |
| `--uninstall` | Remove the service, code and web server site. **Keeps the data** |
| `--uninstall --purge` | Also delete `/var/lib/noc-dashboard` and the `noc` user |
| `--branch NAME`, `--repo URL` | Install another branch or a fork |
| `-y` | Answer yes to questions |

## Day to day

```bash
sudo systemctl status noc-dashboard              # running?
sudo journalctl -u noc-dashboard -f              # live log
sudo bash /opt/noc-dashboard/linux/install.sh --update
sudo journalctl -u noc-dashboard | grep -A3 "First run"   # the first login again
```

To change the address or port later, run the installer again with `--port` / `--lan` / `--local`,
or edit `/etc/default/noc-dashboard` and `sudo systemctl restart noc-dashboard`.

Back up `/var/lib/noc-dashboard` (or use Setup → Backup & Restore in the app). To move a server
list from a Windows NOC, restore one of its backup zips there.

## Good to know

- **Its own subdomain.** The NOC cannot live in a sub-folder (`example.com/noc`) of another site
  yet; give it its own name like `noc.example.com` (a DNS record pointing at the server).
- **Not on plain shared hosting.** PHP-only web hosting cannot keep a program running; you need a
  server where you have `sudo` (or use [Docker](../README.md#quick-start)).
- **It must reach what it watches.** A cloud VPS cannot see a home or office LAN; run it on that
  LAN, or connect the two with Tailscale or WireGuard.
- **Do not open the NOC port to the internet** when a web server is in front; only HTTPS on 443.
- **RHEL-family:** the installer allows the web server to connect to the NOC under SELinux
  (`httpd_can_network_connect`). Certbot needs EPEL there. With `--lan`, open the port in firewalld.

## By hand

The files the installer writes are here as examples if you prefer to set it up yourself:
[`noc-dashboard.service`](noc-dashboard.service), [`nginx-noc.conf`](nginx-noc.conf),
[`apache-noc.conf`](apache-noc.conf). Each has the commands to put it in place at the top.
