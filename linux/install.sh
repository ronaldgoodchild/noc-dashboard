#!/usr/bin/env bash
# NOC Dashboard - one-command install for Linux servers (web edition)
#
#   curl -fsSL https://raw.githubusercontent.com/ronaldgoodchild/noc-dashboard/main/linux/install.sh | sudo bash
#   curl -fsSL .../linux/install.sh | sudo bash -s -- --nginx noc.example.com
#
# What it does (safe to run again; a second run updates and keeps your data):
#   - installs git, Python 3.10+, ping and traceroute (apt or dnf)
#   - creates the system user "noc"
#   - clones or updates the code in /opt/noc-dashboard (owned by root, read-only for the app)
#   - makes a Python venv and installs web/requirements.txt
#   - keeps all data (settings, servers, logs, backups) in /var/lib/noc-dashboard
#   - writes and starts the systemd service "noc-dashboard"
#   - optional: an nginx or Apache site on its own (sub)domain, and HTTPS with certbot
#   - prints the first login
#
# Run with --help for all options. Debian/Ubuntu and RHEL-family (Rocky, Alma, Fedora) are supported.

set -euo pipefail

# ----------------------------------------------------------------------------- defaults
REPO_URL="${NOC_REPO:-https://github.com/ronaldgoodchild/noc-dashboard.git}"
BRANCH="${NOC_BRANCH:-main}"
APP_DIR="/opt/noc-dashboard"
DATA_DIR="/var/lib/noc-dashboard"
SERVICE="noc-dashboard"
SVC_USER="noc"
UNIT_FILE="/etc/systemd/system/${SERVICE}.service"
ENV_FILE="/etc/default/${SERVICE}"
MARKER="# Managed by noc-dashboard linux/install.sh"

PORT=""            # empty = keep the saved one (or 8082 on a new install)
HOST=""            # empty = keep the saved one (or 127.0.0.1 on a new install)
PROXY=""           # nginx | apache
DOMAIN=""
CERTBOT="ask"      # ask | yes | no
EMAIL=""
ACTION="install"   # install | update | uninstall
PURGE=0
ASSUME_YES=0

# ----------------------------------------------------------------------------- output
if [ -t 1 ]; then
    C_B=$'\e[1;34m'; C_G=$'\e[1;32m'; C_Y=$'\e[1;33m'; C_R=$'\e[1;31m'; C_0=$'\e[0m'
else
    C_B=""; C_G=""; C_Y=""; C_R=""; C_0=""
fi
step() { printf '%s==>%s %s\n' "$C_B" "$C_0" "$*"; }
ok()   { printf '%s  ok%s %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%swarn%s %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%serror%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
NOC Dashboard installer for Linux (systemd)

Usage: sudo bash install.sh [options]

Install / reconfigure (default action; safe to run again):
  --port N            port the NOC listens on (default 8082, or the saved one)
  --lan               listen on all addresses (0.0.0.0) so the LAN can open it directly
  --local             listen on 127.0.0.1 only (default; use with a web server in front)
  --nginx DOMAIN      write an nginx site for DOMAIN that forwards to the NOC
  --apache DOMAIN     write an Apache site for DOMAIN that forwards to the NOC
  --certbot           get an HTTPS certificate with certbot for DOMAIN without asking
  --no-certbot        do not offer certbot
  --email ADDR        email for certbot (agrees to the Let's Encrypt terms; no questions)
  --branch NAME       git branch to install (default main)
  --repo URL          git repository to install from
  -y, --yes           answer yes to questions (certbot is still only run with --certbot)

Other actions:
  --update            pull the latest code, update packages, restart (keeps all settings)
  --uninstall         remove the service, code and web server site; KEEPS the data
  --purge             with --uninstall: also delete the data and the "noc" user

  -h, --help          show this help

Examples:
  curl -fsSL https://raw.githubusercontent.com/ronaldgoodchild/noc-dashboard/main/linux/install.sh | sudo bash
  sudo bash install.sh --nginx noc.example.com
  sudo bash install.sh --lan --port 9000
  sudo bash install.sh --update
  sudo bash install.sh --uninstall
EOF
}

# ----------------------------------------------------------------------------- arguments
need_arg() { [ $# -ge 2 ] && [ -n "$2" ] && [ "${2#-}" = "$2" ] || die "$1 needs a value (see --help)"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --port)       need_arg "$@"; PORT="$2"; shift ;;
        --port=*)     PORT="${1#*=}" ;;
        --lan)        HOST="0.0.0.0" ;;
        --local)      HOST="127.0.0.1" ;;
        --nginx)      need_arg "$@"; PROXY="nginx";  DOMAIN="$2"; shift ;;
        --apache)     need_arg "$@"; PROXY="apache"; DOMAIN="$2"; shift ;;
        --certbot)    CERTBOT="yes" ;;
        --no-certbot) CERTBOT="no" ;;
        --email)      need_arg "$@"; EMAIL="$2"; shift ;;
        --branch)     need_arg "$@"; BRANCH="$2"; shift ;;
        --repo)       need_arg "$@"; REPO_URL="$2"; shift ;;
        --update)     ACTION="update" ;;
        --uninstall)  ACTION="uninstall" ;;
        --purge)      PURGE=1 ;;
        -y|--yes)     ASSUME_YES=1 ;;
        -h|--help)    usage; exit 0 ;;
        *)            die "unknown option: $1 (see --help)" ;;
    esac
    shift
