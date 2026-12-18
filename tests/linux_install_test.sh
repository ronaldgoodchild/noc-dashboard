#!/usr/bin/env bash
# End-to-end test of linux/install.sh on a clean Linux box with systemd (run as root).
# Used by CI on an Ubuntu VM and in Debian / Rocky containers; safe to run on a throwaway VM.
#
#   sudo bash tests/linux_install_test.sh REPO_PATH BRANCH [nginx|apache]
#
# It installs from REPO_PATH (a git checkout) on BRANCH, then checks: first login, the service,
# the web server site, a second run, a port change, --update, --uninstall (keeps data),
# reinstall (reuses data) and --uninstall --purge.

set -euo pipefail
REPO="${1:?repo path}"
BRANCH="${2:?branch}"
PROXY="${3:-nginx}"
DOMAIN="noc.example.test"
INSTALLER="$REPO/linux/install.sh"
DATA=/var/lib/noc-dashboard
LOG="$(mktemp)"

pass() { printf '\e[1;32mPASS\e[0m %s\n' "$*"; }
fail() { printf '\e[1;31mFAIL\e[0m %s\n' "$*"; journalctl -u noc-dashboard --no-pager -n 40 || true; exit 1; }
run()  { echo "+ install.sh $*"; bash "$INSTALLER" --repo "$REPO" --branch "$BRANCH" "$@" 2>&1 | tee "$LOG"; }
is_noc() { grep -q "NOC Login" <<<"$(curl -s --max-time 5 "$@" 2>/dev/null || true)"; }   # the NOC login page, not a default site
wait_code() {  # [curl args...] url: wait until the NOC login page answers
    local _
    for _ in $(seq 1 20); do is_noc "$@" && return 0; sleep 1; done
    return 1
}
listens_on() { grep -qx "$1" <<<"$(ss -ltnH | awk '{print $4}')"; }

# the checkout belongs to another user in CI (git itself is installed by the installer)
# (older git only reads safe.directory from the global/system file, not from the environment)
printf '[safe]\n\tdirectory = *\n' >> "${HOME:-/root}/.gitconfig"

# 1. fresh install behind the web server
run "--$PROXY" "$DOMAIN" --no-certbot
grep -q "Username: admin" "$LOG" || fail "first login (username) not printed"
grep -q "Password: " "$LOG"      || fail "first login (password) not printed"
pass "first login printed"
systemctl is-active --quiet noc-dashboard || fail "service not active"
systemctl is-enabled --quiet noc-dashboard || fail "service not enabled"
pass "service active and enabled"
listens_on "127.0.0.1:8082" || fail "not listening on 127.0.0.1:8082"
pass "listens on 127.0.0.1:8082 only"
wait_code -H "Host: $DOMAIN" http://127.0.0.1/login || fail "$PROXY does not forward $DOMAIN to the NOC"
pass "$PROXY forwards $DOMAIN to the NOC"
[ "$(stat -c %U "$DATA")" = noc ] || fail "$DATA not owned by noc"
[ -f "$DATA/noc_settings.json" ] || fail "no settings in $DATA"
[ "$(stat -c %U /opt/noc-dashboard/web/noc_web.py)" = root ] || fail "code not owned by root"
runuser -u noc -- test -w /opt/noc-dashboard/web/noc_web.py && fail "the noc user can change the code"
pass "data owned by noc, code read-only for it"
runuser -u noc -- ping -c 1 -W 2 127.0.0.1 >/dev/null || fail "ping does not work for the noc user"
pass "ping works"
SUM="$(sha256sum "$DATA/noc_settings.json" | cut -d' ' -f1)"

# 2. second run with no options: keeps login, port and the site
run --no-certbot
grep -q "Login:  unchanged" "$LOG" || fail "second run did not report the kept login"
[ "$(sha256sum "$DATA/noc_settings.json" | cut -d' ' -f1)" = "$SUM" ] || fail "settings changed on second run"
listens_on "127.0.0.1:8082" || fail "second run changed the address"
wait_code -H "Host: $DOMAIN" http://127.0.0.1/login || fail "site lost on second run"
pass "second run is safe (login, address and site kept)"

# 3. new port and LAN access; the site follows the port
run --lan --port 9000 --no-certbot
listens_on "0.0.0.0:9000" || fail "not listening on 0.0.0.0:9000"
wait_code -H "Host: $DOMAIN" http://127.0.0.1/login || fail "site did not follow the new port"
pass "--lan --port 9000 works and the site follows"

# 4. update keeps everything
run --update
grep -q "NOC Dashboard updated" "$LOG" || fail "--update did not finish"
listens_on "0.0.0.0:9000" || fail "--update changed the address"
[ "$(sha256sum "$DATA/noc_settings.json" | cut -d' ' -f1)" = "$SUM" ] || fail "--update changed the settings"
pass "--update keeps address and settings"

# 5. uninstall keeps the data
run --uninstall
[ ! -e /etc/systemd/system/noc-dashboard.service ] || fail "unit file left behind"
[ ! -e /opt/noc-dashboard ] || fail "code left behind"
systemctl is-active --quiet noc-dashboard && fail "service still running"
is_noc -H "Host: $DOMAIN" http://127.0.0.1/login && fail "web server site still forwards to the NOC"
[ -f "$DATA/noc_settings.json" ] || fail "--uninstall deleted the data"
id noc >/dev/null || fail "--uninstall removed the user"
pass "--uninstall removes service, code and site; keeps data"

# 6. reinstall picks the data up again
run --no-certbot
grep -q "Login:  unchanged" "$LOG" || fail "reinstall did not reuse the data"
[ "$(sha256sum "$DATA/noc_settings.json" | cut -d' ' -f1)" = "$SUM" ] || fail "reinstall changed the settings"
listens_on "127.0.0.1:8082" || fail "reinstall did not go back to the defaults"
pass "reinstall reuses the kept data"

# 7. purge removes everything
run --uninstall --purge
[ ! -e "$DATA" ] || fail "--purge left the data"
id noc >/dev/null 2>&1 && fail "--purge left the user"
pass "--uninstall --purge removes everything"

# 8. bad input is refused
bash "$INSTALLER" --port 70000 >/dev/null 2>&1 && fail "--port 70000 accepted"
bash "$INSTALLER" --nginx 'bad name;' >/dev/null 2>&1 && fail "bad domain accepted"
bash "$INSTALLER" --purge >/dev/null 2>&1 && fail "--purge without --uninstall accepted"
pass "bad options refused"

echo "All Linux installer checks passed."
