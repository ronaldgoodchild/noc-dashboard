"""Data for the Network page: DHCP, DNS, DNS filtering and the devices on the network.

Three sources, all optional, all read-only. A panel without a source says so; nothing is made up.
  checks    the NOC itself: asks your DNS servers a question every minute, and pings the
            addresses of your networks every 10 minutes to see which ones answer
  router    an OpenWrt / GL.iNet router over SSH, with a key that can run only COMMAND below:
            the DHCP leases, the counters of dnsmasq and the open connections (for the map)
  adguard   the web API of AdGuard Home: top domains, blocked names, clients, query types
Settings are in noc_network.json; the numbers over time are in the saved history.
"""
import base64
import ipaddress
import json
import os
import random
import re
import socket
import struct
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlencode, urlsplit

import noc_places

EVERY = 60                  # seconds between two rounds
SWEEP_EVERY = 600           # looking for devices is slower and changes less
MAX_HOSTS = 1024            # biggest network that is searched (a /22)
SWEEP_WORKERS = 32
QUERY_SAMPLE = 1000         # newest AdGuard Home queries used for the query types and the cache
SEEN_KEEP = 86400           # a device that stopped answering stays in the list for a day

TEST_NAME = "example.com"               # signed with DNSSEC, always there
BROKEN_NAME = "dnssec-failed.org"       # its DNSSEC signature is wrong on purpose
AD_NAME = "doubleclick.net"             # on every blocklist

# Runs on the router. Only reads; leaves out "uci show network", which holds passwords and VPN keys.
# No single or double quotes in here: it travels inside both (see key_line and setup_command).
COMMAND = ("echo ==time; date +%s; echo ==leases; cat /tmp/dhcp.leases; "
           "echo ==metrics; ubus call dnsmasq metrics; echo ==pools; "
           "for i in $(uci -q show dhcp|grep =dhcp$|cut -d. -f2|cut -d= -f1); do "
           "echo $i,$(uci -q get network.$i.ipaddr),$(uci -q get network.$i.netmask),"
           "$(uci -q get dhcp.$i.start),$(uci -q get dhcp.$i.limit),$(uci -q get dhcp.$i.ignore); done; "
           "echo ==reserved; uci -q show dhcp|grep -c =host$; "
           "echo ==connections; cat /proc/net/nf_conntrack; echo ==end")


# ─── DNS question ────────────────────────────────────────────────────────────

def _packet(name, qtype, dnssec):
    number = random.randrange(65536)
    head = struct.pack(">6H", number, 0x0120, 1, 0, 0, 1 if dnssec else 0)     # recursion + authentic data wanted
    body = b"".join(bytes([len(p)]) + p for p in name.encode("ascii").split(b".")) + b"\0"
    body += struct.pack(">2H", qtype, 1)
    if dnssec:
        body += b"\0" + struct.pack(">HHIH", 41, 1232, 0x8000, 0)
    return number, head + body


def _skip_name(data, at):
    while data[at]:
        if data[at] & 0xC0:
            return at + 2
        at += data[at] + 1
    return at + 1


def _read_name(data, at):
    parts, jumps = [], 0
    while data[at] and jumps < 20:
        if data[at] & 0xC0:
            at, jumps = struct.unpack(">H", data[at:at + 2])[0] & 0x3FFF, jumps + 1
            continue
        parts.append(data[at + 1:at + 1 + data[at]].decode("ascii", "replace"))
        at += data[at] + 1
    return ".".join(parts)


def ask_dns(server, name, qtype=1, dnssec=False, timeout=2, port=53):
    """Ask one DNS server one question. {"ms", "code", "answers"}, or None without a usable answer."""
    number, packet = _packet(name, qtype, dnssec)
    try:
        family = socket.AF_INET6 if ":" in server else socket.AF_INET
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.settimeout(timeout)
            s.connect((server, port))       # answers from another address are not accepted
            start = time.perf_counter()
            s.send(packet)
            data = s.recv(4096)
            ms = (time.perf_counter() - start) * 1000
        got, flags, questions, count = struct.unpack(">4H", data[:8])
        if got != number or not flags & 0x8000:
            return None
        at, answers = 12, []
        for _ in range(questions):
            at = _skip_name(data, at) + 4
        for _ in range(count):
            at = _skip_name(data, at)
            kind, _cls, _ttl, size = struct.unpack(">HHIH", data[at:at + 10])
            at += 10
            if kind == 1 and size == 4:
                answers.append(socket.inet_ntoa(data[at:at + 4]))
            elif kind == 12:
                answers.append(_read_name(data, at))
            at += size
        return {"ms": round(ms, 1), "code": flags & 15, "answers": answers}
    except (OSError, struct.error, IndexError):
        return None