done

if [ -n "$PORT" ]; then
    case "$PORT" in ''|*[!0-9]*) die "--port must be a number from 1 to 65535" ;; esac
    [ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "--port must be a number from 1 to 65535"
fi
if [ -n "$DOMAIN" ]; then
    grep -Eq '^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$' <<<"$DOMAIN" \
        || die "'$DOMAIN' is not a valid domain name"
fi
[ "$PURGE" = 1 ] && [ "$ACTION" != "uninstall" ] && die "--purge only goes with --uninstall"

[ "$(id -u)" -eq 0 ] || die "run as root, e.g.: sudo bash install.sh"
command -v systemctl >/dev/null 2>&1 || die "systemd is required (systemctl not found)"

# Questions read from the terminal, so they also work with "curl ... | sudo bash".
ask_yes_no() {  # $1 = question; default no
    local reply=""
    [ "$ASSUME_YES" = 1 ] && return 0
    if [ -r /dev/tty ] && { : </dev/tty; } 2>/dev/null; then
        printf '%s [y/N] ' "$1" >/dev/tty
        read -r reply </dev/tty || reply=""
    fi
    case "$reply" in [Yy]|[Yy][Ee][Ss]) return 0 ;; *) return 1 ;; esac
}

# ----------------------------------------------------------------------------- distro
PKG=""
if command -v apt-get >/dev/null 2>&1; then
    PKG="apt"
elif command -v dnf >/dev/null 2>&1; then
    PKG="dnf"
fi

pkg_install() {
    [ $# -gt 0 ] || return 0
    case "$PKG" in
        apt) DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$@" >/dev/null ;;
        dnf) dnf install -y -q "$@" >/dev/null ;;
        *)   die "no apt-get or dnf found; install these yourself and run again: $*" ;;
    esac
}

APT_UPDATED=0
apt_update_once() {
    if [ "$PKG" = apt ] && [ "$APT_UPDATED" = 0 ]; then
        DEBIAN_FRONTEND=noninteractive apt-get update -q >/dev/null
        APT_UPDATED=1
    fi
}

# Python 3.10 or newer, as an absolute path in $PYTHON
find_python() {
    local p
    for p in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
        if command -v "$p" >/dev/null 2>&1 \
           && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
            PYTHON="$(command -v "$p")"
            return 0
        fi
    done
    return 1
}

