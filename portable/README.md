# NOC Dashboard - portable edition

The web edition of NOC Dashboard in **one Windows EXE**. Run it on any PC: it starts the NOC on that PC, opens it in your browser, and shows a small control window. No Python and no install.

## Use it

1. Download `NOC-Portable-<version>-win64.exe` from the [releases](https://github.com/ronaldgoodchild/noc-dashboard/releases) and put it in its own folder (or on a USB stick).
2. Run it. The dashboard opens in your browser and the window shows the **login** (made at random on the first start; change it under Settings in the dashboard).
3. Look around with the sample **test servers**: this PC, your router, three public DNS servers, a website, and an "Offline Example" that is always down so you can see an outage. Then click **Remove Test Servers** and add your own with **Add Server** in the dashboard.

Everything it saves (server list, settings, login, history, maintenance, logs) is in the **`NOC-Data`** folder next to the EXE. Copy the EXE and `NOC-Data` together to move it.

## The control window

| Button | What it does |
|---|---|
| Open Dashboard | Opens the console in your browser |
| Copy Address | Copies the address other devices use |
| Show Login | Shows the user name and password |
| Open Data Folder | Opens `NOC-Data` |
| Import Servers / Backup | Loads a `noc_servers.json` or a NOC backup `.zip` (from any edition). The current data is backed up first |
| Back Up Data Now | Zips the data files into `NOC-Data\backups` |
| Remove Test Servers | Deletes the sample cards only (they are tagged `test-server`) |
| Hide to Tray | Keeps it running in the system tray (closing the window does the same) |

**Options** (saved, applied by **Save & Restart**): the port (default 8082), *Let other devices on the network open it* (on by default; Windows Firewall asks once - allow Private networks), and opening the browser at start. Command line: `--port 8090`, `--lan`.

To stop monitoring, use **Stop NOC & Exit** in the window or the tray menu.

## Run from source / build

```powershell
pip install -r portable\requirements.txt
python portable\noc_portable.py

pip install pyinstaller
python portable\build_portable.py      # -> portable\dist\NOC-Portable-<version>-win64.exe
```

The EXE carries `web/` (the same code as the web edition) and the icons from `desktop/`. Rebuild it after web changes so all editions stay on the same web version.

## Good to know

- The Overview charts load Chart.js from a CDN, so they need internet.
- The EXE is unsigned, so SmartScreen may warn. Check it against the `.sha256` file on the release.
- Logs: `NOC-Data\portable.log` (the window) and `NOC-Data\noc_events.log` (the NOC).
