# Privacy policy: NOC Dashboard

Applies to NOC Dashboard by Ronald Goodchild / REGTeches: the Windows desktop program (2.5 and 3.x), the portable program, the web edition and the agents. Last updated: December 31, 2026.

**In short:** the program keeps its data on your own computer or server and sends nothing to us. Some of that data is sensitive, and it is stored as plain, readable text, so protect the folder it is in.

## What it stores, and why

| Data | Why | File |
|---|---|---|
| Server list: names, addresses, ports, MAC addresses, notes, RustDesk IDs, and the usernames, passwords and API keys you enter for NAS boxes, shares and services | To check your servers, show their state and open them | `noc_servers.json` |
| Alert settings: email address and app password, recipients' names, phone numbers and carriers, email addresses, and tokens or addresses for ntfy, Discord, Slack, Telegram, Pushover and webhooks | To send you alerts | `noc_sms.json` |
| Settings, including the owner's login name and password. A password set in web 5.21 or later is kept only as a hash (scrambled); the random first password, or one set in an older version, stays readable until you change it | To run the program and protect the web pages | `noc_settings.json` |
| Logins of other people, if you add them: username, role and a hash of the password. For everybody who turns on two-step sign-in, also the owner: the key shared with their authenticator app, and hashes of the backup codes | To let each person sign in as themselves | `noc_users.json` |
| Cameras: names and addresses, including a login if it is part of the address | To show your cameras | `noc_cameras.json` |
| Calendar items and speed test results | To show them to you | `noc_calendar.json`, `noc_speedtest.json` |
| Network page (web 5.23 and later): addresses of your DNS servers, networks, router and AdGuard Home, with the AdGuard Home login | To show DHCP, DNS and the devices on your network | `noc_network.json` |
| The key the NOC made for reading your router, if you set that up | To read DHCP leases and counters, nothing else | `noc_router_key` |
| Check results, outages, average load and counts for the Network page | Uptime figures and graphs | `noc_history.db`, `noc_status.json` |
| Event log: what happened and when, including login names and the addresses logins came from | To find out what went wrong | `noc_events.log` |
| The address of the NOC you connect to, window settings, login cookies, the names and locations of programs you add under *My programs*, and choices such as the theme | To start where you left off | `desktop.json` and the `window` folder, or your web browser |

**Where:** desktop 3.x uses `%LOCALAPPDATA%\REGTeches\NOC Dashboard`. The web edition uses its data folder (`NOC_DATA_DIR`, `/data` in Docker) or the folder it runs from. The portable program uses the `NOC-Data` folder next to it. Desktop 2.5 uses the folder it runs from, with the names `noc_config.json` and `noc_sms_config.json`.

## What it sends, and where

- **Your own servers and devices:** checks, and the logins you entered for them, to read their state or open a share.
- **Windows PCs without an agent:** when the NOC runs on Windows (web 5.22 and later, desktop 3.1, portable 1.1), it asks servers that have a Windows share or Remote Desktop connection, or the tag `windows`, for their computer name, Windows version, running time, processor, memory and disk use, every 5 minutes. Windows signs in to them with the account that runs the NOC; the program does not see or store that password. The answers stay in your NOC.
- **Network page, only when you set it up:** the NOC pings the addresses of the networks you name, asks your DNS servers for `example.com`, `dnssec-failed.org` and `doubleclick.net` to test them (they may pass these questions on), and reads DHCP leases from your router and statistics from AdGuard Home. That includes names and MAC addresses of devices and which websites they asked for. Only administrators can see it; the lists stay in memory and only counts are saved.
- **World map (web 5.24 and later), only with a router connected:** the NOC reads the open connections of the router every minute: which device talks to which internet address. They stay in memory for 24 hours, are never saved, and are not sent to a look-up service: the country comes from a list on the NOC. Pressing **Download the list** gets that list from db-ip.com, which sees your internet address. Clicking an address runs a traceroute to it from the NOC.
- **Alerts, only to the services you fill in:** the name of the server, what is wrong and the time. Email goes through the mail server you choose (Gmail by default), with your email login. Text messages go by email to the mobile carrier's gateway, so that carrier sees the phone number and the message. ntfy, Discord, Slack, Telegram, Pushover and webhooks receive the message and your token for them.
- **Web pages you ask it to watch** receive a normal page request.
- **Speed test:** when you start one, the speed test service sees your internet address.
- **jsDelivr:** the pages load the graph library, the camera player and some icons from this public service, which sees your internet address and which file was asked for.

The optional **status page** can be opened without a login. It shows only the names, state and uptime of servers you tick for it. The optional **agents** answer requests from your NOC with system information such as processor, memory, disks and running programs.

## How it is protected

- **The files are not encrypted.** Passwords, app passwords, API keys, tokens and two-step sign-in keys in them are readable by anyone who can open the folder; only backup codes and passwords for signing in to the NOC are stored as hashes, with the exception for first and older passwords named above. Use a computer account only you use, limit access to the folder, and consider disk encryption such as BitLocker.
- Use an email *app password*, never your main password.
- The web edition needs a login. People can have their own login, as an administrator or as a viewer who cannot change servers or settings and is not sent stored passwords or keys. Two-step sign-in is optional, its QR picture is made by the program itself, and repeated wrong passwords lock the login for 15 minutes. The web edition uses plain HTTP unless you put it behind HTTPS, so do not expose it to the internet without that.
- Desktop 3.x gives share passwords to Windows directly, not on a command line. If you open or map a share, Windows may keep that connection itself.

## How long it is kept, and how to delete it

Check history is deleted after 31 days and speed tests after the last 48. Settings and the event log stay until you delete them. Deleting a person under *People* removes their login and two-step sign-in key at once; their name can remain in the event log and in older backups. Desktop 2.5 keeps the last 10 copies of its server list (`noc_config_backup_*.json`) next to the program. Backup files made by any edition can contain the same data.

To delete everything, close the program and delete the data folder named above, any `backups` folder and any configuration you exported. With Docker, also delete the data volume. Uninstalling or deleting the EXE does not remove the data folder. Messages already sent stay with the services that received them.

## Who receives data

REGTeches and Ronald Goodchild receive nothing. The program has no telemetry, no advertising, no account with us and no server of ours. Data leaves your computer only for the connections listed above, which you set up or start yourself. The companies behind those services handle what they receive under their own privacy policies.

Downloading from GitHub, winget or Scoop is covered by the privacy policies of those services.

## Your consent and choices

Everything stored is something you typed in, or the result of a task you started or switched on. Every field for logins and alerts is optional. You can clear it, switch the feature off, or delete the files at any time.

## Other people's data

If you enter someone else's details, such as a phone number for alerts, make sure they agree to it. The Network page can show which websites the devices at home ask for and which countries they connect to: tell the people who live there. If you give people their own login, tell them that the event log records when and from which address they sign in, and that administrators can read it.

## Changes and contact

Changes to this policy are made in this file; its history on GitHub shows every version. Questions: open an issue in this repository. To report a security problem, use "Report a vulnerability" on the Security tab. Please do not put passwords or private addresses in an issue.