install_prereqs() {
    step "Installing what the NOC needs (git, Python, ping, traceroute)"
    case "$PKG" in
        apt)
            apt_update_once
            pkg_install ca-certificates git python3 python3-venv iputils-ping traceroute
            ;;
        dnf)
            pkg_install ca-certificates git python3 iputils traceroute
            ;;
        *)
            warn "unknown package manager: make sure git, python3 (3.10+) with venv, ping and traceroute are installed"
            ;;
    esac
    if ! find_python; then
        # RHEL/Rocky/Alma 9 ship Python 3.9; newer ones are separate packages
        [ "$PKG" = dnf ] && { pkg_install python3.12 python3.12-pip 2>/dev/null || pkg_install python3.11 python3.11-pip 2>/dev/null || true; }
        find_python || die "Python 3.10 or newer is needed (found: $(python3 --version 2>&1 || echo none))"
    fi
    # Debian/Ubuntu split venv into python3.X-venv; make sure "venv" really works
    if ! "$PYTHON" -c 'import ensurepip, venv' 2>/dev/null; then
        if [ "$PKG" = apt ]; then
            pkg_install "$(basename "$PYTHON")-venv" || pkg_install python3-venv
        fi
        "$PYTHON" -c 'import ensurepip, venv' 2>/dev/null || die "$PYTHON has no working venv module"
    fi
    ok "$("$PYTHON" --version) at $PYTHON"
}

# ----------------------------------------------------------------------------- pieces
create_user() {
    if id "$SVC_USER" >/dev/null 2>&1; then
        ok "user '$SVC_USER' exists"
    else
        step "Creating system user '$SVC_USER'"
        local nologin
        nologin="$(command -v nologin || echo /usr/sbin/nologin)"
        useradd --system --home-dir "$DATA_DIR" --no-create-home --shell "$nologin" "$SVC_USER"
        ok "user '$SVC_USER' created"
    fi
    mkdir -p "$DATA_DIR"
    chown "$SVC_USER": "$DATA_DIR"
    chmod 750 "$DATA_DIR"
}

git_app() { git -c safe.directory="$APP_DIR" -C "$APP_DIR" "$@"; }

fetch_code() {
    if [ -d "$APP_DIR/.git" ]; then
        step "Updating the code in $APP_DIR ($BRANCH)"
        git_app remote set-url origin "$REPO_URL"
        git_app fetch --quiet --depth 1 origin "$BRANCH"
        git_app checkout --quiet -B "$BRANCH" FETCH_HEAD
        git_app reset --quiet --hard FETCH_HEAD
        git_app clean -qfdx -e .venv
    else
        if [ -e "$APP_DIR" ] && [ -n "$(ls -A "$APP_DIR" 2>/dev/null)" ]; then
            die "$APP_DIR exists and is not a git checkout; move it away and run again"
        fi
        step "Downloading the code to $APP_DIR ($BRANCH)"
        git clone --quiet --depth 1 --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
    fi
    [ -f "$APP_DIR/web/noc_web.py" ] || die "$APP_DIR/web/noc_web.py not found after download"
    # The app only reads its code; it writes to $DATA_DIR
    chown -R root:root "$APP_DIR"
    chmod -R u+rwX,go+rX,go-w "$APP_DIR"
    ok "code at $(git_app rev-parse --short HEAD)"
}

setup_venv() {
    step "Installing Python packages"
    # Rebuild the venv if it points at a Python that no longer exists (OS upgrade)
    if [ -d "$APP_DIR/.venv" ] && ! "$APP_DIR/.venv/bin/python" -c 'import sys' 2>/dev/null; then
        rm -rf "$APP_DIR/.venv"
    fi
    [ -x "$APP_DIR/.venv/bin/python" ] || "$PYTHON" -m venv "$APP_DIR/.venv"
    "$APP_DIR/.venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
    "$APP_DIR/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$APP_DIR/web/requirements.txt"
    chown -R root:root "$APP_DIR/.venv"
    ok "packages installed"
}

# Saved choices live in /etc/default/noc-dashboard, so a later run keeps them
load_saved() {
    SAVED_HOST=""; SAVED_PORT=""
    if [ -f "$ENV_FILE" ]; then
        SAVED_HOST="$(sed -n 's/^NOC_HOST=//p' "$ENV_FILE" | tail -n 1)"
        SAVED_PORT="$(sed -n 's/^NOC_PORT=//p' "$ENV_FILE" | tail -n 1)"
    fi
}

