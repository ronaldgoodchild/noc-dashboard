# Privacy policy: NOC Dashboard

Applies to NOC Dashboard by Ronald Goodchild / REGTeches: the Windows desktop program (2.5 and 3.x), the web edition and the agents. Last updated: December 13, 2026.

**In short:** the program keeps its data on your own computer or server and sends nothing to us. Some of that data is sensitive, and it is stored as plain, readable text, so protect the folder it is in.

## What it stores, and why

| Data | Why | File |
|---|---|---|
| Server list: names, addresses, ports, MAC addresses, notes, RustDesk IDs, and the usernames, passwords and API keys you enter for NAS boxes, shares and services | To check your servers, show their state and open them | `noc_servers.json` |
| Alert settings: email address and app password, recipients' names, phone numbers and carriers, email addresses, and tokens or addresses for ntfy, Discord, Slack, Telegram, Pushover and webhooks | To send you alerts | `noc_sms.json` |
| Settings, including the login name and password of the web edition | To run the program and protect the web pages | `noc_settings.json` |
| Cameras: names and addresses, including a login if it is part of the address | To show your cameras | `noc_cameras.json` |
| Calendar items and speed test results | To show them to you | `noc_calendar.json`, `noc_speedtest.json` |
| Check results, outages and average load | Uptime figures and graphs | `noc_history.db`, `noc_status.json` |
| Event log: what happened and when, including login names and the addresses logins came from | To find out what went wrong | `noc_events.log` |
| The address of the NOC you connect to, window settings, login cookies and choices such as the theme | To start where you left off | `desktop.json` and the `window` folder, or your web browser |

**Where:** desktop 3.x uses `%LOCALAPPDATA%\REGTeches\NOC Dashboard`. The web edition uses its data folder (`NOC_DATA_DIR`, `/data` in Docker) or the folder it runs from. Desktop 2.5 uses the folder it runs from, with the names `noc_config.json` and `noc_sms_config.json`.

## What it sends, and where

- **Your own servers and devices:** checks, and the logins you entered for them, to read their state or open a share.
- **Alerts, only to the services you fill in:** the name of the server, what is wrong and the time. Email goes through the mail server you choose (Gmail by default), with your email login. Text messages go by email to the mobile carrier's gateway, so that carrier sees the phone number and the message. ntfy, Discord, Slack, Telegram, Pushover and webhooks receive the message and your token for them.
- **Web pages you ask it to watch** receive a normal page request.
- **Speed test:** when you start one, the speed test service sees your internet address.
- **jsDelivr:** the pages load the graph library, the camera player and some icons from this public service, which sees your internet address and which file was asked for.

The optional **status page** can be opened without a login. It shows only the names, state and uptime of servers you tick for it. The optional **agents** answer requests from your NOC with system information such as processor, memory, disks and running programs.

## How it is protected

- **The files are not encrypted.** Passwords, app passwords, API keys and tokens in them are readable by anyone who can open the folder. Use a computer account only you use, limit access to the folder, and consider disk encryption such as BitLocker.
- Use an email *app password*, never your main password.
- The web edition needs a login. It uses plain HTTP unless you put it behind HTTPS, so do not expose it to the internet without that.
- Desktop 3.x gives share passwords to Windows directly, not on a command line. If you open or map a share, Windows may keep that connection itself.

## How long it is kept, and how to delete it

Check history is deleted after 31 days and speed tests after the last 48. Settings and the event log stay until you delete them. Desktop 2.5 keeps the last 10 copies of its server list (`noc_config_backup_*.json`) next to the program. Backup files made by any edition can contain the same data.

To delete everything, close the program and delete the data folder named above, any `backups` folder and any configuration you exported. With Docker, also delete the data volume. Uninstalling or deleting the EXE does not remove the data folder. Messages already sent stay with the services that received them.

## Who receives data

REGTeches and Ronald Goodchild receive nothing. The program has no telemetry, no advertising, no account with us and no server of ours. Data leaves your computer only for the connections listed above, which you set up or start yourself. The companies behind those services handle what they receive under their own privacy policies.

Downloading from GitHub, winget or Scoop is covered by the privacy policies of those services.

## Your consent and choices

Everything stored is something you typed in, or the result of a task you started or switched on. Every field for logins and alerts is optional. You can clear it, switch the feature off, or delete the files at any time.

## Other people's data

If you enter someone else's details, such as a phone number for alerts, make sure they agree to it.

## Changes and contact

Changes to this policy are made in this file; its history on GitHub shows every version. Questions: open an issue in this repository. To report a security problem, use "Report a vulnerability" on the Security tab. Please do not put passwords or private addresses in an issue.
