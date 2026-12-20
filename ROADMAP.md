# Roadmap / ideas

Comment on (or open) an issue first so we don't duplicate work.

## Good first issues
- [x] Add screenshots of both editions to the README (use sample data, no real IPs)
- [x] Split `noc_web.py` (~5,000 lines with embedded HTML/JS) into templates + static files
- [x] Add a tested `Dockerfile` / `docker-compose.yml` for the web edition
- [x] Add a `--port` / `--host` command-line option to the web app
- [x] Unit tests for the ping/uptime logic

## Security
- [ ] Encrypt saved share and SMTP credentials (Windows Credential Manager / keyring / Fernet)
- [ ] Hash the web login password instead of storing it in plain text
- [ ] Optional HTTPS / reverse-proxy guide; login rate limiting

## Features
- [x] Alert channels: SMS, email, Discord, Slack, ntfy, Telegram, Pushover, custom webhook
- [ ] Microsoft Teams alerts ([#59](https://github.com/ronaldgoodchild/noc-dashboard/issues/59), open for contributors)
- [ ] SNMP checks (UPS, switches, printers)
- [x] Web page checks (answer code, words on the page) and SSL certificate expiry
- [x] Check-in monitoring for backups and other jobs
- [x] Status page without a login, CSV export
- [x] Historical charts stored in SQLite
- [ ] Linux/macOS build of the desktop edition (replace `winsound`, WMI)
- [ ] Import from Uptime Kuma