write_config() {
    load_saved
    [ -n "$HOST" ] || HOST="${SAVED_HOST:-127.0.0.1}"
    [ -n "$PORT" ] || PORT="${SAVED_PORT:-8082}"
    step "Writing $ENV_FILE and $UNIT_FILE"
    cat >"$ENV_FILE" <<EOF
$MARKER
# Change these and run: sudo systemctl restart $SERVICE
# NOC_HOST: 127.0.0.1 = only this machine / the web server in front; 0.0.0.0 = the whole network
NOC_HOST=$HOST
NOC_PORT=$PORT
NOC_DATA_DIR=$DATA_DIR
PYTHONUNBUFFERED=1
PYTHONDONTWRITEBYTECODE=1
EOF
    chmod 644 "$ENV_FILE"

    cat >"$UNIT_FILE" <<EOF
$MARKER
[Unit]
Description=NOC Dashboard (web edition)
Documentation=https://github.com/ronaldgoodchild/noc-dashboard
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/.venv/bin/python web/noc_web.py --host \${NOC_HOST} --port \${NOC_PORT}
Restart=on-failure
RestartSec=5

# ping needs raw sockets; a port below 1024 needs NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_RAW CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_RAW CAP_NET_BIND_SERVICE
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$DATA_DIR
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true
UMask=0027

[Install]
WantedBy=multi-user.target
EOF
    chmod 644 "$UNIT_FILE"
    systemctl daemon-reload
    ok "listening address will be $HOST:$PORT"
}

wait_for_port() {  # $1 = seconds
    local _ url="http://127.0.0.1:$PORT/login"
    for _ in $(seq 1 "$1"); do
        if "$APP_DIR/.venv/bin/python" - "$url" <<'PY' 2>/dev/null
import sys, urllib.request
urllib.request.urlopen(sys.argv[1], timeout=2)
PY
        then return 0; fi
        sleep 1
    done
    return 1
}

start_service() {
    local since
    since="$(date '+%Y-%m-%d %H:%M:%S')"
    step "Starting the $SERVICE service"
    systemctl enable --quiet "$SERVICE"
    systemctl restart "$SERVICE"
    if wait_for_port 45; then
        ok "the NOC answers on port $PORT"
    else
        journalctl -u "$SERVICE" --no-pager -n 30 >&2 || true
        die "the service did not start; see the log above (journalctl -u $SERVICE)"
    fi
    FIRST_LOGIN="$(journalctl -u "$SERVICE" --no-pager -o cat --since "$since" 2>/dev/null \
        | grep -A2 'First run - generated login credentials' | grep -E 'Username:|Password:' || true)"
}

# ----------------------------------------------------------------------------- reverse proxy
proxy_site_path() {
    case "$PROXY:$PKG" in
        nginx:dnf)  echo "/etc/nginx/conf.d/${SERVICE}.conf" ;;
        nginx:*)    echo "/etc/nginx/sites-available/${SERVICE}" ;;
        apache:dnf) echo "/etc/httpd/conf.d/${SERVICE}.conf" ;;
        apache:*)   echo "/etc/apache2/sites-available/${SERVICE}.conf" ;;
    esac
}

write_nginx() {
    local site
    site="$(proxy_site_path)"
    if ! command -v nginx >/dev/null 2>&1; then
        step "Installing nginx"
        apt_update_once; pkg_install nginx
    fi
    if [ -f "$site" ] && ! grep -qF "$MARKER" "$site"; then
        die "$site exists and was not written by this installer; remove it or pick another option"
    fi
    if [ -f "$site" ] && grep -qE "server_name[[:space:]]+${DOMAIN//./\\.};" "$site"; then
        # same site again: only follow the port, so HTTPS added by certbot stays
        step "Updating the nginx site $site for $DOMAIN"
        sed -i -E "s#proxy_pass http://127\.0\.0\.1:[0-9]+;#proxy_pass http://127.0.0.1:$PORT;#" "$site"
    else
    step "Writing the nginx site $site for $DOMAIN"
    cat >"$site" <<EOF
$MARKER
# NOC Dashboard on its own (sub)domain. It cannot live in a sub-folder (/noc) of another site.
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;    # traceroute and port scans take a while
        client_max_body_size 50m;   # backup restore uploads
    }
}
EOF
    fi
    if [ -d /etc/nginx/sites-enabled ] && [ "$PKG" != dnf ]; then
        ln -sf "$site" "/etc/nginx/sites-enabled/${SERVICE}"
    fi
    nginx -t >/dev/null 2>&1 || { nginx -t || true; die "nginx rejected the configuration (see above)"; }
    systemctl enable --quiet nginx 2>/dev/null || true
    systemctl reload nginx 2>/dev/null || systemctl restart nginx
    ok "nginx forwards http://$DOMAIN to 127.0.0.1:$PORT"
}