def check_dns(server, ask=ask_dns):
    """Is this DNS server up, how fast is it, does it check DNSSEC, does it block ads?"""
    # A random name is never in the cache, so this is the time of a real look-up
    fresh = ask(server, f"noc-{random.randrange(16 ** 8):08x}.{TEST_NAME}")
    known = ask(server, TEST_NAME)
    if not known and not fresh:
        return {"ip": server, "online": False, "ms": None, "cached_ms": None, "dnssec": None, "blocks_ads": None}
    good = known and known["code"] == 0
    broken = ask(server, BROKEN_NAME, dnssec=True, timeout=4) if good else None
    ad = ask(server, AD_NAME) if good else None
    blocks = None
    if ad:
        blocks = ad["code"] == 3 or (ad["code"] == 0 and all(a.startswith(("0.", "127.")) for a in ad["answers"]))
    return {"ip": server, "online": True, "ms": fresh["ms"] if fresh else None,
            "cached_ms": known["ms"] if known else None,
            "dnssec": None if not broken else broken["code"] == 2, "blocks_ads": blocks}


# ─── Router (OpenWrt / GL.iNet) ──────────────────────────────────────────────

def parse_router(text):
    """The output of COMMAND as {"now", "leases", "metrics", "pools", "reserved"}."""
    parts, name = {}, None
    for line in text.splitlines():
        if line.startswith("=="):
            name = line[2:].strip()
            parts[name] = []
        elif name:
            parts[name].append(line.strip())
    if "leases" not in parts or "end" not in parts:
        raise ValueError("The router did not send the expected answer. Is the key line complete?")

    first = lambda key: (parts.get(key) or [""])[0]         # noqa: E731
    now = int(first("time")) if first("time").isdigit() else int(time.time())
    leases = []
    for line in parts["leases"]:
        words = line.split()
        if len(words) < 4 or not words[0].isdigit() or not _is_ip(words[2], 4):
            continue                                        # IPv6 leases have another layout
        ends = int(words[0])
        leases.append({"ip": words[2], "mac": words[1].upper(), "name": "" if words[3] == "*" else words[3],
                       "left": None if ends == 0 else max(0, ends - now)})
    pools = []
    for line in parts.get("pools", []):
        words = line.split(",")
        if len(words) != 6 or words[5] == "1":              # ignore=1: no DHCP on this network
            continue
        try:
            address = words[1].split()[0]
            net = ipaddress.ip_interface(address if "/" in address else f"{address}/{words[2] or '255.255.255.0'}")
            pools.append({"name": words[0], "cidr": str(net.network), "router": str(net.ip),
                          "size": int(words[4] or 150)})     # 150: the default of dnsmasq on OpenWrt
        except (ValueError, IndexError):
            continue
    try:
        found = json.loads("\n".join(parts.get("metrics", [])) or "{}")
        metrics = {k: v for k, v in found.items() if isinstance(v, int)}
    except (ValueError, AttributeError):
        metrics = {}
    return {"now": now, "leases": leases, "metrics": metrics, "pools": pools,
            "reserved": int(first("reserved")) if first("reserved").isdigit() else 0,
            # None: the router runs the command of an older version
            "connections": noc_places.parse_connections(parts["connections"]) if "connections" in parts else None}


def make_key(path):
    """Make the SSH key of the NOC for the router (once). Returns the public half."""
    from cryptography.hazmat.primitives import serialization as s
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not os.path.exists(path):
        raw = Ed25519PrivateKey.generate().private_bytes(
            s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption())
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(raw)
    with open(path, "rb") as f:
        key = s.load_ssh_private_key(f.read(), None)
    return key.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode()


