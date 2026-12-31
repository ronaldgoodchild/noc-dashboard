"""Saved history for the web NOC: outages, uptime and average load, kept in one SQLite file.

Written once per scan and kept for 31 days, so graphs and uptime survive a restart.
A problem with the file never stops the monitoring: it is reported once and skipped.
"""
import os
import sqlite3
import threading
import time
from contextlib import closing

KEEP_DAYS = 31
BUCKET = 300                # averages are stored per 5 minutes
MAX_GAP = 600               # a longer silence means the NOC itself was not running
RANGES = {                  # name -> (seconds shown, number of blocks)
    "5h": (5 * 3600, 60),
    "24h": (24 * 3600, 48),
    "7d": (7 * 86400, 56),
    "30d": (30 * 86400, 60),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS load (ts INTEGER PRIMARY KEY, cpu REAL, cpu_n INTEGER, ram REAL, ram_n INTEGER);
CREATE TABLE IF NOT EXISTS checks (day INTEGER, ip TEXT, up INTEGER, total INTEGER, PRIMARY KEY (day, ip));
CREATE TABLE IF NOT EXISTS outages (id INTEGER PRIMARY KEY, ip TEXT, name TEXT, start REAL, last REAL, open INTEGER);
CREATE TABLE IF NOT EXISTS alerted (id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS checkins (token TEXT PRIMARY KEY, last REAL, seen INTEGER);
CREATE TABLE IF NOT EXISTS net (ts INTEGER, key TEXT, total REAL, n INTEGER, PRIMARY KEY (ts, key));
CREATE INDEX IF NOT EXISTS outages_last ON outages (last);
"""


class History:
    def __init__(self, path, log=lambda msg, level: None):
        self.path, self.log = path, log
        self._lock = threading.Lock()
        self._ready = self._warned = False
        self._pruned = 0

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            if not self._ready:
                db.executescript(_SCHEMA)
                self._ready = True
        except sqlite3.Error:
            db.close()
            raise
        return db

    def _run(self, work, default):
        with self._lock:
            for attempt in (1, 2):
                try:
                    with closing(self._connect()) as db, db:
                        return work(db)
                except (sqlite3.Error, OSError) as e:
                    self._ready = False
                    damaged = isinstance(e, sqlite3.DatabaseError) and not isinstance(e, sqlite3.OperationalError)
                    if attempt == 1 and damaged and self._set_aside():
                        continue
                    if not self._warned:
                        self._warned = True
                        self.log(f"History file problem: {e}", "ERROR")
                    return default

    def _set_aside(self):
        """Keep a damaged file for inspection and start a new one."""
        try:
            os.replace(self.path, self.path + ".damaged")
            self.log("The history file was damaged; a new one was started", "WARN")
            return True
        except OSError:
            return False

    def copy_to(self, path):
        """Write a complete copy to a new file, safe while the NOC is running. Raises when it fails."""
        with self._lock, closing(self._connect()) as db, closing(sqlite3.connect(path)) as copy:
            db.backup(copy)

    def restore_from(self, path):
        """Replace the saved history with a copy. A damaged copy is refused (False) and changes nothing."""
        with closing(sqlite3.connect(path)) as copy:
            try:
                with copy:
                    copy.executescript(_SCHEMA)         # a copy of an older version can miss a table
                    if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        return False
            except sqlite3.DatabaseError:
                return False
            return self._run(lambda db: copy.backup(db) or True, False)

    def record(self, results, down, cpu=None, ram=None, now=None):
        """Save one scan. results: {ip: online}; down: {ip: name} of servers that are down now."""
        now = time.time() if now is None else now

        def work(db):
            db.execute(
                "INSERT INTO load VALUES (?,?,?,?,?) ON CONFLICT (ts) DO UPDATE SET cpu=cpu+excluded.cpu,"
                " cpu_n=cpu_n+excluded.cpu_n, ram=ram+excluded.ram, ram_n=ram_n+excluded.ram_n",
                (int(now // BUCKET * BUCKET), cpu or 0, int(cpu is not None), ram or 0, int(ram is not None)))
            db.executemany(
                "INSERT INTO checks VALUES (?,?,?,1) ON CONFLICT (day, ip) DO UPDATE SET"
                " up=up+excluded.up, total=total+1",
                [(int(now // 86400), ip, int(bool(ok))) for ip, ok in results.items()])
            still_open = {ip: (i, last) for i, ip, last in
                          db.execute("SELECT id, ip, last FROM outages WHERE open=1")}
            for ip, name in down.items():
                if ip in still_open:
                    db.execute("UPDATE outages SET last=?, name=? WHERE id=?", (now, name, still_open[ip][0]))
                else:
                    db.execute("INSERT INTO outages (ip, name, start, last, open) VALUES (?,?,?,?,1)",
                               (ip, name, now, now))
            for ip, (i, last) in still_open.items():
                if ip not in down:
                    # After a long silence nobody knows when it came back: keep the last time it was seen down
                    db.execute("UPDATE outages SET open=0, last=? WHERE id=?",
                               (now if now - last <= MAX_GAP else last, i))
            if now - self._pruned > 86400:
                old = now - KEEP_DAYS * 86400
                db.execute("DELETE FROM load WHERE ts<?", (old,))
                db.execute("DELETE FROM net WHERE ts<?", (old,))
                db.execute("DELETE FROM checks WHERE day<?", (int(old // 86400),))
                db.execute("DELETE FROM outages WHERE open=0 AND last<?", (old,))
                self._pruned = now
            return True

        return self._run(work, False)

    def uptime(self, now=None):
        """{ip: {"up": n, "total": n}} over the last 30 days."""
        since = int((time.time() if now is None else now) // 86400) - 30
        return self._run(lambda db: {ip: {"up": up, "total": total} for ip, up, total in db.execute(
            "SELECT ip, SUM(up), SUM(total) FROM checks WHERE day>? GROUP BY ip", (since,))}, {})

    def open_outages(self):
        """{ip: start time} of servers that were down at the last scan."""
        return self._run(lambda db: dict(db.execute("SELECT ip, start FROM outages WHERE open=1")), {})

    def alerted(self):
        """{problem id: name} of low-disk and high-load alerts that were sent and are not over yet."""
        return self._run(lambda db: dict(db.execute("SELECT id, name FROM alerted")), {})

    def save_alerted(self, alerted):
        def work(db):
            db.execute("DELETE FROM alerted")
            db.executemany("INSERT INTO alerted VALUES (?,?)", list(alerted.items()))
        self._run(work, None)

    def checkins(self):
        """{token: [last time, has it ever checked in]} of the jobs that check in."""
        return self._run(lambda db: {t: [last, bool(seen)] for t, last, seen in
                                     db.execute("SELECT token, last, seen FROM checkins")}, {})

    def save_checkin(self, token, last, seen):
        self._run(lambda db: db.execute("INSERT OR REPLACE INTO checkins VALUES (?,?,?)",
                                        (token, last, int(seen))), None)

    def daily(self, ips, now=None):
        """{ip: [% of checks that were good, oldest day first]} for 30 days; None on a day without checks."""
        today = int((time.time() if now is None else now) // 86400)
        rows = self._run(lambda db: db.execute(
            "SELECT day, ip, up, total FROM checks WHERE day>?", (today - 30,)).fetchall(), [])
        pct = {(day, ip): int(up / total * 1000) / 10 for day, ip, up, total in rows if total}
        return {ip: [pct.get((day, ip)) for day in range(today - 29, today + 1)] for ip in ips}

    def all_outages(self):
        """Every saved outage, newest first."""
        return self._run(lambda db: [
            {"ip": ip, "name": name, "start": start, "end": end, "open": bool(still)} for ip, name, start, end, still in
            db.execute("SELECT ip, name, start, last, open FROM outages ORDER BY start DESC")], [])

    def outages(self, ip, limit=20):
        """The newest outages of one server."""
        return self._run(lambda db: [{"start": s, "end": e, "open": bool(o)} for s, e, o in db.execute(
            "SELECT start, last, open FROM outages WHERE ip=? ORDER BY start DESC LIMIT ?", (ip, limit))], [])

    def record_net(self, values, now=None):
        """Save numbers of the Network page: {name: value}, averaged per 5 minutes."""
        ts = int((time.time() if now is None else now) // BUCKET * BUCKET)
        return self._run(lambda db: db.executemany(
            "INSERT INTO net VALUES (?,?,?,1) ON CONFLICT (ts, key) DO UPDATE SET total=total+excluded.total, n=n+1",
            [(ts, key, float(value)) for key, value in values.items()]) and True, False)

    def net_view(self, range_name, now=None):
        """{name: [average per block]} for the graphs of the Network page; None where nothing was recorded."""
        now = time.time() if now is None else now
        span, count = RANGES[range_name]
        size = span // count
        start = (int(now) // size + 1) * size - span
        rows = self._run(lambda db: db.execute(
            "SELECT (ts-?)/?, key, SUM(total)/SUM(n) FROM net WHERE ts>=? GROUP BY 1, 2", (start, size, start)).fetchall(), [])
        series = {}
        for block, key, value in rows:
            if 0 <= block < count:
                series.setdefault(key, [None] * count)[block] = round(value, 2)
        return {"range": range_name, "start": start, "block_seconds": size, "series": series}

    def net_day(self, now=None):
        """{name: [average of the last 24 hours, average of the hour one day ago]}; None when not recorded."""
        now = time.time() if now is None else now
        rows = self._run(lambda db: db.execute(
            "SELECT key, SUM(CASE WHEN ts>=? THEN total END)/SUM(CASE WHEN ts>=? THEN n END),"
            " SUM(CASE WHEN ts<? THEN total END)/SUM(CASE WHEN ts<? THEN n END)"
            " FROM net WHERE ts>=? GROUP BY key",
            (now - 86400, now - 86400, now - 84600, now - 84600, now - 88200)).fetchall(), [])
        return {key: [None if v is None else round(v, 2) for v in (day, before)] for key, day, before in rows}

    def view(self, range_name, groups, now=None):
        """Blocks for the Overview. groups: {group: [ip, ...]} as configured now."""
        now = time.time() if now is None else now
        span, count = RANGES[range_name]
        size = span // count
        end = (int(now) // size + 1) * size
        start = end - span
        load, outages = self._run(lambda db: (
            db.execute("SELECT ts, cpu, cpu_n, ram, ram_n FROM load WHERE ts>=?", (start,)).fetchall(),
            db.execute("SELECT ip, name, start, last FROM outages WHERE last>=? ORDER BY start", (start,)).fetchall(),
        ), ([], []))

        sums = [[0, 0, 0, 0, 0] for _ in range(count)]      # buckets seen, cpu, cpu_n, ram, ram_n
        for ts, *values in load:
            block = sums[min(count - 1, (ts - start) // size)]
            for i, v in enumerate([1] + values):
                block[i] += v
        watched = len(load) * BUCKET
        average = lambda total, n: round(total / n, 1) if n else None       # noqa: E731

        result = []
        for name, ips in groups.items():
            down, lost = [[] for _ in range(count)], 0
            for ip, label, first, last in outages:
                if ip not in ips:
                    continue
                first = max(first, start)
                lost += last - first
                for i in range(int((first - start) // size), min(count - 1, int((last - start) // size)) + 1):
                    if label not in down[i]:
                        down[i].append(label)
            pct = None
            if watched and ips:
                pct = int(max(0.0, 1 - lost / (watched * len(ips))) * 1000) / 10      # rounded down: 99.99 is not 100
            result.append({"name": name, "down": down, "uptime_pct": pct})
        return {
            "range": range_name, "start": start, "block_seconds": size,
            "seen": [s[0] > 0 for s in sums],
            "cpu": [average(s[1], s[2]) for s in sums],
            "ram": [average(s[3], s[4]) for s in sums],
            "groups": result,
        }