write_apache() {
    local site svc=apache2
    site="$(proxy_site_path)"
    [ "$PKG" = dnf ] && svc=httpd
    if ! command -v apache2ctl >/dev/null 2>&1 && ! command -v httpd >/dev/null 2>&1; then
        step "Installing Apache"
        apt_update_once
        if [ "$PKG" = dnf ]; then pkg_install httpd; else pkg_install apache2; fi
    fi
    if [ -f "$site" ] && ! grep -qF "$MARKER" "$site"; then
        die "$site exists and was not written by this installer; remove it or pick another option"
    fi
    if command -v a2enmod >/dev/null 2>&1; then
        a2enmod -q proxy proxy_http >/dev/null
    fi
    if [ -f "$site" ] && grep -qE "ServerName[[:space:]]+${DOMAIN//./\\.}\$" "$site"; then
        # same site again: only follow the port (also in certbot's HTTPS copy)
        step "Updating the Apache site $site for $DOMAIN"
        local f
        for f in "$site" "${site%.conf}-le-ssl.conf"; do
            [ -f "$f" ] && sed -i -E "s#(ProxyPass(Reverse)?[[:space:]]+/[[:space:]]+http://127\.0\.0\.1:)[0-9]+/#\1$PORT/#" "$f"
        done
    else
    step "Writing the Apache site $site for $DOMAIN"
    cat >"$site" <<EOF
$MARKER
# NOC Dashboard on its own (sub)domain. It cannot live in a sub-folder (/noc) of another site.
<VirtualHost *:80>
    ServerName $DOMAIN
    ProxyPreserveHost On
    ProxyRequests Off
    ProxyPass        / http://127.0.0.1:$PORT/ timeout=120
    ProxyPassReverse / http://127.0.0.1:$PORT/
</VirtualHost>
EOF
    fi
    if command -v a2ensite >/dev/null 2>&1; then
        a2ensite -q "${SERVICE}" >/dev/null
    fi
    local ctl=apachectl
    command -v apache2ctl >/dev/null 2>&1 && ctl=apache2ctl
    "$ctl" configtest >/dev/null 2>&1 || { "$ctl" configtest || true; die "Apache rejected the configuration (see above)"; }
    systemctl enable --quiet "$svc" 2>/dev/null || true
    systemctl reload "$svc" 2>/dev/null || systemctl restart "$svc"
    ok "Apache forwards http://$DOMAIN to 127.0.0.1:$PORT"
}

selinux_proxy() {
    # RHEL-family: let the web server connect to the NOC port
    if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce 2>/dev/null)" = "Enforcing" ]; then
        if setsebool -P httpd_can_network_connect 1 2>/dev/null; then
            ok "SELinux: allowed the web server to connect to the NOC"
        else
            warn "SELinux: run 'setsebool -P httpd_can_network_connect 1' so the web server can reach the NOC"
        fi
    fi
}