def key_line(public):
    """The authorized_keys line: this key can run COMMAND and nothing else."""
    return f'command="{COMMAND}",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty {public} noc-dashboard'


def setup_command(public):
    """What the owner runs on the router, once."""
    keys = "/etc/dropbear/authorized_keys"      # an older line of the NOC goes first, or it would win
    return (f"touch {keys}; sed -i '/ noc-dashboard$/d' {keys}; echo '{key_line(public)}' >> {keys}"
            f" && chmod 600 {keys} && echo Done")


def ask_router(host, user, key_file, known_hosts):
    import paramiko
    client = paramiko.SSHClient()
    # Trust the router the first time and remember it; a changed host key is refused
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        open(known_hosts, "a").close()
        client.load_host_keys(known_hosts)
        name, _, port = host.partition(":")
        client.connect(name, port=int(port or 22), username=user, key_filename=key_file, timeout=10,
                       banner_timeout=10, auth_timeout=10, look_for_keys=False, allow_agent=False)
        _in, out, _err = client.exec_command(COMMAND, timeout=20)
        return parse_router(out.read(16_000_000).decode("utf-8", "replace"))
    except paramiko.AuthenticationException:
        raise ValueError("The router does not know the key of the NOC yet") from None
    except paramiko.BadHostKeyException:
        raise ValueError("The router has another SSH host key than before (new or reset router?). "
                         "If that is right, remove its line from noc_known_hosts") from None
    except paramiko.SSHException as e:
        raise ValueError(f"SSH problem: {e}") from None
    finally:
        client.close()


# ─── AdGuard Home ────────────────────────────────────────────────────────────

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):      # the password must not follow to another address
        return None


_opener = urllib.request.build_opener(_NoRedirect)
THREATS = {"FilteredSafeBrowsing": ("Malware or phishing blocked", "High"),
           "FilteredParental": ("Adult site blocked", "Medium"),
           "FilteredBlockedService": ("Blocked service", "Low"),
           "FilteredBlackList": ("Blocked by a filter list", "Low")}


def _adguard_get(cfg, path, **query):
    url = cfg["url"].rstrip("/") + "/control/" + path + ("?" + urlencode(query, doseq=True) if query else "")
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    if cfg.get("user"):
        login = f"{cfg['user']}:{cfg.get('password', '')}".encode()
        req.add_header("Authorization", "Basic " + base64.b64encode(login).decode())
    try:
        with _opener.open(req, timeout=10) as r:
            return json.loads(r.read(20_000_000))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ValueError("AdGuard Home refused the username or password") from None
        if e.code == 502:
            raise ValueError("AdGuard Home is not running (the router answers for it: error 502)") from None
        raise ValueError(f"AdGuard Home answered with error {e.code}") from None
    except ValueError:
        raise ValueError("This address does not answer like AdGuard Home") from None


def _top(entries, limit=10):
    """AdGuard's [{"name": count}, ...] as [[name, count], ...]."""
    return [[str(k), int(v)] for e in (entries or [])[:limit] for k, v in e.items()]


