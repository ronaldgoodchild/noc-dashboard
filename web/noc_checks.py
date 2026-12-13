"""Checks beyond "does the port answer": web pages, their certificates, and jobs that check in.

A server with a "check" in noc_servers.json is watched this way instead of by port or ping:
  {"type": "url", "url": "https://...", "text": "words that must be on the page", "status": 200}
      text and status are optional; without a status, 200-399 counts as good
  {"type": "checkin", "minutes": 1500, "token": "..."}
      a backup or other job opens /checkin/<token>; it is down after that many minutes of silence
"""
import re
import secrets
import socket
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlsplit

MAX_PAGE = 1024 * 1024      # the words to look for must be in the first MB
CERT_EVERY = 3600           # look at a certificate once an hour

# Home-lab pages often have a self-signed certificate: the page may still be fine
_no_verify = ssl.create_default_context()
_no_verify.check_hostname = False
_no_verify.verify_mode = ssl.CERT_NONE

_cert_seen = {}             # (host, port) -> (when, expiry as unix time)


def check_type(node):
    check = node.get("check")
    return check.get("type") if isinstance(check, dict) else None


def clean_node(node, others=()):
    """Complete a server that comes from the form. Returns what is wrong with it, or None."""
    kind = check_type(node)
    if kind not in ("url", "checkin"):
        node.pop("check", None)
        return None
    check, taken = node["check"], {n.get("ip") for n in others}
    if kind == "url":
        url = str(check.get("url") or "").strip()
        try:
            parts = urlsplit(url)
            parts.port                                  # raises ValueError when it is not a number
        except ValueError:
            return "The web page address is not valid"
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return "The web page address must start with http:// or https://"
        try:
            status = int(check.get("status") or 0)
        except (TypeError, ValueError):
            return "The expected answer must be a number, like 200"
        node["check"] = {"type": "url", "url": url, "text": str(check.get("text") or "").strip(), "status": status}
        key = parts.hostname
        if key in taken:
            key = re.sub(r"^https?://", "", url).split("?")[0].rstrip("/")
    else:
        try:
            minutes = int(check.get("minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        if minutes < 1:
            return "Fill in after how many minutes without a check-in it counts as down"
        node["check"] = {"type": "checkin", "minutes": minutes,
                         "token": check.get("token") or secrets.token_urlsafe(16)}
        key = "job-" + (re.sub(r"[^a-z0-9]+", "-", str(node.get("name") or "").lower()).strip("-") or "check-in")
    if not str(node.get("ip") or "").strip():           # every part of the NOC finds a server by its address
        base, n = key, 2
        while key in taken:
            key, n = f"{base}-{n}", n + 1
        node["ip"] = key
    return None


def check_url(url, text="", status=0, timeout=5):
    """Open a page. Returns (online, ms, what is wrong)."""
    start = time.perf_counter()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "REGTeches-NOC"})
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_no_verify))
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            resp = e                                    # 4xx and 5xx are answers too
        with resp:
            code = resp.status
            page = resp.read(MAX_PAGE) if text else b""
            charset = resp.headers.get_content_charset() or "utf-8"
    except Exception as e:
        reason = getattr(e, "reason", e)
        return False, 0, "no answer in time" if isinstance(reason, TimeoutError) else f"no answer ({reason})"
    ms = max(round((time.perf_counter() - start) * 1000, 1), 0.1)
    good = code == status if status else 200 <= code < 400
    if not good:
        return False, ms, f"the page answered {code}" + (f" instead of {status}" if status else "")
    if text:
        try:
            page = page.decode(charset, "replace")
        except LookupError:
            page = page.decode("utf-8", "replace")
        if text.lower() not in page.lower():
            return False, ms, f'"{text}" is not on the page'
    return True, ms, ""


def _der(data, pos):
    """One DER element: (tag, start of its content, end)."""
    tag, size, pos = data[pos], data[pos + 1], pos + 2
    if size & 0x80:
        n = size & 0x7F
        size, pos = int.from_bytes(data[pos:pos + n], "big"), pos + n
    return tag, pos, pos + size


def cert_expiry(der):
    """The end date inside a certificate, as unix time.

    Python only decodes a certificate it trusts, and self-signed ones expire too, so it is read here."""
    _, pos, _ = _der(der, 0)                            # Certificate
    _, pos, _ = _der(der, pos)                          # TBSCertificate
    tag, _, end = _der(der, pos)
    if tag == 0xA0:                                     # version (optional)
        pos = end
    for _ in range(3):                                  # serial number, signature algorithm, issuer
        pos = _der(der, pos)[2]
    _, pos, _ = _der(der, pos)                          # Validity
    pos = _der(der, pos)[2]                             # skip "not before"
    tag, start, end = _der(der, pos)
    value = der[start:end].decode("ascii")
    if tag == 0x17:                                     # UTCTime has a two-digit year
        value = ("19" if int(value[:2]) >= 50 else "20") + value
    return datetime.strptime(value, "%Y%m%d%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()


def cert_days(url, timeout=5):
    """Whole days until the certificate of an https page ends (negative = over), or None."""
    parts = urlsplit(url)
    if parts.scheme != "https":
        return None
    key = (parts.hostname, parts.port or 443)
    seen = _cert_seen.get(key)
    if not seen or time.time() - seen[0] >= CERT_EVERY:
        try:
            with socket.create_connection(key, timeout=timeout) as raw, \
                    _no_verify.wrap_socket(raw, server_hostname=key[0]) as tls:
                seen = _cert_seen[key] = (time.time(), cert_expiry(tls.getpeercert(binary_form=True)))
        except (OSError, ValueError, IndexError):
            if not seen:
                return None
    return int((seen[1] - time.time()) // 86400)