run_certbot() {
    local site
    site="$(proxy_site_path)"
    if grep -qs "Certbot" "$site" || [ -f "${site%.conf}-le-ssl.conf" ]; then
        HTTPS=1
        ok "HTTPS was already set up by certbot"
        return 0
    fi
    case "$CERTBOT" in
        no) return 0 ;;
        ask) ask_yes_no "Get a free HTTPS certificate for $DOMAIN with certbot now? (DNS must already point here)" || {
                 echo "    Later: sudo certbot --$PROXY -d $DOMAIN"; return 0; } ;;
    esac
    if ! command -v certbot >/dev/null 2>&1; then
        step "Installing certbot"
        apt_update_once
        if [ "$PKG" = dnf ]; then
            pkg_install certbot "python3-certbot-$PROXY" || { warn "could not install certbot (on RHEL it needs EPEL)"; return 0; }
        else
            pkg_install certbot "python3-certbot-$PROXY" || { warn "could not install certbot"; return 0; }
        fi
    fi
    step "Getting a certificate for $DOMAIN"
    local args=("--$PROXY" -d "$DOMAIN" --redirect)
    if [ -n "$EMAIL" ]; then
        args+=(--non-interactive --agree-tos -m "$EMAIL")
    fi
    if certbot "${args[@]}"; then
        HTTPS=1
        ok "HTTPS is on: https://$DOMAIN"
    else
        warn "certbot failed (is DNS for $DOMAIN pointing at this server and port 80 open?). Try again later: sudo certbot --$PROXY -d $DOMAIN"
    fi
}

remove_proxy_sites() {
    local f removed=0
    for f in /etc/nginx/sites-available/${SERVICE} /etc/nginx/conf.d/${SERVICE}.conf \
             /etc/apache2/sites-available/${SERVICE}.conf /etc/httpd/conf.d/${SERVICE}.conf; do
        if [ -f "$f" ] && grep -qF "$MARKER" "$f"; then
            case "$f" in
                /etc/nginx/sites-available/*) rm -f "/etc/nginx/sites-enabled/${SERVICE}" ;;
                /etc/apache2/sites-available/*) command -v a2dissite >/dev/null 2>&1 && a2dissite -q "${SERVICE}" >/dev/null 2>&1 || true ;;
            esac
            rm -f "$f"
            ok "removed web server site $f"
            removed=1
        fi
    done
    # certbot writes its HTTPS copy as <site>-le-ssl.conf (Apache); remove ours if present
    for f in /etc/apache2/sites-available/${SERVICE}-le-ssl.conf /etc/httpd/conf.d/${SERVICE}-le-ssl.conf; do
        if [ -f "$f" ]; then
            command -v a2dissite >/dev/null 2>&1 && a2dissite -q "${SERVICE}-le-ssl" >/dev/null 2>&1 || true
            rm -f "$f"; ok "removed $f"; removed=1
        fi
    done
    if [ "$removed" = 1 ]; then
        if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then systemctl reload nginx 2>/dev/null || true; fi
        systemctl reload apache2 2>/dev/null || systemctl reload httpd 2>/dev/null || true
    fi
}

# A site written by an earlier run is kept (and follows a new port) on the next run
detect_proxy() {
    local f d
    for f in /etc/nginx/sites-available/${SERVICE} /etc/nginx/conf.d/${SERVICE}.conf; do
        if [ -f "$f" ] && grep -qF "$MARKER" "$f"; then
            d="$(sed -n -E 's/^[[:space:]]*server_name[[:space:]]+([^;[:space:]]+).*/\1/p' "$f" | head -n 1)"
            [ -n "$d" ] && { PROXY=nginx; DOMAIN="$d"; ok "keeping the nginx site for $DOMAIN"; return 0; }
        fi
    done
    for f in /etc/apache2/sites-available/${SERVICE}.conf /etc/httpd/conf.d/${SERVICE}.conf; do
        if [ -f "$f" ] && grep -qF "$MARKER" "$f"; then
            d="$(sed -n -E 's/^[[:space:]]*ServerName[[:space:]]+([^[:space:]]+).*/\1/p' "$f" | head -n 1)"
            [ -n "$d" ] && { PROXY=apache; DOMAIN="$d"; ok "keeping the Apache site for $DOMAIN"; return 0; }
        fi
    done
    return 0
}

