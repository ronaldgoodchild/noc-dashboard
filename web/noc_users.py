"""Logins for the web NOC: more people, two-step sign-in (2FA) and the lock after wrong passwords.

The first login (the "owner") stays in noc_settings.json, where the installer and the portable
window look for it. It is always an administrator and cannot be deleted, so there is always
somebody who can manage the rest. Everybody else, and all 2FA data, is in noc_users.json:

  {"users": [{"id", "name", "role", "pass_hash", "totp", "backup"}], "owner": {"totp", "backup"}}

This file knows nothing about Flask; noc_web.py does the pages.
"""
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import struct
import threading
import time
import urllib.parse

from werkzeug.security import check_password_hash, generate_password_hash

OWNER_ID = "owner"
ROLES = ("admin", "viewer")
MIN_PASSWORD_LEN = 8
MAX_FAILS = 5                  # wrong tries before the lock
LOCK_SECONDS = 15 * 60         # how long the lock lasts, and how long a wrong try counts
IP_MAX_FAILS = 30              # wrong tries from one address, whatever names it used
STEP = 30                      # seconds a 2FA code is shown
BACKUP_CODES = 10
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


# ─── 2FA codes (TOTP, RFC 6238: works with every authenticator app) ──────────

def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp(secret, step):
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    pos = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[pos:pos + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_step(secret, code, now=None):
    """The time step a code belongs to, or None. One step early or late is fine: clocks differ."""
    code = re.sub(r"\s", "", str(code or ""))
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    current = int((time.time() if now is None else now) // STEP)
    return next((s for s in (current, current - 1, current + 1) if hmac.compare_digest(totp(secret, s), code)), None)


def otp_uri(secret, name, issuer="NOC Dashboard"):
    label = urllib.parse.quote(f"{issuer}:{name}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={urllib.parse.quote(issuer)}"


def qr_svg(text):
    """QR picture as SVG, made here: the secret never goes to another service. "" without segno."""
    try:
        import segno
    except ImportError:
        return ""
    return segno.make(text, error="m").svg_inline(scale=5, border=3, dark="#000", light="#fff")


def _code_hash(code):
    return hashlib.sha256(re.sub(r"[^a-z0-9]", "", str(code or "").lower()).encode()).hexdigest()


# ─── The lock after wrong passwords ──────────────────────────────────────────

class LoginGuard:
    """Counts wrong tries per key and says how long a key is locked. In memory: a restart clears it."""

    def __init__(self):
        self._fails = {}
        self._lock = threading.Lock()

    def wait(self, *keys):
        """Seconds until all these keys may try again; 0 = go ahead."""
        now, longest = time.time(), 0
        with self._lock:
            for key, limit in keys:
                times = [t for t in self._fails.get(key, ()) if now - t < LOCK_SECONDS]
                if len(times) >= limit:
                    longest = max(longest, times[-1] + LOCK_SECONDS - now)
        return longest

    def fail(self, *keys):
        """Note a wrong try. True when this one starts a lock."""
        now, locked = time.time(), False
        with self._lock:
            if len(self._fails) > 5000:         # someone trying endless names must not fill the memory
                self._fails = {k: v for k, v in self._fails.items() if now - v[-1] < LOCK_SECONDS}
            for key, limit in keys:
                times = [t for t in self._fails.get(key, ()) if now - t < LOCK_SECONDS] + [now]
                self._fails[key] = times[-limit:]
                locked = locked or len(times) == limit
        return locked

    def clear(self, *keys):
        with self._lock:
            for key, _limit in keys:
                self._fails.pop(key, None)


def client_ip(remote, forwarded, trusted):
    """The visitor's address. X-Forwarded-For counts only when a trusted proxy sent the request:
    anybody else could write any address in it and never be locked."""
    networks = []
    for item in trusted if isinstance(trusted, list) else []:
        try:
            networks.append(ipaddress.ip_network(str(item).strip(), strict=False))
        except ValueError:
            pass

    def is_proxy(text):
        try:
            address = ipaddress.ip_address(text)
        except ValueError:
            return False
        return any(address in n for n in networks if n.version == address.version)

    found = str(remote or "")
    for hop in reversed([h.strip() for h in str(forwarded or "").split(",")]):
        if not is_proxy(found):
            break
        try:
            found = str(ipaddress.ip_address(hop))
        except ValueError:
            break
    return found


# ─── The list of logins ──────────────────────────────────────────────────────

def valid_file(data):
    """Is this the content of a noc_users.json? Used before a backup is restored."""
    return (isinstance(data, dict) and isinstance(data.get("users"), list)
            and isinstance(data.get("owner", {}), dict)
            and all(isinstance(u, dict) and isinstance(u.get("id"), str) and u["id"] not in ("", OWNER_ID)
                    and isinstance(u.get("name"), str) and u.get("role") in ROLES
                    and isinstance(u.get("pass_hash"), str) and u["pass_hash"] for u in data["users"]))


def password_problem(password):
    if len(str(password or "")) < MIN_PASSWORD_LEN:
        return f"The password needs at least {MIN_PASSWORD_LEN} characters"
    return ""


class Users:
    """path and settings are functions, so a changed file name or setting counts at once."""

    def __init__(self, path, settings):
        self._path, self._settings = path, settings
        self._lock = threading.RLock()
        self._used_steps = {}          # login id -> last 2FA time step used: a code works only once

    def _read(self):
        """The file is read every time: small, and a reset from the command line works at once.

        A damaged file raises an error instead of counting as empty, because that would
        switch off everybody's 2FA."""
        try:
            with self._lock, open(self._path(), encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return {"users": [], "owner": {}}
        if not valid_file(data):
            raise RuntimeError("noc_users.json is damaged")
        data.setdefault("owner", {})
        return data

    def _write(self, data):
        path = self._path()
        text = json.dumps(data, indent=2, ensure_ascii=False)
        tmp = path + ".tmp"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)

    def _owner(self, data):
        cfg = self._settings()
        return {"id": OWNER_ID, "name": str(cfg.get("auth_user") or "admin"), "role": "admin",
                "pass_hash": cfg.get("auth_pass_hash") or "", "plain": str(cfg.get("auth_pass") or ""),
                **{k: data["owner"].get(k) for k in ("totp", "backup")}}

    def all(self):
        """Everybody; the owner is always the first."""
        data = self._read()
        return [self._owner(data)] + data["users"]

    def get(self, uid):
        return next((u for u in self.all() if u["id"] == uid), None) if uid else None

    def by_name(self, name):
        """The owner's name is exact, as it always was; the others do not care about capitals."""
        users = self.all()
        if hmac.compare_digest(str(name).encode(), users[0]["name"].encode()):
            return users[0]
        return next((u for u in users[1:] if u["name"].lower() == str(name).strip().lower()), None)

    @staticmethod
    def password_ok(user, password):
        password = str(password or "")
        if user and not user.get("pass_hash"):       # first-run password that was never changed
            plain = user.get("plain") or ""
            return bool(plain) and hmac.compare_digest(password.encode(), plain.encode())
        try:                                         # an unknown name takes as long as a known one
            return check_password_hash(user["pass_hash"] if user else _DUMMY_HASH, password) and bool(user)
        except (ValueError, TypeError):
            return False

    @staticmethod
    def stamp(user, key):
        """Changes with the password and with 2FA, so older sign-ins of that person stop working."""
        text = "|".join(str(user.get(k) or "") for k in ("id", "pass_hash", "plain", "totp"))
        return hmac.new(str(key).encode(), text.encode(), hashlib.sha256).hexdigest()[:32]

    # Changes. Each one reads, changes and writes under the lock.

    def _change(self, uid, change):
        with self._lock:
            data = self._read()
            entry = data["owner"] if uid == OWNER_ID else next((u for u in data["users"] if u["id"] == uid), None)
            if entry is None:
                raise ValueError("That login does not exist any more")
            result = change(entry)
            self._write(data)
            return result

    def add(self, name, password, role):
        name = str(name or "").strip()
        problem = password_problem(password)
        if role not in ROLES:
            problem = "The role must be admin or viewer"
        if not re.fullmatch(r"[\w.@+-]{1,40}", name):
            problem = "Use 1 to 40 letters, numbers or . _ - @ + for the username, without spaces"
        if problem:
            raise ValueError(problem)
        user = {"id": secrets.token_hex(8), "name": name, "role": role,
                "pass_hash": generate_password_hash(str(password))}
        with self._lock:
            if any(u["name"].lower() == name.lower() for u in self.all()):
                raise ValueError("That username is already used")
            data = self._read()
            data["users"].append(user)
            self._write(data)
        return user

    def remove(self, uid):
        with self._lock:
            data = self._read()
            data["users"] = [u for u in data["users"] if u["id"] != uid]
            self._write(data)

    def set_password(self, uid, password):
        """Not for the owner: that password is in the settings."""
        problem = password_problem(password)
        if problem or uid == OWNER_ID:
            raise ValueError(problem or "The owner's password is in the settings")
        hashed = generate_password_hash(str(password))
        self._change(uid, lambda u: u.update(pass_hash=hashed))

    def set_role(self, uid, role):
        if role not in ROLES or uid == OWNER_ID:
            raise ValueError("The role must be admin or viewer")
        self._change(uid, lambda u: u.update(role=role))

    def turn_on_2fa(self, uid, secret):
        """Returns the backup codes. They are shown once; only their hashes are kept."""
        letters = "abcdefghjkmnpqrstuvwxyz23456789"
        codes = ["".join(secrets.choice(letters) for _ in range(10)) for _ in range(BACKUP_CODES)]
        codes = [f"{c[:5]}-{c[5:]}" for c in codes]
        self._change(uid, lambda u: u.update(totp=secret, backup=[_code_hash(c) for c in codes]))
        return codes

    def turn_off_2fa(self, uid):
        def change(user):
            user.pop("totp", None)
            user.pop("backup", None)
        self._change(uid, change)

    def note_code(self, uid, step):
        """False when this code (or a newer one) was already used."""
        with self._lock:
            if step <= self._used_steps.get(uid, 0):
                return False
            self._used_steps[uid] = step
            return True

    def code_ok(self, user, code):
        """"app", "backup" or "". A backup code is used up by this."""
        step = totp_step(user["totp"], code)
        if step is not None:
            return "app" if self.note_code(user["id"], step) else ""
        wanted = _code_hash(code)
        with self._lock:
            fresh = self.get(user["id"])
            left = (fresh or {}).get("backup") or []
            if wanted not in left:
                return ""
            self._change(user["id"], lambda u: u.update(backup=[c for c in left if c != wanted]))
        return "backup"