def ask_adguard(cfg, get=_adguard_get):
    status, stats = get(cfg, "status"), get(cfg, "stats")
    if not isinstance(status, dict) or not isinstance(stats, dict) or "num_dns_queries" not in stats:
        raise ValueError("This address does not answer like AdGuard Home")
    log = (get(cfg, "querylog", limit=QUERY_SAMPLE) or {}).get("data") or []
    blocked = (get(cfg, "querylog", limit=50, reason=list(THREATS)) or {}).get("data") or []
    try:
        dns = get(cfg, "dns_info") or {}
    except (ValueError, OSError):
        dns = {}
    kinds = Counter((q.get("question") or {}).get("type") or "?" for q in log)
    clients = {}
    for q in log:
        name = (q.get("client_info") or {}).get("name")
        if name:
            clients[q.get("client")] = name
    events = []
    for q in blocked:
        if q.get("reason") in THREATS:
            what, severity = THREATS[q["reason"]]
            events.append({"time": q.get("time"), "event": what, "severity": severity,
                           "domain": (q.get("question") or {}).get("name", ""), "client": q.get("client", "")})
    return {
        "version": status.get("version"), "protection": bool(status.get("protection_enabled")),
        "dnssec": dns.get("dnssec_enabled"),
        # Statistics cover the period chosen in AdGuard Home: hours for a day, days for longer
        "units": stats.get("time_units") or "hours",
        "periods": len(stats.get("dns_queries") or []),
        "queries": stats["num_dns_queries"],
        "blocked": stats.get("num_blocked_filtering") or 0,
        "threats": stats.get("num_replaced_safebrowsing") or 0,
        "adult": stats.get("num_replaced_parental") or 0,
        "safesearch": stats.get("num_replaced_safesearch") or 0,
        "ms": round((stats.get("avg_processing_time") or 0) * 1000, 1),
        "queries_over_time": stats.get("dns_queries") or [],
        "blocked_over_time": [a + b + c for a, b, c in zip(
            stats.get("blocked_filtering") or [], stats.get("replaced_safebrowsing") or [],
            stats.get("replaced_parental") or [])],
        "top_domains": _top(stats.get("top_queried_domains")),
        "top_blocked": _top(stats.get("top_blocked_domains")),
        "top_clients": _top(stats.get("top_clients")),
        "client_names": clients,
        "sample": len(log), "types": kinds.most_common(),
        "cache_pct": round(100 * sum(bool(q.get("cached")) for q in log) / len(log), 1) if log else None,
        "events": events,
        "sites": {a["value"]: (q.get("question") or {}).get("name", "") for q in reversed(log)
                  for a in q.get("answer") or [] if a.get("type") in ("A", "AAAA") and a.get("value")},
    }


# ─── Settings ────────────────────────────────────────────────────────────────

def _is_ip(text, version=None):
    try:
        ip = ipaddress.ip_address(text)
        return version is None or ip.version == version
    except ValueError:
        return False


def clean_config(data, old=None):
    """Check what comes from the form. Returns (config, None) or (None, what is wrong)."""
    old = old or {}
    data = data if isinstance(data, dict) else {}
    servers = [str(s).strip() for s in data.get("dns_servers") or [] if str(s).strip()]
    for s in servers:
        if not _is_ip(s):
            return None, f"DNS server: {s} is not an IP address"
    if len(servers) > 6:
        return None, "At most 6 DNS servers"
    subnets = []
    for net in data.get("subnets") or []:
        net = net if isinstance(net, dict) else {}
        text = str(net.get("cidr") or "").strip()
        if not text:
            continue
        try:
            cidr = ipaddress.IPv4Network(text, strict=False)
        except ValueError:
            return None, f"Network: {text} is not right. Example: 192.168.1.0/24"
        if not cidr.is_private:
            return None, f"Network: {text} is not a private network, so it is not yours to search"
        if cidr.num_addresses > MAX_HOSTS:
            return None, f"Network: {text} is too big (at most {MAX_HOSTS} addresses, a /22)"
        subnets.append({"name": str(net.get("name") or "").strip()[:40] or str(cidr), "cidr": str(cidr)})
    if len(subnets) > 8:
        return None, "At most 8 networks"
    router = data.get("router") if isinstance(data.get("router"), dict) else {}
    host = str(router.get("host") or "").strip()
    if host and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*(:\d{1,5})?", host):
        return None, "Router: type its address, for example 192.168.1.1"
    user = str(router.get("user") or "root").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,32}", user):
        return None, "Router: that username is not right"
    ad = data.get("adguard") if isinstance(data.get("adguard"), dict) else {}
    url = str(ad.get("url") or "").strip().rstrip("/")
    before = old.get("adguard") or {}
    password = str(ad.get("password") or "")
    if url:
        try:
            parts = urlsplit(url)
            good = parts.scheme in ("http", "https") and parts.hostname and not parts.username
        except ValueError:
            good = False
        if not good:
            return None, "AdGuard Home: the address must start with http:// or https://"
        # An empty box keeps the password, but only for the same address and name: it is never sent elsewhere
        if not password and url == before.get("url") and str(ad.get("user") or "").strip() == before.get("user"):
            password = before.get("password", "")
    home = data.get("home")
    if home:
        try:
            home = [round(float(x), 2) for x in home]
            if len(home) != 2 or not (-90 <= home[0] <= 90 and -180 <= home[1] <= 180):
                raise ValueError
        except (TypeError, ValueError):
            return None, "Home on the map: type latitude and longitude, for example 40.7, -74.0"
    return {"home": home or None, "dns_servers": servers, "subnets": subnets, "router": {"host": host, "user": user},
            "adguard": {"url": url, "user": str(ad.get("user") or "").strip(),
                        "password": password if url else ""}}, None