# ----------------------------------------------------------------------------- actions
do_install() {
    local fresh=1
    [ -f "$DATA_DIR/noc_settings.json" ] && fresh=0
    install_prereqs
    create_user
    fetch_code
    setup_venv
    [ -n "$PROXY" ] || detect_proxy
    write_config
    start_service

    HTTPS=0
    if [ -n "$PROXY" ]; then
        selinux_proxy
        if [ "$PROXY" = nginx ]; then write_nginx; else write_apache; fi
        run_certbot
    fi

    echo
    printf '%s NOC Dashboard is running%s\n' "$C_G" "$C_0"
    if [ -n "$PROXY" ]; then
        if [ "$HTTPS" = 1 ]; then echo "  Open:   https://$DOMAIN"; else echo "  Open:   http://$DOMAIN"; fi
    elif [ "$HOST" = "0.0.0.0" ]; then
        local ip
        ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
        echo "  Open:   http://${ip:-this-server}:$PORT"
    else
        echo "  Open:   http://127.0.0.1:$PORT  (only on this machine; use --lan, --nginx or --apache to reach it from elsewhere)"
    fi
    if [ -n "$FIRST_LOGIN" ]; then
        echo "  First login (change it under Settings):"
        printf '%s\n' "$FIRST_LOGIN" | sed 's/^ */    /'
    elif [ "$fresh" = 0 ]; then
        echo "  Login:  unchanged (your existing data in $DATA_DIR was kept)"
    else
        echo "  Login:  see: sudo journalctl -u $SERVICE | grep -A3 'First run'"
    fi
    echo "  Data:   $DATA_DIR  (back this up; Setup > Backup & Restore in the app)"
    echo "  Logs:   sudo journalctl -u $SERVICE -f"
    echo "  Update: sudo bash $APP_DIR/linux/install.sh --update"
    if [ "$HOST" = "0.0.0.0" ] && command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
        echo "  Firewall: sudo firewall-cmd --permanent --add-port=$PORT/tcp && sudo firewall-cmd --reload"
    fi
}

do_update() {
    [ -d "$APP_DIR/.git" ] && [ -f "$UNIT_FILE" ] || die "no install found in $APP_DIR; run without --update first"
    install_prereqs
    # keep the installed branch and repository unless given
    if [ -z "${NOC_BRANCH:-}" ] && [ "$BRANCH" = main ]; then
        BRANCH="$(git_app rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)"
        [ "$BRANCH" = HEAD ] && BRANCH=main
    fi
    local before
    before="$(git_app rev-parse --short HEAD)"
    fetch_code
    setup_venv
    load_saved
    PORT="${SAVED_PORT:-8082}"
    # rewrite the unit so service improvements arrive with updates; keeps host/port
    HOST="${SAVED_HOST:-127.0.0.1}"
    write_config
    start_service
    echo
    printf '%s NOC Dashboard updated%s (%s -> %s); settings and data were kept.\n' \
        "$C_G" "$C_0" "$before" "$(git_app rev-parse --short HEAD)"
}

do_uninstall() {
    step "Removing NOC Dashboard"
    if systemctl list-unit-files "${SERVICE}.service" >/dev/null 2>&1 && [ -f "$UNIT_FILE" ]; then
        systemctl disable --now --quiet "$SERVICE" 2>/dev/null || true
    fi
    rm -f "$UNIT_FILE" "$ENV_FILE"
    systemctl daemon-reload
    systemctl reset-failed "$SERVICE" 2>/dev/null || true
    ok "service removed"
    remove_proxy_sites
    if [ -d "$APP_DIR" ]; then
        rm -rf "$APP_DIR"
        ok "removed $APP_DIR"
    fi
    if [ "$PURGE" = 1 ]; then
        rm -rf "$DATA_DIR"
        ok "removed the data in $DATA_DIR"
        if id "$SVC_USER" >/dev/null 2>&1; then
            userdel "$SVC_USER" 2>/dev/null || true
            ok "removed user '$SVC_USER'"
        fi
        echo "NOC Dashboard and its data are gone."
    else
        echo "NOC Dashboard is removed. Your data was KEPT in $DATA_DIR"
        echo "(a new install picks it up again; delete it with --uninstall --purge)."
    fi
    echo "HTTPS certificates made by certbot were left alone (sudo certbot delete to remove them)."
}

case "$ACTION" in
    install)   do_install ;;
    update)    do_update ;;
    uninstall) do_uninstall ;;
esac