def suggest(ips):
    """The private /24 most servers of the NOC are in: a first guess for the setup form."""
    nets = Counter()
    for ip in ips:
        ip = str(ip).split(":")[0]
        if _is_ip(ip, 4) and ipaddress.ip_address(ip).is_private and not ipaddress.ip_address(ip).is_loopback:
            nets[ipaddress.ip_network(f"{ip}/24", strict=False)] += 1
    if not nets:
        return None
    net = nets.most_common(1)[0][0]
    return {"cidr": str(net), "router": str(net.network_address + 1)}


# ─── The collector ───────────────────────────────────────────────────────────

class Network:
    """Keeps the newest answer of every source, and saves the numbers for the graphs."""

    def __init__(self, folder, history, ping, log=lambda msg, level: None):
        self.folder, self.history, self.ping, self.log = folder, history, ping, log
        self.config = clean_config({})[0]
        self.sources = {}       # name -> {"ok", "error", "updated", "data"}
        self.devices = {}       # ip -> {"name", "ms", "seen", "first"}
        self.swept = 0
        self.countries = noc_places.CountryList(lambda: os.path.join(self.folder(), "noc_countries.csv.gz"))
        self.places = noc_places.Places(self.countries)
        self.rates = {}         # DHCP and DNS requests per minute, from the router
        self._counters = None   # last dnsmasq counters: (when, metrics)
        self._wake, self._lock = threading.Event(), threading.RLock()
        self.load()

    @property
    def path(self):
        return os.path.join(self.folder(), "noc_network.json")

    @property
    def key_file(self):
        return os.path.join(self.folder(), "noc_router_key")

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                config, problem = clean_config(json.load(f))
        except FileNotFoundError:
            config, problem = clean_config({})
        except (OSError, ValueError) as e:
            config, problem = None, str(e)
        if problem:
            self.log(f"Network page settings not loaded: {problem}", "ERROR")
            return
        self._use(config)

    def _use(self, config):
        with self._lock:
            old, self.config = self.config, config
            if old["subnets"] != config["subnets"]:
                self.devices, self.swept = {}, 0
                self.sources.pop("devices", None)
            for name, key in (("router", "router"), ("adguard", "adguard"), ("dns", "dns_servers")):
                if old[key] != config[key]:
                    self.sources.pop(name, None)
            if old["router"] != config["router"]:
                self._counters, self.rates = None, {}
                self.places = noc_places.Places(self.countries)

    def save(self, config):
        tmp = self.path + ".tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        os.replace(tmp, self.path)
        self._use(config)
        self._wake.set()        # ask the new sources now, not in a minute

    def _ask(self, name, work, config):
        """Run one source; a failure keeps the reason and drops the old numbers, so nothing stale looks live."""
        before = self.sources.get(name) or {}
        try:
            result = {"ok": True, "error": None, "updated": time.time(), "data": work()}
        except Exception as e:      # one broken source must not stop the others
            text = str(e) or e.__class__.__name__
            if isinstance(e, (OSError, EOFError)) and not isinstance(e, urllib.error.HTTPError):
                text = f"No answer ({text})"
            result = {"ok": False, "error": text[:300], "updated": time.time(), "data": None}
            if before.get("error") != result["error"]:
                self.log(f"Network page: {name}: {result['error']}", "WARN")
        with self._lock:
            if config is not self.config:       # changed in the meantime: this answer is about the old settings
                return None
            self.sources[name] = result
        return result["data"]

    def _sweep(self, config):
        """Ping every address of the networks and ask the DNS server for the names."""
        hosts = [str(ip) for net in config["subnets"] for ip in ipaddress.ip_network(net["cidr"]).hosts()]
        now, found = time.time(), 0
        dns = config["dns_servers"][0] if config["dns_servers"] else None
        with ThreadPoolExecutor(SWEEP_WORKERS) as pool:
            answers = [(ip, ms) for ip, (up, ms) in zip(hosts, pool.map(lambda ip: self.ping(ip, 1), hosts)) if up]
            names = list(pool.map(lambda a: self._name_of(dns, a[0]), answers)) if dns else [""] * len(answers)
        with self._lock:
            if config is not self.config:
                return None
            for (ip, ms), name in zip(answers, names):
                old = self.devices.get(ip) or {}
                self.devices[ip] = {"name": name or old.get("name", ""), "ms": ms, "seen": now,
                                    "first": old.get("first", now)}
                found += 1
            self.devices = {ip: d for ip, d in self.devices.items() if now - d["seen"] < SEEN_KEEP}
            self.swept = now
        return {"online": found, "searched": len(hosts)}

    @staticmethod
    def _name_of(dns, ip):
        answer = ask_dns(dns, ipaddress.ip_address(ip).reverse_pointer, 12)
        return answer["answers"][0].split(".")[0] if answer and answer["answers"] else ""

    def _rates(self, metrics, now):
        """Per minute since the last round, from counters that start at 0 when dnsmasq restarts."""
        before, self._counters = self._counters, (now, metrics)
        if not before or not metrics or not 20 <= now - before[0] <= 600:
            return {}
        change = {k: v - before[1].get(k, 0) for k, v in metrics.items()}
        if any(v < 0 for k, v in change.items() if not k.startswith("dnssec_max")):
            return {}
        minutes = (now - before[0]) / 60
        local = change.get("dns_local_answered", 0) + change.get("dns_stale_answered", 0)
        asked = local + change.get("dns_queries_forwarded", 0) + change.get("dns_auth_answered", 0)
        rates = {"dhcp_rate": change.get("dhcp_request", 0) / minutes, "dns_rate": asked / minutes}
        if asked:
            rates["cache_pct"] = 100 * local / asked
        return rates

    def collect(self):
        """One round: ask every source that is set up, and save the numbers."""
        config, saved = self.config, {}
        jobs = {}
        if config["dns_servers"]:
            jobs["dns"] = lambda: [check_dns(s) for s in config["dns_servers"]]
        if config["router"]["host"] and os.path.exists(self.key_file):
            jobs["router"] = lambda: ask_router(config["router"]["host"], config["router"]["user"], self.key_file,
                                                os.path.join(self.folder(), "noc_known_hosts"))
        if config["adguard"]["url"]:
            jobs["adguard"] = lambda: ask_adguard(config["adguard"])
        if config["subnets"] and time.time() - self.swept >= SWEEP_EVERY - EVERY / 2:
            jobs["devices"] = lambda: self._sweep(config)
        if not jobs:
            return
        with ThreadPoolExecutor(len(jobs)) as pool:
            got = dict(zip(jobs, pool.map(lambda item: self._ask(*item, config), jobs.items())))
        if config is not self.config:
            return
        now = time.time()
        if got.get("dns"):
            times = [s["ms"] for s in got["dns"] if s["ms"] is not None]
            saved["dns_up"] = 100 * sum(s["online"] for s in got["dns"]) / len(got["dns"])
            if times:
                saved["dns_ms"] = sum(times) / len(times)
        if got.get("devices"):
            saved["devices"] = got["devices"]["online"]
        self.rates = self._rates(got["router"]["metrics"], now) if got.get("router") else {}
        if got.get("router"):
            saved["leases"] = len(got["router"]["leases"])
            saved.update(self.rates)
            with self._lock:
                self.places.add(got["router"]["connections"] or [], now)
        if got.get("adguard"):
            saved["ad_queries"] = got["adguard"]["queries"]
            saved["ad_blocked"] = sum(got["adguard"][k] for k in ("blocked", "threats", "adult"))
        history = self.history()
        if saved and history:
            history.record_net(saved, now)

    def loop(self):
        while True:
            started = time.time()
            self._wake.clear()
            try:
                self.collect()
            except Exception as e:
                self.log(f"Network page: {e}", "ERROR")
            self._wake.wait(max(5, EVERY - (time.time() - started)))

    # ── What the page shows ──────────────────────────────────────────────────

    def _subnets(self, router):
        """Use of every network: leases of the DHCP pool when the router tells, else addresses that answer."""
        now, rows, done = time.time(), [], set()
        names = {n["cidr"]: n["name"] for n in self.config["subnets"]}
        inside = lambda ips, cidr: sum(ipaddress.ip_address(i) in ipaddress.ip_network(cidr) for i in ips)   # noqa: E731
        for pool in (router or {}).get("pools", []):
            used = inside([x["ip"] for x in router["leases"]], pool["cidr"])
            rows.append({"name": names.get(pool["cidr"], pool["name"]), "cidr": pool["cidr"], "used": used,
                         "size": pool["size"], "kind": "leases",
                         "pct": min(100, round(100 * used / pool["size"])) if pool["size"] else None})
            done.add(pool["cidr"])
        up = [ip for ip, d in self.devices.items() if now - d["seen"] < 2 * SWEEP_EVERY]
        for net in self.config["subnets"]:
            if net["cidr"] in done or not self.swept:
                continue
            size = max(1, ipaddress.ip_network(net["cidr"]).num_addresses - 2)
            used = inside(up, net["cidr"])
            rows.append({"name": net["name"], "cidr": net["cidr"], "used": used, "size": size, "kind": "answering",
                         "pct": round(100 * used / size)})
        return rows

    def _devices(self, router, nodes):
        """Every device the NOC knows of: DHCP leases and addresses that answer, with the name the NOC uses."""
        now, rows = time.time(), {}
        for lease in (router or {}).get("leases", []):
            rows[lease["ip"]] = {**lease, "lease": True, "online": None, "seen": None}
        for ip, d in self.devices.items():
            row = rows.setdefault(ip, {"ip": ip, "mac": "", "name": "", "left": None, "lease": False})
            row.update(ms=d["ms"], online=now - d["seen"] < 2 * SWEEP_EVERY, seen=int(d["seen"]), name=row["name"] or d["name"])
        nets = [(ipaddress.ip_network(s["cidr"]), s["name"]) for s in self._subnets(router)]
        for ip, row in rows.items():
            row["noc"] = nodes.get(ip, "")
            row["net"] = next((name for net, name in nets if ipaddress.ip_address(ip) in net), "")
            if self.swept and row["online"] is None and any(ipaddress.ip_address(ip) in net for net, _ in nets):
                row["online"] = False
        return sorted(rows.values(), key=lambda r: ipaddress.ip_address(r["ip"]))

    def view(self, nodes):
        """Everything the page needs, without passwords. nodes: {ip: name} of the servers in the NOC."""
        with self._lock:
            config, sources = self.config, dict(self.sources)
            data = lambda name: (sources.get(name) or {}).get("data")       # noqa: E731
            router = data("router")
            wanted = {"dns": bool(config["dns_servers"]), "devices": bool(config["subnets"]),
                      "router": bool(config["router"]["host"]), "adguard": bool(config["adguard"]["url"])}
            return {
                "sources": {name: {"set_up": on, "ok": (sources.get(name) or {}).get("ok"),
                                   "error": (sources.get(name) or {}).get("error"),
                                   "updated": (sources.get(name) or {}).get("updated")}
                            for name, on in wanted.items()},
                "dns": data("dns") or [],
                "router": {"host": config["router"]["host"], "reserved": router["reserved"],
                           "leases": len(router["leases"])} if router else None,
                "rates": {k: round(v, 2) for k, v in self.rates.items()},
                "adguard": {k: v for k, v in data("adguard").items() if k != "sites"} if data("adguard") else None,
                "map": {**self.places.view((data("adguard") or {}).get("sites")), "home": config["home"],
                        "connected": bool(router and router["connections"] is not None)},
                "subnets": self._subnets(router),
                "devices": self._devices(router, nodes),
                "swept": int(self.swept) or None,
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }

    def public_config(self):
        """The settings for the form: without the password, with the line for the router."""
        config = json.loads(json.dumps(self.config))
        config["adguard"]["password_set"] = bool(config["adguard"].pop("password", ""))
        return config
