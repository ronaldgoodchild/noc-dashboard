// ─── State ───────────────────────────────────────────────────────────────
let state = { nodes: [], summary: {}, events: [] };
let countdown = 30;
let countdownTimer = null;
let refreshTimer = null;
// Groups start folded. A group with a server down opens by itself and shows only that server.
let groupChoice = new Map();     // group -> 'open' | 'folded', what the person clicked
let knownDown = new Set();       // servers that were down at the last refresh
let filterChoice = new Set();    // groups folded by hand while a search or filter is on
let expandedHosts = new Set();   // IPs whose detail row is open; survives the auto-refresh
let currentFilter = { type: 'all', value: '' };   // all | group | favorites | offline

// ─── API Helpers ─────────────────────────────────────────────────────────
async function api(url, opts = {}) {
    const defaults = { headers: { 'Content-Type': 'application/json' } };
    const resp = await fetch(url, { ...defaults, ...opts });
    if (!resp.ok) {
        let errMsg = `HTTP ${resp.status}`;
        try { const e = await resp.json(); errMsg = e.error || errMsg; } catch {}
        throw new Error(errMsg);
    }
    return resp.json();
}

// ─── Toast ───────────────────────────────────────────────────────────────
function toast(msg, type = 'info') {
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 4000);
}

// ─── Data Refresh ────────────────────────────────────────────────────────
async function fetchStatus() {
    try {
        const data = await api('/api/status');
        state = data;
        noteNewOutages();
        renderProblemStrip();
        showProblemPopup(data.problems);
        renderSidebar();
        renderCards();
        renderSummary();
        renderInternet();
        renderLog();
        updateTagFilter();
        countdown = data.summary.scan_interval || 30;
    } catch (e) {
        console.error('Fetch error:', e);
    }
}

function startCountdown() {
    if (countdownTimer) clearInterval(countdownTimer);
    countdownTimer = setInterval(() => {
        countdown--;
        document.getElementById('countdown').textContent = `${countdown}s`;
        if (countdown <= 0) {
            countdown = state.summary?.scan_interval || 30;
            fetchStatus();
        }
    }, 1000);
}

async function forceRefresh() {
    toast('🔄 Scan triggered...', 'info');
    await api('/api/refresh', { method: 'POST' });
    setTimeout(fetchStatus, 3000);
    countdown = state.summary?.scan_interval || 30;
}

// ─── Render Summary ──────────────────────────────────────────────────────
function renderSummary() {
    const s = state.summary || {};
    const active  = (s.total || 0) - (s.maintenance || 0);
    const offline = active - (s.online || 0);
    const health  = offline <= 0 ? 'good' : (s.online > 0 ? 'warn' : 'bad');

    // Header pill: overall health, naming the servers that are down (up to 3, then "+N more";
    // full list in the tooltip) so they are easy to find
    const pill = document.getElementById('healthPill');
    const pillTxt = document.getElementById('healthPillText');
    if (pill) {
        pill.classList.remove('good', 'warn', 'bad');
        pill.classList.add(health);
        const downNames = (state.nodes || []).filter(n => n.online === false && !n.in_maintenance).map(n => n.name);
        const shown = downNames.slice(0, 3).join(', ') + (downNames.length > 3 ? ` +${downNames.length - 3} more` : '');
        pillTxt.textContent = health === 'good'
            ? 'All systems operational'
            : (health === 'warn' ? `${offline} server${offline === 1 ? '' : 's'} down` + (shown ? ': ' + shown : '') : 'All servers down');
        pill.title = `${s.online || 0}/${active} online, ${s.maintenance || 0} in maintenance`
            + (downNames.length ? '\nDown: ' + downNames.join(', ') : '');
    }
    renderMaintPill();
    const header = document.getElementById('mainHeader');
    if (header) {
        header.classList.remove('health-good', 'health-warn', 'health-bad');
        header.classList.add('health-' + health);
    }

    const lc = document.getElementById('lastCheck');
    if (lc) lc.textContent = `Last: ${s.last_scan || 'never'}`;
}

// ─── Render Log ──────────────────────────────────────────────────────────
function renderLog() {
    const el = document.getElementById('logEntries');
    const events = state.events || [];
    el.innerHTML = events.slice().reverse().map(e =>
        `<div class="log-entry"><span class="log-ts">${e.ts}</span> <span class="log-${e.level}">[${e.level}]</span> ${escHtml(e.msg)}</div>`
    ).join('');
}

function clearLogDisplay() {
    document.getElementById('logEntries').innerHTML = '<div style="color:var(--text-dim);padding:1rem;">Log cleared (display only)</div>';
}

// ─── Group constants ─────────────────────────────────────────────────────
const GROUP_COLORS = [
    '#0d9488','#3b82f6','#6366f1','#a855f7',
    '#f97316','#eab308','#22c55e','#ef4444',
];
const GROUP_ICON_MAP = {
    'nas':'🗄️','storage':'🗄️','nas & storage':'🗄️','nas storage':'🗄️',
    'virtualization':'⚡','virtual':'⚡','proxmox':'⚡',
    'media':'🎬','media services':'🎬',
    'security':'📹','cameras':'📹','security & cameras':'📹','security cameras':'📹',
    'casaos':'📦','casaos apps':'📦','apps':'📦',
    'network':'🌐','networking':'🌐',
    'cloud':'☁️','backup':'💾','database':'🗃️','home':'🏠',
};
function getGroupIcon(name) {
    return GROUP_ICON_MAP[name.toLowerCase()] || '🖥️';
}
const isDown = n => !n.in_maintenance && (state.problems || []).some(p => p.kind === 'down' && p.ip === n.ip);

// A new outage opens its group again, even if that group was folded by hand
function noteNewOutages() {
    const down = new Set();
    (state.nodes || []).filter(isDown).forEach(n => {
        down.add(n.ip);
        if (!knownDown.has(n.ip) && groupChoice.get(n.group || 'Ungrouped') === 'folded') groupChoice.delete(n.group || 'Ungrouped');
    });
    knownDown = down;
}

const filtering = () => currentFilter.type !== 'all' || !!document.getElementById('searchBox').value
    || !!document.getElementById('tagFilter').value;

// 'open' = every server, 'down' = only the servers that are down, 'folded' = header only
function groupView(name, gnodes) {
    if (filtering()) return filterChoice.has(name) ? 'folded' : 'open';
    return groupChoice.get(name) || (gnodes.some(isDown) ? 'down' : 'folded');
}

function toggleGroup(name) {
    if (filtering()) {
        if (!filterChoice.delete(name)) filterChoice.add(name);
    } else {
        const gnodes = state.nodes.filter(n => (n.group || 'Ungrouped') === name);
        groupChoice.set(name, groupView(name, gnodes) === 'folded' ? 'open' : 'folded');
    }
    renderGroups();
}
function openWholeGroup(name) { groupChoice.set(name, 'open'); renderGroups(); }

// ─── Needs attention (red list above the groups) ──────────────────────────
function renderProblemStrip() {
    const el = document.getElementById('problemStrip');
    const list = state.problems || [];
    el.innerHTML = list.length ? `<div class="pb-strip"><div class="pb-strip-title">🚨 Needs attention (${list.length})</div>`
        + list.map(p => `<div class="pb-row pb-${p.kind}" data-ip="${escAttr(p.ip)}" role="button" tabindex="0" title="Go to this server">${problemLine(p)}<span class="pb-go">Show ›</span></div>`).join('') + '</div>' : '';
    el.onclick = e => { const r = e.target.closest('.pb-row'); if (r) goToServer(r.dataset.ip); };
    el.onkeydown = e => { if (e.key === 'Enter' && e.target.matches('.pb-row')) goToServer(e.target.dataset.ip); };
}

function goToServer(ip) {
    const n = state.nodes.find(x => x.ip === ip);
    if (!n) return;
    document.getElementById('searchBox').value = '';
    document.getElementById('tagFilter').value = '';
    currentFilter = { type: 'all', value: '' };
    const group = n.group || 'Ungrouped';
    if (!isDown(n) || groupChoice.get(group) === 'folded') groupChoice.set(group, 'open');
    renderSidebar();
    renderGroups();
    const card = [...document.querySelectorAll('.mini-card')].find(c => c.dataset.ip === ip);
    if (card) {
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.classList.add('pb-flash');
        setTimeout(() => card.classList.remove('pb-flash'), 2500);
    }
}

// ─── Render Groups ────────────────────────────────────────────────────────
function renderGroups() {
    const area      = document.getElementById('cardsArea');
    const search    = document.getElementById('searchBox').value.toLowerCase();
    const tagFilter = document.getElementById('tagFilter').value;

    const filtered = state.nodes.filter(n => {
        if (search) {
            const hay = `${n.name} ${n.ip} ${(n.tags||[]).join(' ')} ${n.description||''} ${(n.hosts||[]).map(h=>h.label).join(' ')}`.toLowerCase();
            if (!hay.includes(search)) return false;
        }
        if (tagFilter && !(n.tags||[]).includes(tagFilter)) return false;
        // Sidebar filter
        if (currentFilter.type === 'group'     && (n.group || 'Ungrouped') !== currentFilter.value) return false;
        if (currentFilter.type === 'favorites' && !n.favorite) return false;
        if (currentFilter.type === 'offline'   && (n.online || n.in_maintenance)) return false;
        if (currentFilter.type === 'maint'     && !n.in_maintenance) return false;
        return true;
    });

    // Sort within each group: servers that are down first, then favorites
    const rank = n => (isDown(n) ? 2 : 0) + (n.favorite ? 1 : 0);
    filtered.sort((a, b) => rank(b) - rank(a));

    // Build ordered group map (first-seen order)
    const groupMap = new Map();
    filtered.forEach(n => {
        const g = n.group || 'Ungrouped';
        if (!groupMap.has(g)) groupMap.set(g, []);
        groupMap.get(g).push(n);
    });

    let gi = 0;
    area.innerHTML = [...groupMap.entries()].map(([g, gnodes]) => {
        const color  = GROUP_COLORS[gi++ % GROUP_COLORS.length];
        const icon   = getGroupIcon(g);
        const view   = groupView(g, gnodes);
        const col    = view === 'folded';
        const down   = gnodes.filter(isDown);
        const shown  = view === 'down' ? down : gnodes;
        const online = gnodes.filter(n => n.online && !n.in_maintenance).length;
        const total  = gnodes.length;
        const active = gnodes.filter(n => !n.in_maintenance).length;   // maintenance is not "down"
        const badgeColor = !active ? 'var(--orange)' : online === active ? 'var(--green)' : online > 0 ? 'var(--yellow)' : 'var(--red)';
        return `
        <div class="group-section${down.length ? ' has-down' : ''}" data-group="${escAttr(g)}" style="border-color:${color}40;">
            <div class="group-header" style="border-bottom-color:${color}22;">
                <span class="group-chevron">${col ? '▶' : '▼'}</span>
                <span class="group-icon">${icon}</span>
                <span class="group-title" style="color:${color}dd;">${escHtml(g)}</span>
                <span class="group-badge" style="color:${badgeColor};">${online}/${total}</span>
                ${down.length ? `<span class="group-down">🔴 ${down.length} down: ${escHtml(down.map(n => n.name).join(', '))}</span>` : ''}
                <button class="btn btn-sm btn-outline group-add-btn" title="Add server to ${escAttr(g)}">➕</button>
            </div>
            <div class="group-cards${col ? ' collapsed' : ''}">
                ${shown.map(n => renderMiniCard(n)).join('')}
                ${shown.length < gnodes.length ? `<button class="btn btn-sm btn-outline group-all-btn">Show all ${gnodes.length} servers in ${escHtml(g)}</button>` : ''}
            </div>
        </div>`;
    }).join('');
    // One handler and data-group, so group names with quotes are safe
    area.onclick = e => {
        const section = e.target.closest('.group-section');
        if (!section) return;
        if (e.target.closest('.group-add-btn')) showAddServer(section.dataset.group);
        else if (e.target.closest('.group-all-btn')) openWholeGroup(section.dataset.group);
        else if (e.target.closest('.group-header')) toggleGroup(section.dataset.group);
    };
    const anyFolded = [...groupMap.entries()].some(([g, gnodes]) => groupView(g, gnodes) !== 'open');
    document.getElementById('collapseAllBtn').textContent = anyFolded ? '⊞ Open all' : '⊟ Fold all';
}

function renderCards() { renderGroups(); }

// ─── Left Sidebar Navigation ──────────────────────────────────────────────
function renderSidebar() {
    const nav = document.getElementById('sidebarNav');
    if (!nav) return;

    const nodes = state.nodes || [];
    const favCount = nodes.filter(n => n.favorite).length;
    const offCount = nodes.filter(n => !n.online && !n.in_maintenance).length;

    // Group order = first-seen
    const groupMap = new Map();
    nodes.forEach(n => {
        const g = n.group || 'Ungrouped';
        if (!groupMap.has(g)) groupMap.set(g, []);
        groupMap.get(g).push(n);
    });

    // data-* attributes (not inline JS strings) so group names with quotes are safe
    const item = (type, value, icon, label, count, opts = {}) => {
        const active = currentFilter.type === type && currentFilter.value === value;
        const dot = opts.dotColor
            ? `<span class="sb-dot" style="background:${opts.dotColor};"></span>` : '';
        const cnt = (count !== null && count !== undefined)
            ? `<span class="sb-count" style="${opts.countColor ? 'color:' + opts.countColor : ''}">${count}</span>` : '';
        return `<div class="sb-item${active ? ' active' : ''}" data-type="${type}" data-value="${escAttr(value)}">
            <span class="sb-icon">${dot || icon}</span>
            <span class="sb-label">${escHtml(label)}</span>${cnt}
        </div>`;
    };

    let html = item('all', '', '🗂️', 'All servers', nodes.length);
    [...groupMap.entries()].forEach(([g, gnodes]) => {
        const online = gnodes.filter(n => n.online && !n.in_maintenance).length;
        const active = gnodes.filter(n => !n.in_maintenance).length;
        const dotColor = !active ? 'var(--orange)' : online === active ? 'var(--green)' : online > 0 ? 'var(--yellow)' : 'var(--red)';
        html += item('group', g, getGroupIcon(g), g, `${online}/${gnodes.length}`, { dotColor });
    });
    html += '<div class="sb-divider"></div>';
    html += item('favorites', '', '⭐', 'Favorites', favCount);
    html += item('offline', '', '⚠️', 'Offline', offCount, { countColor: offCount > 0 ? 'var(--red)' : '' });
    const maintCount = nodes.filter(n => n.in_maintenance).length;
    if (maintCount) html += item('maint', '', '🔧', 'Maintenance', maintCount, { countColor: 'var(--orange)' });

    nav.innerHTML = html;
    nav.onclick = e => {
        const el = e.target.closest('.sb-item');
        if (el) setFilter(el.dataset.type, el.dataset.value);
    };
}

function setFilter(type, value) {
    // Clicking the active filter again clears it back to "all"
    if (currentFilter.type === type && currentFilter.value === value && type !== 'all') {
        currentFilter = { type: 'all', value: '' };
    } else {
        currentFilter = { type, value };
    }
    filterChoice.clear();
    renderSidebar();
    renderCards();
}

// ─── Right Rail: Internet ──────────────────────────────────────────────────
function renderInternet() {
    const body = document.getElementById('internetBody');
    if (!body) return;
    const net = state.summary && state.summary.internet;
    if (!net) {
        body.innerHTML = '<div class="rail-sub">No speed test run yet</div>';
        return;
    }
    // Sparkline from persisted server-side history (download Mbps over time)
    const hist = (state.summary.internet_history || []).map(h => h.down);
    const maxDown = Math.max(1, ...hist);
    const bars = hist.map(d =>
        `<div style="height:${Math.max(6, Math.round(d / maxDown * 100))}%;" title="${d} Mbps"></div>`
    ).join('');

    body.innerHTML = `
        <div class="rail-big">${net.down} <span class="unit">Mbps ↓</span></div>
        <div class="rail-sub">${net.up} Mbps ↑ &nbsp;·&nbsp; ${net.ping} ms</div>
        <div class="rail-sub" style="margin-top:0.2rem;">${escHtml(net.server || '')}</div>
        <div class="rail-spark">${bars}</div>
        <div class="rail-sub" style="margin-top:0.35rem;font-size:0.66rem;">Last: ${escHtml(net.ts || '')}</div>`;
}

async function railSpeedTest(btn) {
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = '⏳ Testing… (~25s)';
    try {
        const res = await api('/api/speedtest', { method: 'POST' });
        if (res.error) {
            toast('❌ ' + res.error, 'error');
        } else {
            // Update immediately, then let the next poll keep it fresh
            state.summary = state.summary || {};
            const entry = {
                down: res.download_mbps, up: res.upload_mbps,
                ping: res.ping_ms, server: res.server,
                ts: new Date().toLocaleString(),
            };
            state.summary.internet = entry;
            state.summary.internet_history = [...(state.summary.internet_history || []), entry].slice(-12);
            renderInternet();
            toast('✅ Speed test complete', 'success');
        }
    } catch (e) {
        toast('❌ Speed test failed: ' + e, 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = orig;
    }
}

// ─── Side panel toggles ────────────────────────────────────────────────────
function toggleSidebar() { document.getElementById('sidebar').classList.toggle('collapsed'); }
function toggleRail()    { document.getElementById('rightRail').classList.toggle('collapsed'); }

// ─── Mini Card ────────────────────────────────────────────────────────────
function renderMiniCard(n) {
    const hasGlances = !!n.glances_info;   // has the expandable detail row
    const isMaint  = n.in_maintenance;
    const dotCls   = isMaint ? 'status-maint' : (n.online ? 'status-online'  : 'status-offline');
    const cardGlow = isMaint ? 'card-maint'   : (n.online ? 'card-online'    : 'card-offline');
    const msLabel  = isMaint ? 'MAINT'        : (n.online ? (n.ms == null ? 'OK' : `${n.ms}ms`) : 'OFFLINE');
    const msCls    = isMaint ? 'is-maint'     : (n.online ? 'is-online'      : 'is-offline');

    // Icon
    const iconSlug = (n.icon || '').trim();
    const initial  = (n.name || '?').charAt(0).toUpperCase();
    const iconHtml = iconSlug
        ? `<div class="mini-icon">
               <img src="https://cdn.jsdelivr.net/gh/walkxcode/dashboard-icons@main/png/${escHtml(iconSlug)}.png"
                    alt="" loading="lazy"
                    onerror="this.style.display='none';this.nextElementSibling.style.display='flex'">
               <div class="mini-icon-fb" style="display:none;">${initial}</div>
           </div>`
        : `<div class="mini-icon"><div class="mini-icon-fb">${initial}</div></div>`;

    // IP / description subtitle
    const desc   = n.description || '';
    const ipLine = desc ? `${escHtml(desc)} · ${escHtml(n.ip)}` : escHtml(n.ip);

    // Tags
    const tags = (n.tags || []).map(t => `<span class="mini-tag">${escHtml(t)}</span>`).join('');

    // Connection badges
    const isJob = n.check?.type === 'checkin';      // has no address to ping or scan
    const conns = n.check ? `<span class="mini-conn">${isJob ? '⏰ Check-in' : '🌐 Web page'}</span>` : (n.connections || []).map(c =>
        `<span class="mini-conn">${c.type}:${c.port}</span>`
    ).join('');

    // Uptime bar
    const upColor = n.uptime_pct >= 95 ? 'var(--green)' : n.uptime_pct >= 80 ? 'var(--yellow)' : 'var(--red)';

    // Sub-hosts
    const hosts = (n.hosts || []).map(h => {
        const dc = h.online ? 'status-online' : 'status-offline';
        const ms = h.online ? `${h.ms}ms` : 'offline';
        return `<div class="mini-host-row">
            <span class="mini-host-dot ${dc}"></span>
            <span>${escHtml(h.label)}</span>
            <span style="color:var(--text-dim);font-family:monospace;font-size:0.65rem;margin-left:0.2rem;">${h.ip}${h.port ? ':'+h.port : ''}</span>
            <span style="margin-left:auto;font-size:0.65rem;color:${h.online ? 'var(--green)' : 'var(--red)'}">${ms}</span>
        </div>`;
    }).join('');

    // Inline stat chips (Plex, Synology, etc.); Glances hosts show more in the detail row below
    const stats = (!hasGlances && n.stats && n.stats.length)
        ? `<div class="mini-stats">${n.stats.map(s =>
            `<div class="mini-stat">
                <div class="mini-stat-val">${escHtml(String(s.val))}</div>
                <div class="mini-stat-lbl">${escHtml(s.lbl)}</div>
             </div>`).join('')}</div>`
        : '';

    // Footer buttons
    const manageUrl = n.manage_url || n.check?.url;
    const manageBtn = manageUrl
        ? `<a href="${escHtml(manageUrl)}" target="_blank" class="btn btn-sm btn-primary" style="text-decoration:none;">🔗 ${escHtml(n.manage_label||'Manage')}</a>`
        : '';
    const wolBtn = n.mac
        ? `<button class="btn btn-sm btn-outline" onclick="wakeOnLan('${escHtml(n.mac)}')">⚡ WOL</button>` : '';
    const sysMon = n.show_sysmon || n.has_info
        ? `<button class="btn btn-sm btn-outline" onclick="showSystemInfo('${escHtml(n.ip)}')" title="CPU · RAM · Disks · Processes">📊 Info</button>` : '';

    // SSH / RDP one-click
    const sshConn = (n.connections || []).find(c => c.type === 'SSH');
    const rdpConn = (n.connections || []).find(c => c.type === 'RDP');
    const sshBtn  = sshConn
        ? `<a href="ssh://${escHtml(n.ip)}:${sshConn.port}" class="btn btn-sm btn-outline" style="text-decoration:none;" title="Open SSH session">🖲️ SSH</a>`
        : '';
    const rdpBtn  = !rdpConn ? '' : RDP_LINK
        ? `<a href="rdp://${escHtml(n.ip.split(':')[0])}:${escHtml(String(rdpConn.port))}" class="btn btn-sm btn-outline" style="text-decoration:none;" title="Open Remote Desktop">🖥️ RDP</a>`
        : `<button class="btn btn-sm btn-outline" onclick="downloadRdp('${escHtml(n.ip)}')" title="Download RDP file">🖥️ RDP</button>`;

    // Sparkline (shown when data is available)
    const sparkHtml = (!hasGlances && n.sparkline && n.sparkline.length > 3)
        ? `<div class="mini-sparkline">${renderSparkline(n.sparkline)}</div>` : '';

    // Maintenance: how long, since when, and why (stays until turned off unless a window was picked)
    const maintLine = isMaint ? `<div class="mini-maint" title="${escAttr(maintTooltip(n))}">🔧 ${escHtml(maintSummary(n))}${
        n.maint_note ? ` — ${escHtml(n.maint_note)}` : ''}</div>` : '';

    // Last-seen line for offline nodes
    const lastSeen = (!n.online && !n.in_maintenance && n.last_check && n.last_check !== 'never')
        ? `<div class="mini-lastseen">⏱ Last seen: ${escHtml(n.last_check)}</div>` : '';

    // Web page or check-in: what is wrong, the certificate, the last check-in
    const checkNote = (n.reason && !n.online && !n.in_maintenance ? `<div class="mini-lastseen">${escHtml(n.reason)}</div>` : '')
        + (n.check_note ? `<div style="font-size:0.72rem;color:var(--text-dim);">${escHtml(n.check_note)}</div>` : '');

    // Notes badge
    const notesBadge = n.notes
        ? `<div class="mini-notes-badge" title="${escAttr(n.notes)}">📝 ${escHtml(n.notes.slice(0,80))}${n.notes.length > 80 ? '…' : ''}</div>` : '';

    // Copy-IP + Ping + Favorite buttons
    const copyBtn = `<button class="btn btn-sm btn-outline" onclick="copyToClipboard('${escHtml(n.ip)}',this)" title="Copy IP">📋</button>`;
    const pingBtn = `<button class="btn btn-sm btn-outline" onclick="livePing('${escHtml(n.ip)}')" title="Live Ping">📡 Ping</button>`;
    const favBtn  = `<span class="mini-fav" onclick="event.stopPropagation();toggleFavorite('${escHtml(n.ip)}')" title="${n.favorite ? 'Unstar' : 'Star this server'}">${n.favorite ? '⭐' : '☆'}</span>`;

    // RustDesk button — only shown when a RustDesk ID is configured (like SSH)
    const rdTarget  = (n.rustdesk_id || '').trim();
    const rustdeskBtn = rdTarget
        ? `<button class="btn btn-sm btn-rustdesk" onclick="launchRustDesk('${escHtml(rdTarget)}','${escHtml(n.name)}')" title="Open in RustDesk → ${escHtml(rdTarget)}">🖥 RustDesk</button>`
        : '';

    // Power control — only for noc-agent tagged servers
    const hasAgent  = (n.tags||[]).some(t => t.toLowerCase() === 'noc-agent');
    const powerBtn  = hasAgent
        ? `<button class="btn btn-sm btn-warning" onclick="showPowerControl('${escHtml(n.ip)}','${escHtml(n.name)}')" title="Remote Power Control">⚡ Power</button>`
        : '';

    // Bulk-select checkbox
    const bulkChk = `<input type="checkbox" class="mini-check" data-ip="${escHtml(n.ip)}"
        onclick="event.stopPropagation();updateBulkCount()" title="Select for bulk action">`;

    // Custom card color override
    const colorStyle = n.card_color && !isDown(n)   // a server that is down is always red
        ? `style="border-color:${escAttr(n.card_color)}60;box-shadow:0 0 0 1px ${escAttr(n.card_color)}30,0 0 18px ${escAttr(n.card_color)}18;"` : '';

    return `<div class="mini-card ${cardGlow}" data-ip="${escHtml(n.ip)}" ${colorStyle}>
        ${bulkChk}
        <span class="mini-dot ${dotCls}" title="${msLabel}"></span>

        <div class="mini-header" ${hasGlances ? `style="cursor:pointer;" onclick="toggleCardExpand('${escHtml(n.ip)}')" title="Click to ${expandedHosts.has(n.ip) ? 'hide' : 'show'} System / Storage / Containers / Network"` : ''}>
            ${iconHtml}
            <div class="mini-title-block">
                <div class="mini-name">${favBtn} ${escHtml(n.name)}</div>
                <div class="mini-ip">${ipLine}</div>
            </div>
            ${hasGlances ? `<span class="mini-chevron" style="color:var(--text-dim);font-size:0.9rem;margin-right:0.3rem;">${expandedHosts.has(n.ip) ? '▲' : '▼'}</span>` : ''}
            <span class="mini-ms ${msCls}">${msLabel}</span>
        </div>

        <div class="mini-body">
            ${tags  ? `<div class="mini-tags">${tags}</div>`   : ''}
            ${conns ? `<div class="mini-conns">${conns}</div>` : ''}
            <div class="mini-uptime">
                <span title="Last 30 days, from when the saved history started">Uptime: ${n.uptime_pct}%</span>
                <div class="mini-uptrack">
                    <div class="mini-upfill" style="width:${n.uptime_pct}%;background:${upColor}"></div>
                </div>
            </div>
            ${hosts ? `<div class="mini-hosts">${hosts}</div>` : ''}
            ${stats}
            ${sparkHtml}
            ${maintLine}
            ${lastSeen}
            ${checkNote}
            ${notesBadge}
        </div>

        <div class="mini-footer">
            ${manageBtn}
            ${sysMon}
            ${isJob ? '' : pingBtn}
            ${wolBtn}
            ${sshBtn}
            ${rdpBtn}
            ${rustdeskBtn}
            ${powerBtn}
            ${isJob ? '' : `<button class="btn btn-sm btn-outline" onclick="showPortScan('${escHtml(n.ip)}')">🔍 Ports</button>
            <button class="btn btn-sm btn-outline" onclick="showTraceroute('${escHtml(n.ip)}')">🗺️ Trace</button>
            <button class="btn btn-sm btn-outline" onclick="showNslookup('${escHtml(n.ip)}')">🌐 NS</button>`}
            <a class="btn btn-sm btn-outline" style="text-decoration:none;" target="_blank" href="/report/${encodeURIComponent(n.ip)}">📋 Report</a>
            <button class="btn btn-sm ${isMaint ? 'btn-maint-on' : 'btn-outline'}" onclick="toggleMaintenance('${escHtml(n.ip)}')">${isMaint ? '✅ End Maint' : '🔧 Maint'}</button>
            ${copyBtn}
            <button class="btn btn-sm btn-outline" onclick="showEditServer('${escHtml(n.ip)}')">✏️ Edit</button>
            <button class="btn btn-sm btn-danger"  onclick="deleteServer('${escHtml(n.ip)}')">🗑️ Del</button>
        </div>
    </div>` + (hasGlances ? _glancesDetailRow(n.ip, n.glances_info, n.share_usage) : '');
}

function renderSparkline(data) {
    if (!data || data.length < 2) return '<svg class="sparkline" viewBox="0 0 300 32"><text x="150" y="20" fill="#94a3b8" text-anchor="middle" font-size="10">Collecting data...</text></svg>';
    const w = 300, h = 32, pad = 2;
    const validMs = data.filter(v => v > 0);
    const maxMs = Math.max(10, ...validMs);
    const step = (w - pad * 2) / (data.length - 1);
    let path = '';
    let dots = '';
    data.forEach((v, i) => {
        if (v < 0) return;  // skip offline points
        const x = pad + i * step;
        const y = h - pad - ((v / maxMs) * (h - pad * 2));
        if (!path) path = `M ${x} ${y}`;
        else path += ` L ${x} ${y}`;
        // Mark offline neighbors
        if (i > 0 && data[i-1] < 0) {
            dots += `<circle cx="${x}" cy="${y}" r="2" fill="var(--yellow)"/>`;
        }
    });
    // Fill area
    const firstValid = data.findIndex(v => v > 0);
    const lastValid = data.length - 1 - [...data].reverse().findIndex(v => v > 0);
    const fillPath = path + ` L ${pad + lastValid * step} ${h - pad} L ${pad + firstValid * step} ${h - pad} Z`;

    // Offline regions
    let offlineRects = '';
    let offStart = -1;
    data.forEach((v, i) => {
        if (v < 0 && offStart === -1) offStart = i;
        if ((v >= 0 || i === data.length - 1) && offStart !== -1) {
            const x1 = pad + offStart * step;
            const x2 = pad + (v < 0 ? i : i - 1) * step;
            offlineRects += `<rect x="${x1}" y="0" width="${Math.max(2, x2-x1)}" height="${h}" fill="rgba(239,68,68,0.1)"/>`;
            offStart = -1;
        }
    });

    return `<svg class="sparkline" viewBox="0 0 ${w} ${h}">
        ${offlineRects}
        <path d="${fillPath}" fill="rgba(59,130,246,0.15)" stroke="none"/>
        <path d="${path}" fill="none" stroke="var(--accent)" stroke-width="1.5"/>
        ${dots}
    </svg>`;
}

// ─── Tag Filter ──────────────────────────────────────────────────────────
function updateTagFilter() {
    const sel = document.getElementById('tagFilter');
    const current = sel.value;
    const tags = new Set();
    state.nodes.forEach(n => (n.tags || []).forEach(t => tags.add(t)));
    sel.innerHTML = '<option value="">All Servers</option>' +
        [...tags].sort().map(t => `<option value="${t}" ${t===current?'selected':''}>${t}</option>`).join('');
}

function filterCards() { filterChoice.clear(); renderCards(); }

// ─── View mode ───────────────────────────────────────────────────────────
let _listView = false;
function toggleViewMode() {
    _listView = !_listView;
    const area = document.getElementById('cardsArea');
    const btn  = document.getElementById('viewToggleBtn');
    area.classList.toggle('list-view', _listView);
    btn.textContent  = _listView ? '🃏 Cards' : '📋 List';
    btn.classList.toggle('btn-view-active', _listView);
}

// ─── Bulk actions ────────────────────────────────────────────────────────
let _bulkMode = false;
function toggleBulkMode() {
    _bulkMode = !_bulkMode;
    document.getElementById('cardsArea').classList.toggle('bulk-mode', _bulkMode);
    document.getElementById('bulkBar').classList.toggle('active', _bulkMode);
    document.getElementById('bulkModeBtn').classList.toggle('btn-view-active', _bulkMode);
    if (!_bulkMode) { bulkClear(); }
}
function _selectedIps() {
    return [...document.querySelectorAll('.mini-check:checked')].map(el => el.dataset.ip);
}
function updateBulkCount() {
    document.getElementById('bulkCount').textContent = _selectedIps().length;
}
function bulkClear() {
    document.querySelectorAll('.mini-check').forEach(el => el.checked = false);
    updateBulkCount();
}
function bulkSelectAll() {
    document.querySelectorAll('.mini-check').forEach(el => el.checked = true);
    updateBulkCount();
}
async function bulkMaintenance(action) {
    const ips = _selectedIps();
    if (!ips.length) { toast('No servers selected', 'info'); return; }
    if (action === 'enter') {
        pickMaintenance(`${ips.length} server${ips.length === 1 ? '' : 's'}`, async (duration, note) => {
            await api('/api/bulk-maintenance', { method:'POST', body:JSON.stringify({ips, action, duration, note}) });
            toast(`🔧 Maintenance ON for ${ips.length} servers`, 'success');
            fetchStatus();
        });
        return;
    }
    await api('/api/bulk-maintenance', { method:'POST', body:JSON.stringify({ips, action}) });
    toast(`✅ Maintenance OFF for ${ips.length} servers`, 'success');
    fetchStatus();
}
async function bulkMoveGroup() {
    const ips = _selectedIps();
    if (!ips.length) { toast('No servers selected', 'info'); return; }
    const group = prompt('Move selected servers to group:');
    if (group === null) return;
    await api('/api/bulk-group', { method:'POST', body:JSON.stringify({ips, group: group.trim()}) });
    toast(`📁 Moved ${ips.length} servers to "${group}"`, 'success');
    toggleBulkMode();
    fetchStatus();
}
async function bulkDelete() {
    const ips = _selectedIps();
    if (!ips.length) { toast('No servers selected', 'info'); return; }
    if (!confirm(`Delete ${ips.length} server(s)? This cannot be undone.`)) return;
    await api('/api/bulk-delete', { method:'POST', body:JSON.stringify({ips}) });
    toast(`🗑️ Deleted ${ips.length} servers`, 'success');
    toggleBulkMode();
    fetchStatus();
}

// ─── Favorite toggle ─────────────────────────────────────────────────────
async function toggleFavorite(ip) {
    const data = await api('/api/favorite', { method:'POST', body:JSON.stringify({ip}) });
    // Optimistic local update
    const node = state.nodes.find(n => n.ip === ip);
    if (node) node.favorite = data.favorite;
    renderCards();
}

// ─── RustDesk Launcher ───────────────────────────────────────────────────
async function launchRustDesk(target, name) {
    // Try URL scheme first (works if RustDesk is installed with protocol handler)
    const urlScheme = `rustdesk://connection/new/id=${encodeURIComponent(target)}`;

    openModal(`🖥 RustDesk — ${escHtml(name || target)}`,
    `<div style="text-align:center;padding:1rem 0;">
        <div style="font-size:3rem;margin-bottom:0.75rem;">🖥</div>
        <div style="font-size:1rem;font-weight:600;margin-bottom:0.25rem;">${escHtml(name || target)}</div>
        <div style="font-family:monospace;color:var(--accent);font-size:0.9rem;margin-bottom:1.5rem;">${escHtml(target)}</div>
        <div id="rdStatus" style="color:var(--text-dim);font-size:0.82rem;margin-bottom:1rem;">
            Click a button below to connect.
        </div>
        <div style="display:flex;flex-direction:column;gap:0.6rem;max-width:320px;margin:0 auto;">
            <button class="btn btn-primary" style="padding:0.7rem;"
                    onclick="rdLaunchUrl('${escHtml(urlScheme)}')">
                🚀 Open with RustDesk (URL scheme)
            </button>
            <button class="btn btn-outline" style="padding:0.7rem;"
                    onclick="rdLaunchServer('${escHtml(target)}')">
                🖥 Launch via NOC server
            </button>
        </div>
        <div style="margin-top:1.25rem;font-size:0.72rem;color:var(--text-dim);line-height:1.6;">
            <b>URL scheme</b> opens RustDesk directly in your browser if the app is installed.<br>
            <b>NOC server</b> calls the server machine to launch RustDesk there (useful when the<br>
            dashboard is open on the same PC where RustDesk is installed).
        </div>
        <div style="margin-top:1rem;padding:0.6rem;background:var(--card-border);border-radius:6px;font-size:0.72rem;text-align:left;">
            <b style="color:var(--text-dim);">Target ID / IP:</b>
            <span style="font-family:monospace;color:var(--accent);">${escHtml(target)}</span><br>
            <span style="color:var(--text-dim);">Change the RustDesk ID in ✏️ Edit → RustDesk ID field.</span>
        </div>
     </div>`, []);
}

function rdLaunchUrl(scheme) {
    document.getElementById('rdStatus').innerHTML =
        '<span style="color:var(--green);">✅ Opening RustDesk via URL scheme…</span>';
    window.location.href = scheme;
}

async function rdLaunchServer(target) {
    document.getElementById('rdStatus').innerHTML =
        '<span style="color:var(--accent);">⏳ Launching RustDesk on server…</span>';
    try {
        const data = await api('/api/launch-rustdesk',
            { method:'POST', body: JSON.stringify({ target }) });
        if (data.ok) {
            document.getElementById('rdStatus').innerHTML =
                `<span style="color:var(--green);">✅ RustDesk launched! (${escHtml(data.exe||'')})</span>`;
        } else {
            document.getElementById('rdStatus').innerHTML =
                `<span style="color:var(--red);">❌ ${escHtml(data.error||'Failed')}</span>
                 <div style="font-size:0.7rem;margin-top:0.4rem;color:var(--text-dim);">
                    Install RustDesk on this PC, or use the URL scheme button above.
                 </div>`;
        }
    } catch (e) {
        document.getElementById('rdStatus').innerHTML =
            `<span style="color:var(--red);">❌ ${escHtml(e.message)}</span>`;
    }
}

// ─── Remote Power Control ─────────────────────────────────────────────────
function showPowerControl(ip, name) {
    const actions = [
        { id:'reboot',    icon:'🔄', label:'Reboot',    desc:'Restarts in 10 seconds',    cls:'btn-warning' },
        { id:'shutdown',  icon:'⏹',  label:'Shutdown',  desc:'Powers off in 10 seconds',  cls:'btn-warning' },
        { id:'cancel',    icon:'🚫', label:'Cancel',    desc:'Abort pending shutdown/reboot', cls:'btn-outline' },
        { id:'lock',      icon:'🔒', label:'Lock',      desc:'Lock the screen now',        cls:'btn-outline' },
        { id:'sleep',     icon:'💤', label:'Sleep',     desc:'Put the PC to sleep',        cls:'btn-outline' },
        { id:'hibernate', icon:'❄️', label:'Hibernate', desc:'Hibernate the PC',           cls:'btn-outline' },
        { id:'logoff',    icon:'🚪', label:'Log Off',   desc:'Log off current user',       cls:'btn-outline' },
    ];
    const html = `
        <div style="text-align:center;margin-bottom:1rem;">
            <div style="font-size:0.85rem;color:var(--text-dim);">
                Sending command to <b style="color:var(--text);">${escHtml(name)}</b>
                via NOC Agent &nbsp;·&nbsp;
                <span style="font-family:monospace;color:var(--accent);">${escHtml(ip)}</span>
            </div>
            <div id="pwrStatus" style="margin-top:0.6rem;min-height:1.2rem;font-size:0.82rem;"></div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.5rem;">
            ${actions.map(a => `
            <button class="btn ${a.cls}" style="padding:0.65rem 0.5rem;text-align:left;display:flex;align-items:center;gap:0.5rem;"
                    onclick="sendPowerAction('${escHtml(ip)}','${a.id}','${escHtml(name)}')">
                <span style="font-size:1.2rem;">${a.icon}</span>
                <span>
                    <div style="font-weight:600;font-size:0.85rem;">${a.label}</div>
                    <div style="font-size:0.68rem;opacity:0.7;">${a.desc}</div>
                </span>
            </button>`).join('')}
        </div>
        <div style="margin-top:0.75rem;font-size:0.7rem;color:var(--text-dim);border-top:1px solid var(--card-border);padding-top:0.5rem;">
            ⚠️ Reboot &amp; Shutdown have a 10-second window — click Cancel to abort.
            Requires noc_agent.py running on <b>${escHtml(ip)}</b>.
        </div>`;
    openModal(`⚡ Power Control — ${escHtml(name)}`, html, []);
}

async function sendPowerAction(ip, action, name) {
    document.getElementById('pwrStatus').innerHTML =
        `<span style="color:var(--accent);">⏳ Sending ${action} to ${escHtml(name)}…</span>`;
    try {
        const data = await api('/api/power',
            { method:'POST', body: JSON.stringify({ ip, action }) });
        const ok = data.ok !== false && !data.error;
        document.getElementById('pwrStatus').innerHTML = ok
            ? `<span style="color:var(--green);">✅ ${escHtml(data.msg || action + ' sent')}</span>`
            : `<span style="color:var(--red);">❌ ${escHtml(data.error || 'Failed')}</span>`;
        if (ok) { setTimeout(fetchStatus, 15000); }
    } catch (e) {
        document.getElementById('pwrStatus').innerHTML =
            `<span style="color:var(--red);">❌ ${escHtml(e.message)}</span>`;
    }
}

// ─── Network Discovery ────────────────────────────────────────────────────
async function showNetworkScan() {
    // Auto-detect subnet from first server IP
    let guessSubnet = '10.0.0';
    if (state.nodes && state.nodes.length) {
        const firstIp = (state.nodes[0].ip || '').split(':')[0];
        if (firstIp.match(/^\d+\.\d+\.\d+/)) {
            guessSubnet = firstIp.split('.').slice(0,3).join('.');
        }
    }
    openModal('🔭 Network Discovery', `
        <div style="display:flex;gap:0.5rem;margin-bottom:0.75rem;align-items:flex-end;">
            <div style="flex:1;">
                <label style="display:block;font-size:0.8rem;color:var(--text-dim);margin-bottom:0.3rem;">
                    Subnet  (first 3 octets)
                </label>
                <input id="scanSubnet" value="${guessSubnet}"
                       style="width:100%;padding:0.5rem 0.75rem;background:#1e293b;border:1px solid #334155;border-radius:6px;color:var(--text);"
                       placeholder="e.g. 10.0.0">
            </div>
            <button class="btn btn-primary" onclick="runNetworkScan()" style="padding:0.55rem 1rem;">🔍 Scan</button>
        </div>
        <div id="scanStatus" style="font-size:0.8rem;color:var(--text-dim);margin-bottom:0.5rem;">
            Enter a subnet and click Scan. This scans .1–.254 for live hosts.
        </div>
        <div id="scanResults"></div>`, []);
}

async function runNetworkScan() {
    const subnet = document.getElementById('scanSubnet').value.trim();
    if (!subnet) { toast('Enter a subnet first', 'info'); return; }
    document.getElementById('scanStatus').innerHTML =
        `<span style="color:var(--accent);">⏳ Scanning ${escHtml(subnet)}.1–.254 … (may take 20-30s)</span>`;
    document.getElementById('scanResults').innerHTML = '';
    try {
        const data = await api('/api/network-scan',
            { method:'POST', body: JSON.stringify({ subnet }) });
        const hosts = data.hosts || [];
        document.getElementById('scanStatus').innerHTML =
            `<span style="color:var(--green);">✅ Found <b>${hosts.length}</b> live hosts</span>
             &nbsp;·&nbsp; <button class="btn btn-sm btn-success" onclick="addSelectedHosts()">➕ Add Selected to NOC</button>`;

        if (!hosts.length) {
            document.getElementById('scanResults').innerHTML =
                '<div style="color:var(--text-dim);padding:1rem;text-align:center;">No hosts found.</div>';
            return;
        }

        document.getElementById('scanResults').innerHTML = `
        <div style="max-height:380px;overflow-y:auto;margin-top:0.5rem;">
        <table style="width:100%;border-collapse:collapse;font-size:0.78rem;">
            <thead><tr style="background:var(--card-border);">
                <th style="padding:0.4rem 0.5rem;text-align:left;width:32px;"></th>
                <th style="padding:0.4rem 0.5rem;text-align:left;">IP</th>
                <th style="padding:0.4rem 0.5rem;text-align:left;">Hostname</th>
                <th style="padding:0.4rem 0.5rem;text-align:left;">Open Ports</th>
                <th style="padding:0.4rem 0.5rem;text-align:left;">Detected Tags</th>
                <th style="padding:0.4rem 0.5rem;text-align:left;">Status</th>
            </tr></thead>
            <tbody>
            ${hosts.map((h,i) => `
                <tr style="background:${i%2===0?'var(--card-bg)':'#0d1629'};" data-host='${JSON.stringify(h).replace(/'/g,"&#39;")}'>
                    <td style="padding:0.3rem 0.5rem;">
                        ${h.known
                            ? `<span title="Already in NOC" style="color:var(--green);">✅</span>`
                            : `<input type="checkbox" class="scan-pick" data-ip="${escHtml(h.ip)}" data-hostname="${escHtml(h.hostname)}" data-tags="${escHtml((h.tags||[]).join(','))}" style="accent-color:var(--accent);">`
                        }
                    </td>
                    <td style="padding:0.3rem 0.5rem;font-family:monospace;color:var(--accent);">${escHtml(h.ip)}</td>
                    <td style="padding:0.3rem 0.5rem;color:var(--text-dim);">${escHtml(h.hostname||'—')}</td>
                    <td style="padding:0.3rem 0.5rem;font-family:monospace;font-size:0.7rem;color:var(--text-dim);">${(h.ports||[]).join(', ')}</td>
                    <td style="padding:0.3rem 0.5rem;">${(h.tags||[]).map(t=>`<span class="mini-tag">${escHtml(t)}</span>`).join(' ')}</td>
                    <td style="padding:0.3rem 0.5rem;font-size:0.7rem;color:${h.known?'var(--text-dim)':'var(--green)'};">${h.known?'In NOC':'New'}</td>
                </tr>`).join('')}
            </tbody>
        </table>
        </div>`;
    } catch (e) {
        document.getElementById('scanStatus').innerHTML =
            `<span style="color:var(--red);">❌ ${escHtml(e.message)}</span>`;
    }
}

function addSelectedHosts() {
    const picks = [...document.querySelectorAll('.scan-pick:checked')];
    if (!picks.length) { toast('Select at least one host', 'info'); return; }
    picks.forEach(el => {
        const tags = el.dataset.tags ? el.dataset.tags.split(',').filter(Boolean) : [];
        const name = el.dataset.hostname || el.dataset.ip;
        closeModal();
        // Open the Add Server form pre-filled
        const fakeNode = {
            group: '', description: '', name: name,
            ip: el.dataset.ip, tags,
            connections: [{ type: 'HTTP', port: 80 }],
            manage_url: '', manage_label: 'Manage',
            mac: '', api_key: '', icon: '', rustdesk_id: '',
            show_sysmon: tags.includes('noc-agent'),
        };
        const html = serverFormHtml(fakeNode);
        openModal(`➕ Add  ${escHtml(el.dataset.ip)}`, html, [
            { text: '💾 Save', class: 'btn-success', onclick: () => saveServer() },
        ]);
    });
}

// ─── Live Ping ───────────────────────────────────────────────────────────
async function livePing(ip) {
    const host = ip.split(':')[0];
    openModal(`📡 Live Ping — ${host}`,
        `<div id="pingResult" style="text-align:center;padding:2rem;font-family:monospace;">
            Pinging ${escHtml(host)}…
         </div>`, [
        { text: '🔁 Ping Again', class: 'btn-primary', onclick: () => livePing(ip) },
    ]);
    const data = await api('/api/ping', {
        method: 'POST',
        body: JSON.stringify({ host, count: 4 }),
    });
    if (data.error) {
        document.getElementById('pingResult').innerHTML =
            `<div style="color:var(--red);">⚠️ ${escHtml(data.error)}</div>`;
        return;
    }
    const lossColor = data.loss_pct === 0 ? 'var(--green)' : data.loss_pct < 50 ? 'var(--yellow)' : 'var(--red)';
    const rows = (data.results || []).map((ms, i) =>
        `<div style="padding:0.25rem 0;border-bottom:1px solid var(--card-border);">
            Reply ${i+1}: ${ms !== null
                ? `<span style="color:var(--green);">${ms} ms</span>`
                : `<span style="color:var(--red);">Timed out</span>`}
         </div>`
    ).join('');
    document.getElementById('pingResult').innerHTML = `
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:0.5rem;margin-bottom:1rem;">
            <div style="text-align:center;padding:0.5rem;background:var(--card-border);border-radius:6px;">
                <div style="font-size:1.1rem;font-weight:700;color:var(--green);">${data.min_ms ?? '—'} ms</div>
                <div style="font-size:0.7rem;color:var(--text-dim);">MIN</div>
            </div>
            <div style="text-align:center;padding:0.5rem;background:var(--card-border);border-radius:6px;">
                <div style="font-size:1.1rem;font-weight:700;color:var(--accent);">${data.avg_ms ?? '—'} ms</div>
                <div style="font-size:0.7rem;color:var(--text-dim);">AVG</div>
            </div>
            <div style="text-align:center;padding:0.5rem;background:var(--card-border);border-radius:6px;">
                <div style="font-size:1.1rem;font-weight:700;color:var(--yellow);">${data.max_ms ?? '—'} ms</div>
                <div style="font-size:0.7rem;color:var(--text-dim);">MAX</div>
            </div>
            <div style="text-align:center;padding:0.5rem;background:var(--card-border);border-radius:6px;">
                <div style="font-size:1.1rem;font-weight:700;color:${lossColor};">${data.loss_pct}%</div>
                <div style="font-size:0.7rem;color:var(--text-dim);">LOSS</div>
            </div>
        </div>
        <div style="font-size:0.75rem;color:var(--text-dim);margin-bottom:0.5rem;">
            Sent: ${data.sent}  ·  Received: ${data.received}  ·  Lost: ${data.lost}
        </div>
        <div style="font-family:monospace;font-size:0.82rem;">${rows}</div>`;
}

function toggleAllGroups() {
    const allGroups = [...new Set(state.nodes.map(n => n.group || 'Ungrouped'))];
    const open = document.getElementById('collapseAllBtn').textContent.includes('Open');
    filterChoice.clear();
    if (filtering() && !open) allGroups.forEach(g => filterChoice.add(g));
    // Folding everything goes back to the normal view, so a server that is down stays visible
    if (!filtering()) { groupChoice.clear(); if (open) allGroups.forEach(g => groupChoice.set(g, 'open')); }
    renderGroups();
}

function copyToClipboard(text, btn) {
    navigator.clipboard.writeText(text).then(() => {
        const orig = btn.textContent;
        btn.textContent = '✅';
        btn.style.color = 'var(--green)';
        setTimeout(() => { btn.textContent = orig; btn.style.color = ''; }, 1500);
    }).catch(() => toast('❌ Copy failed', 'error'));
}

// ─── Actions ─────────────────────────────────────────────────────────────
async function showPortScan(ip) {
    openModal('🔍 Port Scan — ' + ip, '<div id="portResults" style="text-align:center;padding:2rem;">Scanning ports...</div>', []);
    const data = await api('/api/port-scan', { method: 'POST', body: JSON.stringify({ host: ip }) });
    const open = data.results.filter(r => r.open);
    const closed = data.results.filter(r => !r.open);
    document.getElementById('portResults').innerHTML = `
        <div style="margin-bottom:0.5rem;font-size:0.85rem;color:var(--green);">✅ ${open.length} open ports</div>
        <div class="port-results">
            ${open.map(r => `<div class="port-row port-open">✅ <b>${r.port}</b> — ${r.name}</div>`).join('')}
            ${closed.map(r => `<div class="port-row port-closed">❌ ${r.port} — ${r.name}</div>`).join('')}
        </div>`;
}

async function showSystemInfo(ip) {
    openModal('📊 System Info — ' + ip, '<div id="sysInfoContent" style="text-align:center;padding:2rem;">Querying system...</div>', []);
    const data = await api('/api/system-info', { method: 'POST', body: JSON.stringify({ ip }) });
    if (data.error) {
        document.getElementById('sysInfoContent').innerHTML = `<div style="color:var(--red);">⚠️ ${escHtml(data.error)}</div><div style="color:var(--text-dim);font-size:0.8rem;margin-top:0.5rem;">${escHtml(data.details?.error || '')}</div>`;
        return;
    }
    let html = `<div style="font-size:0.8rem;color:var(--text-dim);margin-bottom:1rem;">Type: ${data.type || 'Unknown'}</div>`;
    if (data.cpu_pct !== undefined) {
        const cpuColor = data.cpu_pct < 70 ? 'var(--green)' : (data.cpu_pct < 90 ? 'var(--yellow)' : 'var(--red)');
        html += `<div class="form-row"><label>CPU</label><div style="color:${cpuColor};font-size:1.1rem;font-weight:600;">${data.cpu_pct}%</div></div>`;
    }
    if (data.ram_pct !== undefined) {
        const ramColor = data.ram_pct < 70 ? 'var(--green)' : (data.ram_pct < 90 ? 'var(--yellow)' : 'var(--red)');
        html += `<div class="form-row"><label>RAM</label><div style="color:${ramColor};font-size:1.1rem;font-weight:600;">${data.ram_pct}% — ${data.ram_used_gb||'?'}GB / ${data.ram_total_gb||'?'}GB</div></div>`;
    }
    if (data.volumes && data.volumes.length) {
        html += '<div class="form-row"><label>Storage Volumes</label></div>';
        data.volumes.forEach(v => {
            const color = v.used_pct < 70 ? 'var(--green)' : (v.used_pct < 85 ? 'var(--yellow)' : 'var(--red)');
            html += `<div style="margin-bottom:0.5rem;">
                <div style="font-size:0.8rem;margin-bottom:0.2rem;">${escHtml(v.label)} — ${v.free_gb}GB free / ${v.total_gb}GB</div>
                <div style="background:#1e293b;border-radius:4px;overflow:hidden;height:20px;">
                    <div style="background:${color};height:100%;width:${v.used_pct}%;display:flex;align-items:center;justify-content:center;font-size:0.7rem;font-weight:600;">${v.used_pct}%</div>
                </div>
            </div>`;
        });
    }
    if (data.disks && data.disks.length) {
        html += '<div class="form-row"><label>Physical Disks</label></div>';
        data.disks.forEach(d => {
            const statusColor = d.status === 'normal' ? 'var(--green)' : 'var(--yellow)';
            html += `<div style="font-size:0.8rem;padding:0.2rem 0;">${escHtml(d.name)} — ${escHtml(d.model)} (${d.size_gb}GB) — <span style="color:${statusColor}">${d.status}</span> ${d.temp !== 'N/A' ? '🌡️'+d.temp+'°C' : ''}</div>`;
        });
    }
    if (data.type === 'windows') {
        html += `<div style="font-size:0.8rem;color:var(--text-dim);">${escHtml(data.hostname)} · ${escHtml(data.os)} · up ${escHtml(data.uptime_str)}</div>`;
    }
    // Plex
    if (data.type === 'plex') {
        html += `<div class="form-row"><label>Active Streams</label><div style="color:var(--green);font-size:1.1rem;font-weight:600;">${data.streams ?? 0}</div></div>`;
        if (data.movies !== undefined) html += `<div class="form-row"><label>Movies</label><div>${data.movies.toLocaleString()}</div></div>`;
        if (data.tv_shows !== undefined) html += `<div class="form-row"><label>TV Shows</label><div>${data.tv_shows.toLocaleString()}</div></div>`;
        if (data.music_artists !== undefined) html += `<div class="form-row"><label>Music Artists</label><div>${data.music_artists.toLocaleString()}</div></div>`;
    }
    // Sonarr
    if (data.type === 'sonarr') {
        html += `<div class="form-row"><label>Series</label><div>${data.series_count ?? 0} total, ${data.monitored ?? 0} monitored</div></div>`;
        html += `<div class="form-row"><label>Queue</label><div>${data.queue_count ?? 0} items</div></div>`;
    }
    // Radarr
    if (data.type === 'radarr') {
        html += `<div class="form-row"><label>Movies</label><div>${(data.movie_count ?? 0).toLocaleString()} total — ${data.downloaded ?? 0} downloaded</div></div>`;
        html += `<div class="form-row"><label>Monitored</label><div>${data.monitored ?? 0}</div></div>`;
        html += `<div class="form-row"><label>Queue</label><div>${data.queue_count ?? 0} items</div></div>`;
    }
    // Lidarr
    if (data.type === 'lidarr') {
        html += `<div class="form-row"><label>Artists</label><div>${data.artist_count ?? 0}</div></div>`;
        html += `<div class="form-row"><label>Queue</label><div>${data.queue_count ?? 0} items</div></div>`;
    }
    // SABnzbd
    if (data.type === 'sabnzbd') {
        const statusColor = data.status === 'Downloading' ? 'var(--green)' : 'var(--text-dim)';
        html += `<div class="form-row"><label>Status</label><div style="color:${statusColor};font-weight:600;">${escHtml(data.status ?? 'Unknown')}</div></div>`;
        html += `<div class="form-row"><label>Speed</label><div>${escHtml(data.speed ?? '0')} B/s</div></div>`;
        html += `<div class="form-row"><label>Queue</label><div>${data.queue_count ?? 0} items — ${data.queue_mb ?? 0} MB remaining</div></div>`;
        if (data.eta && data.eta !== 'N/A') html += `<div class="form-row"><label>ETA</label><div>${escHtml(data.eta)}</div></div>`;
    }
    // Immich
    if (data.type === 'immich') {
        html += `<div class="form-row"><label>Photos</label><div>${(data.photos ?? 0).toLocaleString()}</div></div>`;
        html += `<div class="form-row"><label>Videos</label><div>${(data.videos ?? 0).toLocaleString()}</div></div>`;
        html += `<div class="form-row"><label>Storage Used</label><div>${data.usage_gb ?? 0} GB</div></div>`;
    }
    // ── NOC Agent (Windows / Linux PC) ──────────────────────────────────────
    if (data.type === 'noc-agent') {
        html = '';   // reset and build from scratch for the agent

        // Header strip
        const upColor = !data.cpu_pct ? '#94a3b8'
            : data.cpu_pct < 60 ? 'var(--green)' : data.cpu_pct < 85 ? 'var(--yellow)' : 'var(--red)';
        html += `<div style="display:flex;gap:0.75rem;flex-wrap:wrap;margin-bottom:1rem;">
            ${_agentStat(data.cpu_pct?.toFixed(1)+'%','CPU', data.cpu_pct)}
            ${_agentStat(data.ram_pct?.toFixed(1)+'%','RAM', data.ram_pct)}
            ${_agentStat(data.uptime_str||'?','UPTIME', 0)}
            ${_agentStat(data.proc_count||'?','PROCS', 0)}
        </div>`;

        // CPU detail
        html += _agentSection('CPU');
        html += `<div class="form-row"><label>Processor</label><div>${escHtml(data.cpu_name||'?')}</div></div>`;
        html += `<div class="form-row"><label>Cores</label><div>${data.cpu_cores_phys||'?'} physical / ${data.cpu_cores_logi||'?'} logical</div></div>`;
        if (data.cpu_freq_mhz) html += `<div class="form-row"><label>Frequency</label><div>${data.cpu_freq_mhz.toLocaleString()} MHz  (max ${(data.cpu_freq_max||0).toLocaleString()} MHz)</div></div>`;
        html += _agentBar('Overall Usage', data.cpu_pct||0);
        if (data.cpu_temps && data.cpu_temps.length) {
            data.cpu_temps.forEach(t => {
                const c = t.cur < 60 ? 'var(--green)' : t.cur < 80 ? 'var(--yellow)' : 'var(--red)';
                html += `<div class="form-row"><label>${escHtml(t.label)}</label><div style="color:${c}">${t.cur}°C <span style="color:var(--text-dim)">(max ${t.high}°C)</span></div></div>`;
            });
        }

        // RAM
        html += _agentSection('Memory');
        html += _agentBar('RAM Used', data.ram_pct||0, `${data.ram_used_gb||'?'} GB / ${data.ram_total_gb||'?'} GB`);
        html += `<div class="form-row"><label>Available</label><div style="color:var(--green)">${data.ram_free_gb||'?'} GB</div></div>`;
        if ((data.ram_cached_gb||0) > 0)
            html += `<div class="form-row"><label>Cached</label><div>${data.ram_cached_gb} GB</div></div>`;
        if ((data.swap_total_gb||0) > 0)
            html += _agentBar('Swap Used', data.swap_pct||0, `${data.swap_used_gb||'?'} GB / ${data.swap_total_gb||'?'} GB`);

        // Disks
        if (data.volumes && data.volumes.length) {
            html += _agentSection('Storage');
            data.volumes.forEach(v => {
                html += _agentBar(`${escHtml(v.label)} (${escHtml(v.fstype||'')})`,
                    v.used_pct, `${v.used_gb} GB used &nbsp;/&nbsp; ${v.total_gb} GB total &nbsp;·&nbsp; ${v.free_gb} GB free`);
            });
            if (data.disk_read_gb !== undefined)
                html += `<div class="form-row"><label>I/O since boot</label><div>Read ${data.disk_read_gb} GB &nbsp;·&nbsp; Written ${data.disk_write_gb} GB</div></div>`;
        }

        // Network
        if (data.net_ifaces && data.net_ifaces.length) {
            html += _agentSection('Network');
            data.net_ifaces.forEach(i => {
                html += `<div class="form-row"><label>${escHtml(i.name)}</label><div style="font-family:monospace;">${escHtml(i.ipv4)} <span style="color:var(--text-dim)">${i.mask ? '/ '+escHtml(i.mask) : ''}</span></div></div>`;
            });
            if (data.net_sent_gb !== undefined)
                html += `<div class="form-row"><label>Traffic since boot</label><div>Sent ${data.net_sent_gb} GB &nbsp;·&nbsp; Recv ${data.net_recv_gb} GB</div></div>`;
        }

        // Battery
        if (data.battery_pct !== undefined) {
            html += _agentSection('Battery');
            const bc = data.battery_pct > 40 ? 'var(--green)' : data.battery_pct > 20 ? 'var(--yellow)' : 'var(--red)';
            html += _agentBar('Charge', data.battery_pct, data.battery_plugged ? 'Charging' : 'On battery');
            if (!data.battery_plugged && data.battery_secs > 0) {
                const bh = Math.floor(data.battery_secs/3600), bm = Math.floor((data.battery_secs%3600)/60);
                html += `<div class="form-row"><label>Time remaining</label><div style="color:${bc}">${bh}h ${bm}m</div></div>`;
            }
        }

        // System
        html += _agentSection('System');
        html += `<div class="form-row"><label>Hostname</label><div>${escHtml(data.hostname||'?')}</div></div>`;
        html += `<div class="form-row"><label>OS</label><div>${escHtml(data.os||'?')}</div></div>`;
        html += `<div class="form-row"><label>Architecture</label><div>${escHtml(data.arch||'?')}</div></div>`;
        html += `<div class="form-row"><label>Uptime</label><div style="color:var(--green)">${escHtml(data.uptime_str||'?')}</div></div>`;
        html += `<div class="form-row"><label>Boot time</label><div>${escHtml(data.boot_time||'?')}</div></div>`;
        html += `<div class="form-row"><label>Users logged in</label><div>${data.users||0}</div></div>`;
        if (data.load_avg)
            html += `<div class="form-row"><label>Load avg (Linux)</label><div>${data.load_avg.map(v=>v.toFixed(2)).join(' / ')}</div></div>`;

        // Processes table
        if (data.processes && data.processes.length) {
            html += _agentSection(`Top Processes  (${data.proc_count||'?'} total)`);
            html += `<table style="width:100%;border-collapse:collapse;font-size:0.78rem;font-family:monospace;">
                <thead><tr style="background:var(--card-border);color:var(--text);">
                    <th style="padding:0.4rem 0.6rem;text-align:right;">PID</th>
                    <th style="padding:0.4rem 0.6rem;text-align:left;">Process</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">CPU%</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">MEM%</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">RAM</th>
                    <th style="padding:0.4rem 0.6rem;text-align:left;">User</th>
                </tr></thead><tbody>`;
            data.processes.forEach((p, i) => {
                const bg = i % 2 === 0 ? 'var(--card-bg)' : '#0d1629';
                const cpuC = p.cpu_pct > 50 ? 'var(--red)' : p.cpu_pct > 20 ? 'var(--yellow)' : 'var(--text)';
                html += `<tr style="background:${bg};">
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:var(--text-dim);">${p.pid}</td>
                    <td style="padding:0.3rem 0.6rem;">${escHtml(p.name)}</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:${cpuC};font-weight:600;">${p.cpu_pct}%</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:var(--text-dim);">${p.mem_pct}%</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:var(--text-dim);">${p.mem_mb} MB</td>
                    <td style="padding:0.3rem 0.6rem;color:var(--text-dim);">${escHtml(p.user||'')}</td>
                </tr>`;
            });
            html += `</tbody></table>`;
        }
    }

    // ── Glances (nicolargo/glances agent) ───────────────────────────────────
    if (data.type === 'glances') {
        html = '';   // reset and build from scratch, same as noc-agent above

        html += `<div style="display:flex;gap:0.75rem;flex-wrap:wrap;margin-bottom:1rem;">
            ${_agentStat(data.cpu_pct?.toFixed(1)+'%','CPU', data.cpu_pct)}
            ${_agentStat(data.ram_pct?.toFixed(1)+'%','RAM', data.ram_pct)}
            ${_agentStat(data.uptime_str||'?','UPTIME', 0)}
            ${_agentStat((data.containers?.length ?? 0),'CONTAINERS', 0)}
        </div>`;

        // CPU
        html += _agentSection('CPU');
        html += `<div class="form-row"><label>Cores</label><div>${data.cpu_cores||'?'}</div></div>`;
        html += _agentBar('Overall Usage', data.cpu_pct||0);
        if (data.load_avg) {
            html += `<div class="form-row"><label>Load avg (1/5/15m)</label><div>${data.load_avg.map(v=>(v??0).toFixed(2)).join(' / ')}</div></div>`;
        }

        // Memory
        html += _agentSection('Memory');
        html += _agentBar('RAM Used', data.ram_pct||0, `${data.ram_used_gb??'?'} GB / ${data.ram_total_gb??'?'} GB`);

        // Storage
        if (data.volumes && data.volumes.length) {
            html += _agentSection('Storage');
            data.volumes.forEach(v => {
                html += _agentBar(`${escHtml(v.label)} (${escHtml(v.fstype||'')})`,
                    v.used_pct, `${v.used_gb} GB used &nbsp;/&nbsp; ${v.total_gb} GB total &nbsp;·&nbsp; ${v.free_gb} GB free`);
            });
        }

        // Physical Disks — on RAID/SHR NASes (Synology etc.) the Storage
        // section above only shows one pooled volume no matter how many
        // bays are populated, so list the raw drives Glances can see too.
        if (data.physical_disks && data.physical_disks.length) {
            html += _agentSection(`Physical Disks (${data.physical_disks.length})`);
            html += `<div style="display:flex;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.5rem;">
                ${data.physical_disks.map(pd => `
                    <div style="flex:1;min-width:140px;background:var(--card-border);border-radius:8px;padding:0.5rem 0.7rem;">
                        <div style="font-family:monospace;font-weight:700;font-size:0.85rem;">/dev/${escHtml(pd.name)}</div>
                        <div style="font-size:0.7rem;color:var(--text-dim);">↓ ${_fmtBps(pd.read_bps)} &nbsp;↑ ${_fmtBps(pd.write_bps)}</div>
                        <div style="font-size:0.65rem;color:var(--text-dim);">${pd.read_gb} GB read · ${pd.write_gb} GB written (lifetime)</div>
                    </div>`).join('')}
            </div>`;
        }

        // Network
        if (data.net_ifaces && data.net_ifaces.length) {
            html += _agentSection('Network');
            data.net_ifaces.forEach(i => {
                html += `<div class="form-row"><label>${escHtml(i.name)}</label><div style="font-family:monospace;">↓ ${_fmtBps(i.rx_bps)} &nbsp;·&nbsp; ↑ ${_fmtBps(i.tx_bps)}</div></div>`;
            });
        }

        // Containers
        if (data.containers && data.containers.length) {
            html += _agentSection(`Containers  (${data.containers_running}/${data.containers.length} running)`);
            html += `<table style="width:100%;border-collapse:collapse;font-size:0.78rem;font-family:monospace;">
                <thead><tr style="background:var(--card-border);color:var(--text);">
                    <th style="padding:0.4rem 0.6rem;text-align:left;">Name</th>
                    <th style="padding:0.4rem 0.6rem;text-align:left;">Image</th>
                    <th style="padding:0.4rem 0.6rem;text-align:left;">Status</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">CPU%</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">RAM</th>
                </tr></thead><tbody>`;
            data.containers.forEach((c, i) => {
                const bg = i % 2 === 0 ? 'var(--card-bg)' : '#0d1629';
                const statusColor = (c.status === 'running' || c.status === 'healthy' || c.status === 'starting') ? 'var(--green)' : 'var(--text-dim)';
                html += `<tr style="background:${bg};">
                    <td style="padding:0.3rem 0.6rem;">${escHtml(c.name)}</td>
                    <td style="padding:0.3rem 0.6rem;color:var(--text-dim);">${escHtml(c.image)}</td>
                    <td style="padding:0.3rem 0.6rem;color:${statusColor};">${escHtml(c.status)}</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;">${c.cpu_pct}%</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:var(--text-dim);">${c.mem_mb} MB</td>
                </tr>`;
            });
            html += `</tbody></table>`;
        }

        // System
        html += _agentSection('System');
        html += `<div class="form-row"><label>Hostname</label><div>${escHtml(data.hostname||'?')}</div></div>`;
        html += `<div class="form-row"><label>OS</label><div>${escHtml(data.os_name||'?')}</div></div>`;
        html += `<div class="form-row"><label>Uptime</label><div style="color:var(--green)">${escHtml(data.uptime_str||'?')}</div></div>`;
        html += `<div class="form-row"><label>Processes</label><div>${data.proc_count??'?'}</div></div>`;

        // Top processes
        if (data.top_processes && data.top_processes.length) {
            html += _agentSection('Top Processes');
            html += `<table style="width:100%;border-collapse:collapse;font-size:0.78rem;font-family:monospace;">
                <thead><tr style="background:var(--card-border);color:var(--text);">
                    <th style="padding:0.4rem 0.6rem;text-align:right;">PID</th>
                    <th style="padding:0.4rem 0.6rem;text-align:left;">Process</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">CPU%</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">MEM%</th>
                    <th style="padding:0.4rem 0.6rem;text-align:right;">RAM</th>
                    <th style="padding:0.4rem 0.6rem;text-align:left;">User</th>
                </tr></thead><tbody>`;
            data.top_processes.forEach((p, i) => {
                const bg = i % 2 === 0 ? 'var(--card-bg)' : '#0d1629';
                const cpuC = p.cpu_pct > 50 ? 'var(--red)' : p.cpu_pct > 20 ? 'var(--yellow)' : 'var(--text)';
                html += `<tr style="background:${bg};">
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:var(--text-dim);">${p.pid}</td>
                    <td style="padding:0.3rem 0.6rem;">${escHtml(p.name)}</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:${cpuC};font-weight:600;">${p.cpu_pct}%</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:var(--text-dim);">${p.mem_pct}%</td>
                    <td style="padding:0.3rem 0.6rem;text-align:right;color:var(--text-dim);">${p.mem_mb} MB</td>
                    <td style="padding:0.3rem 0.6rem;color:var(--text-dim);">${escHtml(p.user||'')}</td>
                </tr>`;
            });
            html += `</tbody></table>`;
        }
    }

    document.getElementById('sysInfoContent').innerHTML = html;
}

// ── Agent display helpers ─────────────────────────────────────────────────
function _agentStat(val, lbl, pct) {
    const c = pct <= 0 ? 'var(--accent)' : pct < 60 ? 'var(--green)' : pct < 85 ? 'var(--yellow)' : 'var(--red)';
    return `<div style="flex:1;min-width:90px;text-align:center;padding:0.6rem 0.4rem;
                background:var(--card-border);border-radius:8px;">
        <div style="font-size:1.15rem;font-weight:700;color:${c};">${escHtml(String(val??'?'))}</div>
        <div style="font-size:0.65rem;color:var(--text-dim);letter-spacing:0.05em;">${lbl}</div>
    </div>`;
}
function _agentSection(title) {
    return `<div style="margin:0.9rem 0 0.35rem;display:flex;align-items:center;gap:0.6rem;">
        <span style="color:var(--accent);font-weight:700;font-size:0.9rem;">${title}</span>
        <span style="flex:1;height:1px;background:var(--card-border);"></span>
    </div>`;
}
function _agentBar(label, pct, detail) {
    const c = pct < 60 ? 'var(--green)' : pct < 85 ? 'var(--yellow)' : 'var(--red)';
    return `<div style="margin-bottom:0.5rem;">
        <div style="display:flex;justify-content:space-between;font-size:0.75rem;margin-bottom:0.2rem;">
            <span style="color:var(--text);">${label}</span>
            <span style="color:var(--text-dim);">${detail||''}</span>
        </div>
        <div style="background:var(--card-border);border-radius:4px;height:18px;overflow:hidden;position:relative;">
            <div style="background:${c};width:${Math.min(pct,100)}%;height:100%;"></div>
            <span style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
                         font-size:0.7rem;font-weight:700;color:#fff;">${pct.toFixed(1)}%</span>
        </div>
    </div>`;
}

function _fmtBps(bytesPerSec) {
    const b = bytesPerSec || 0;
    if (b < 1024) return b.toFixed(0) + ' B/s';
    if (b < 1024 ** 2) return (b / 1024).toFixed(1) + ' KB/s';
    return (b / 1024 ** 2).toFixed(1) + ' MB/s';
}

// ── Click-to-expand Glances Detail row (System/Storage/Containers/Network) ──
// Rendered synchronously as part of renderMiniCard()'s own template string,
// straight from the glances_info the /api/status poll already carries — no
// fetch on click needed, it's already there. Only its visibility toggles;
// expandedHosts tracks which cards are open so that state survives the 30s
// auto-refresh (which otherwise fully replaces the grid's innerHTML).
function toggleCardExpand(ip) {
    const wasOpen = expandedHosts.has(ip);
    if (wasOpen) expandedHosts.delete(ip); else expandedHosts.add(ip);

    const row = document.getElementById(`detailRow-${ip}`);
    if (row) row.style.display = wasOpen ? 'none' : (row.dataset.showDisplay || 'grid');

    // Flip the chevron next to the name without waiting for the next poll.
    const card = document.querySelector(`.mini-card[data-ip="${CSS.escape(ip)}"]`);
    const chevron = card ? card.querySelector('.mini-chevron') : null;
    if (chevron) {
        chevron.textContent = wasOpen ? '▼' : '▲';
    }
}

function _detailCard(title, inner) {
    return `<div style="background:var(--card-bg);border:1px solid var(--card-border);border-radius:10px;
                padding:0.85rem 1rem;">
        <div style="font-size:0.75rem;font-weight:700;color:var(--accent);letter-spacing:0.06em;
                     text-transform:uppercase;margin-bottom:0.6rem;">${escHtml(title)}</div>
        ${inner}
    </div>`;
}

function _glancesDetailRow(ip, data, shareUsage) {
    if (!data) return '';
    const isOpen = expandedHosts.has(ip);
    if (data.error) {
        return `<div id="detailRow-${escAttr(ip)}" data-show-display="block" style="grid-column:1/-1;display:${isOpen ? 'block' : 'none'};color:var(--red);font-size:0.8rem;padding:0.3rem 0.2rem 0.6rem;">⚠️ ${escHtml(data.error)}</div>`;
    }

    // System card
    const sysInner = `
        ${_agentBar('CPU', data.cpu_pct || 0)}
        ${_agentBar('RAM', data.ram_pct || 0, `${data.ram_used_gb ?? '?'} / ${data.ram_total_gb ?? '?'} GB`)}
        <div style="font-size:0.72rem;color:var(--text-dim);margin-top:0.3rem;">
            Up ${escHtml(data.uptime_str || '?')} &nbsp;·&nbsp; ${data.cpu_cores || '?'} cores
            ${data.load_avg ? `&nbsp;·&nbsp; load ${data.load_avg.map(v => (v ?? 0).toFixed(2)).join('/')}` : ''}
        </div>`;

    // Storage card (volumes + physical disks together, compact)
    let storeInner = '';
    (data.volumes || []).forEach(v => {
        storeInner += _agentBar(escHtml(v.label), v.used_pct, `${v.free_gb} GB free`);
    });
    if (shareUsage && shareUsage.shares && shareUsage.shares.length) {
        // Real per-share usage (SSH+du, background-refreshed) — preferred
        // over the raw physical-disk list when it's available for this host.
        // Rendered as a bar, same as the volume above, scaled against the
        // pool's total capacity so it's the same 0-100% axis and directly
        // comparable to it.
        const poolTotalGb = (data.volumes && data.volumes[0] && data.volumes[0].total_gb) || 0;
        const fmtGb = g => g >= 1000 ? (g/1000).toFixed(2)+' TB' : g.toFixed(g < 1 ? 3 : 1)+' GB';
        storeInner += `<div style="font-size:0.66rem;color:var(--text-dim);text-transform:uppercase;
                letter-spacing:0.04em;margin:0.5rem 0 0.3rem;">
            ${shareUsage.shares.length} Share${shareUsage.shares.length > 1 ? 's' : ''}
            <span style="text-transform:none;letter-spacing:normal;">— updated ${escHtml(shareUsage.updated || '?')}</span>
        </div>` + shareUsage.shares.map(s => {
            const pct = poolTotalGb > 0 ? (s.gb / poolTotalGb) * 100 : 0;
            return _agentBar(escHtml(s.name), pct, fmtGb(s.gb));
        }).join('');
        if (shareUsage.error) {
            storeInner += `<div style="font-size:0.62rem;color:var(--yellow);margin-top:0.3rem;">
                ⚠️ Last scan failed (${escHtml(shareUsage.error)}) — showing previous results.
            </div>`;
        }
    } else if (data.synology_disks && data.synology_disks.length) {
        // DSM's own Storage API — real model/size/temperature/health per
        // physical disk, far richer than anything Glances' diskio can give.
        storeInner += `<div style="font-size:0.66rem;color:var(--text-dim);text-transform:uppercase;
                letter-spacing:0.04em;margin:0.5rem 0 0.3rem;">
            ${data.synology_disks.length} Physical Disk${data.synology_disks.length > 1 ? 's' : ''}
        </div>` + data.synology_disks.map(d => {
            const ok = (d.status || '').toLowerCase() === 'normal';
            const dot = ok ? 'var(--green)' : 'var(--red)';
            const tempColor = d.temp !== 'N/A' && d.temp > 50 ? 'var(--red)' : d.temp !== 'N/A' && d.temp > 40 ? 'var(--yellow)' : 'var(--text-dim)';
            return `<div style="padding:0.2rem 0;font-size:0.72rem;">
                <div style="display:flex;align-items:center;gap:0.4rem;">
                    <span style="width:7px;height:7px;border-radius:2px;background:${dot};flex-shrink:0;"></span>
                    <span style="font-weight:600;">${escHtml(d.name)}</span>
                    <span style="color:var(--text-dim);margin-left:auto;white-space:nowrap;">
                        ${d.size_gb >= 1000 ? (d.size_gb/1000).toFixed(1)+' TB' : d.size_gb.toFixed(0)+' GB'}
                        ${d.temp !== 'N/A' ? ` &nbsp;·&nbsp; <span style="color:${tempColor};">${d.temp}°C</span>` : ''}
                    </span>
                </div>
                <div style="font-size:0.65rem;color:var(--text-dim);margin-left:1rem;">${escHtml(d.model)} — ${escHtml(d.status)}</div>
            </div>`;
        }).join('') +
            `<div style="font-size:0.62rem;color:var(--text-dim);margin-top:0.35rem;font-style:italic;">
                From DSM's Storage Manager — usage % isn't tracked per physical disk, only per volume (above).
             </div>`;
    } else if (data.physical_disks && data.physical_disks.length) {
        storeInner += `<div style="font-size:0.66rem;color:var(--text-dim);text-transform:uppercase;
                letter-spacing:0.04em;margin:0.5rem 0 0.3rem;">
            ${data.physical_disks.length} Physical Disk${data.physical_disks.length > 1 ? 's' : ''}
        </div>` + data.physical_disks.map(d => `
            <div style="display:flex;align-items:center;gap:0.4rem;padding:0.15rem 0;font-size:0.72rem;">
                <span style="width:7px;height:7px;border-radius:2px;background:var(--accent);flex-shrink:0;"></span>
                <span style="font-family:monospace;font-weight:600;">/dev/${escHtml(d.name)}</span>
                ${d.size_gb ? `<span style="color:var(--text-dim);">${d.size_gb >= 1000 ? (d.size_gb/1000).toFixed(1)+' TB' : d.size_gb.toFixed(0)+' GB'}</span>` : ''}
                <span style="color:var(--text-dim);margin-left:auto;white-space:nowrap;">↓${_fmtBps(d.read_bps)} &nbsp;↑${_fmtBps(d.write_bps)}</span>
            </div>`).join('') +
            `<div style="font-size:0.62rem;color:var(--text-dim);margin-top:0.35rem;font-style:italic;">
                Capacity shown per drive; usage % is only available at the array/volume level (above), not per physical disk.
             </div>`;
    }
    if (!storeInner) storeInner = '<div style="font-size:0.75rem;color:var(--text-dim);">No storage data</div>';

    // Containers card
    let contInner;
    if (data.containers && data.containers.length) {
        const shown = data.containers.slice(0, 6);
        contInner = `<div style="font-size:0.85rem;font-weight:700;margin-bottom:0.4rem;">
            ${data.containers_running} / ${data.containers.length} running</div>` +
            shown.map(c => {
                const dot = (c.status === 'running' || c.status === 'healthy' || c.status === 'starting') ? 'var(--green)' : 'var(--text-dim)';
                return `<div style="display:flex;align-items:center;gap:0.4rem;font-size:0.72rem;padding:0.12rem 0;">
                    <span style="width:7px;height:7px;border-radius:50%;background:${dot};flex-shrink:0;"></span>
                    <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(c.name)}</span>
                    <span style="color:var(--text-dim);">${c.cpu_pct}%</span>
                </div>`;
            }).join('') +
            (data.containers.length > 6 ? `<div style="font-size:0.68rem;color:var(--text-dim);margin-top:0.2rem;">+${data.containers.length - 6} more</div>` : '');
    } else {
        contInner = '<div style="font-size:0.75rem;color:var(--text-dim);">No containers</div>';
    }

    // Network card
    let netInner = `<div style="font-size:0.85rem;">↓ ${_fmtBps(data.net_rx_bps)} &nbsp;&nbsp; ↑ ${_fmtBps(data.net_tx_bps)}</div>`;
    if (data.net_ifaces && data.net_ifaces.length) {
        netInner += data.net_ifaces.slice(0, 4).map(i =>
            `<div style="font-size:0.7rem;color:var(--text-dim);margin-top:0.25rem;">${escHtml(i.name)}: ↓${_fmtBps(i.rx_bps)} ↑${_fmtBps(i.tx_bps)}</div>`
        ).join('');
    }

    return `<div id="detailRow-${escAttr(ip)}" data-show-display="grid" style="grid-column:1/-1;display:${isOpen ? 'grid' : 'none'};grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0.75rem;padding:0.3rem 0 0.85rem;">
        ${_detailCard('System', sysInner)}
        ${_detailCard('Storage', storeInner)}
        ${_detailCard('Containers', contInner)}
        ${_detailCard('Network', netInner)}
    </div>`;
}

async function toggleMaintenance(ip) {
    const n = (state.nodes || []).find(x => x.ip === ip);
    const name = n ? n.name : ip;
    if (n && n.in_maintenance) {
        await api('/api/maintenance', { method: 'POST', body: JSON.stringify({ ip, action: 'exit' }) });
        toast(`✅ Maintenance OFF for ${name}`, 'success');
        fetchStatus();
        return;
    }
    pickMaintenance(name, async (duration, note) => {
        await api('/api/maintenance', { method: 'POST', body: JSON.stringify({ ip, action: 'enter', duration, note }) });
        toast(`🔧 Maintenance ON for ${name}`, 'success');
        fetchStatus();
    });
}

// ─── Maintenance: picker, wording, header reminder ─────────────────────────
const MAINT_CHOICES = [[0, 'Until I turn it off'], [30, '30 minutes'], [60, '1 hour'], [240, '4 hours'],
                       [1440, '24 hours'], [10080, '1 week']];

function pickMaintenance(what, onPick) {
    const opts = MAINT_CHOICES.map(([m, label], i) =>
        `<label class="maint-choice"><input type="radio" name="maintDur" value="${m}" ${i === 0 ? 'checked' : ''}> ${label}</label>`).join('');
    openModal(`🔧 Maintenance — ${escHtml(what)}`, `
        <p style="margin:0 0 0.6rem;color:var(--text-dim);font-size:0.85rem;">No alerts and not counted as down while in maintenance.
        It stays on after a restart.</p>
        <div class="maint-choices">${opts}</div>
        <div class="form-row" style="margin-top:0.8rem;"><label>Note (optional)</label>
            <input id="maintNote" maxlength="200" placeholder="e.g. replacing disks"></div>`,
        [{ text: '🔧 Turn on maintenance', onclick: () => {
            const duration = Number((document.querySelector('input[name="maintDur"]:checked') || {}).value || 0);
            const note = (document.getElementById('maintNote') || {}).value || '';
            closeModal();
            onPick(duration, note.trim());
        } }]);
}

function _fmtSpan(seconds) {
    seconds = Math.max(0, Math.round(seconds));
    const d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600), m = Math.floor(seconds % 3600 / 60);
    if (d) return `${d}d ${h}h`;
    if (h) return `${h}h ${m}m`;
    return `${Math.max(m, 1)}m`;
}
function _fmtWhen(ts) {
    const d = new Date(ts * 1000), today = new Date().toDateString() === d.toDateString();
    return (today ? '' : d.toLocaleDateString([], { month: 'short', day: 'numeric' }) + ' ')
        + d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}
function maintSummary(n) {
    const now = Date.now() / 1000;
    if (n.maint_until) return `Maintenance — ends in ${_fmtSpan(n.maint_until - now)}`;
    return 'Maintenance — until turned off' + (n.maint_since ? ` (${_fmtSpan(now - n.maint_since)} so far)` : '');
}
function maintTooltip(n) {
    return (n.maint_since ? `Since ${_fmtWhen(n.maint_since)}` : 'In maintenance')
        + (n.maint_until ? `, ends ${_fmtWhen(n.maint_until)}` : ', until someone turns it off');
}

// Header reminder: which servers are in maintenance, always in view; click shows only them
function renderMaintPill() {
    const pill = document.getElementById('maintPill');
    if (!pill) return;
    const list = (state.nodes || []).filter(n => n.in_maintenance);
    pill.style.display = list.length ? '' : 'none';
    if (!list.length) return;
    const names = list.map(n => n.name);
    document.getElementById('maintPillText').textContent =
        `${list.length} in maintenance: ` + names.slice(0, 3).join(', ') + (names.length > 3 ? ` +${names.length - 3} more` : '');
    pill.title = list.map(n => `${n.name}: ${maintTooltip(n)}${n.maint_note ? ' — ' + n.maint_note : ''}`).join('\n')
        + '\n\nClick to show only these servers';
}

async function wakeOnLan(mac) {
    const data = await api('/api/wol', { method: 'POST', body: JSON.stringify({ mac }) });
    toast(data.ok ? '⚡ WOL packet sent!' : '❌ ' + data.message, data.ok ? 'success' : 'error');
}

async function deleteServer(ip) {
    const idx = state.nodes.findIndex(n => n.ip === ip);
    const node = state.nodes[idx];
    if (!confirm(`Delete server "${node.name}"?`)) return;
    await api('/api/nodes', { method: 'DELETE', body: JSON.stringify({ index: idx }) });
    toast('🗑️ Server deleted', 'success');
    fetchStatus();
}

// ─── Add/Edit Server ─────────────────────────────────────────────────────
function showAddServer(preGroup) {
    const html = serverFormHtml({ group: preGroup || '' });
    openModal('➕ Add Server', html, [
        { text: '💾 Save', class: 'btn-success', onclick: () => saveServer() },
    ]);
}

function showEditServer(ip) {
    const idx  = state.nodes.findIndex(n => n.ip === ip);
    const node = state.nodes[idx];
    const html = serverFormHtml(node);
    openModal('✏️ Edit Server — ' + node.name, html, [
        { text: '💾 Save',      class: 'btn-success', onclick: () => saveServer(idx) },
        { text: '📋 Duplicate', class: 'btn-outline',  onclick: () => duplicateServer(ip) },
    ]);
}

function duplicateServer(ip) {
    const node = state.nodes.find(n => n.ip === ip);
    if (!node) return;
    // Clone it, clear IP and append "(Copy)" to name
    const copy = JSON.parse(JSON.stringify(node));
    copy.name = (copy.name || '') + ' (Copy)';
    copy.ip   = '';
    copy.mac  = '';
    if (copy.check) copy.check.token = '';      // every job needs its own check-in address
    closeModal();
    const html = serverFormHtml(copy);
    openModal('📋 Duplicate Server', html, [
        { text: '💾 Save as New', class: 'btn-success', onclick: () => saveServer() },
    ]);
}

function serverFormHtml(n) {
    const cred = (n.shares || [])[0] || {};
    const check = n.check || {};
    setTimeout(showCheckFields);
    return `
        <div class="form-row"><label>Group</label><input id="sf_group" value="${escAttr(n.group||'')}" placeholder="e.g. NAS &amp; Storage, Media Services, Virtualization"></div>
        <div class="form-row"><label>Description</label><input id="sf_desc" value="${escAttr(n.description||'')}" placeholder="e.g. Primary NAS · ZimaOS Management"></div>
        <div class="form-row"><label>Server Name</label><input id="sf_name" value="${escAttr(n.name||'')}"></div>
        <div class="form-row"><label>IP Address / Hostname <span id="sf_ip_hint" style="font-size:0.68rem;color:var(--text-dim)"></span></label><input id="sf_ip" value="${escAttr(n.ip||'')}"></div>
        <div class="form-row"><label>What to check</label>
            <select id="sf_check" onchange="showCheckFields()">
                <option value="">The server answers on its port (or ping)</option>
                <option value="url"${check.type === 'url' ? ' selected' : ''}>A web page works, and its certificate is valid</option>
                <option value="checkin"${check.type === 'checkin' ? ' selected' : ''}>A job checks in on time (backup, script)</option>
            </select></div>
        <div id="sf_check_url" class="sf-check" hidden>
            <div class="form-row"><label>Web page address</label><input id="sf_url" value="${escAttr(check.url||'')}" placeholder="https://example.com/"></div>
            <div class="form-row"><label>Words that must be on the page (optional)</label><input id="sf_url_text" value="${escAttr(check.text||'')}"></div>
            <div class="form-row"><label>Expected answer code (optional)</label><input id="sf_url_status" type="number" min="100" max="599" value="${check.status||''}" placeholder="any good answer (200-399)"></div>
        </div>
        <div id="sf_check_checkin" class="sf-check" hidden>
            <div class="form-row"><label>Down after this many minutes without a check-in</label><input id="sf_minutes" type="number" min="1" value="${check.minutes||1500}"></div>
            <div style="font-size:0.72rem;color:var(--text-dim);margin-bottom:0.75rem;line-height:1.5;">1500 minutes is 25 hours: right for a job that runs every night.<br>
                ${check.token ? `Let the job open this address when it is done:<br><code id="sf_checkin_link" style="color:var(--text);overflow-wrap:anywhere;user-select:all;">${escHtml(location.origin)}/checkin/${escHtml(check.token)}</code>` : 'Save first, then open Edit again to see the address the job must open.'}</div>
        </div>
        <div class="form-row sf-port"><label>Connection Type</label>
            <select id="sf_conn_type">
                ${Object.keys(CONNECTION_TYPES).map(t => `<option value="${t}" ${(n.connections||[{}])[0]?.type===t?'selected':''}>${t}</option>`).join('')}
            </select>
        </div>
        <div class="form-row sf-port"><label>Primary Port</label><input id="sf_port" type="number" value="${(n.connections||[{}])[0]?.port||''}"></div>
        <div class="form-row"><label>Management URL</label><input id="sf_manage" value="${escAttr(n.manage_url||'')}"></div>
        <div class="form-row"><label>Management Label</label><input id="sf_manage_label" value="${escAttr(n.manage_label||'Manage')}"></div>
        <div class="form-row"><label>Tags (comma separated)</label><input id="sf_tags" value="${escAttr((n.tags||[]).join(', '))}"></div>

        <div style="background:rgba(59,130,246,0.08);border:1px solid rgba(59,130,246,0.4);border-radius:8px;padding:0.75rem 1rem;margin-bottom:0.75rem;">
            <label style="display:flex;align-items:center;gap:0.6rem;cursor:pointer;margin:0;">
                <input type="checkbox" id="sf_sysmon" ${n.show_sysmon ? 'checked' : ''}
                       style="width:18px;height:18px;flex-shrink:0;accent-color:#3b82f6;cursor:pointer;">
                <span style="color:#e2e8f0;font-size:0.9rem;font-weight:600;">📊 Enable System Info button on card</span>
            </label>
            <div style="font-size:0.72rem;color:#94a3b8;margin-top:0.35rem;padding-left:1.6rem;line-height:1.5;">
                Adds a <b style="color:#e2e8f0;">📊 Info</b> button to the card footer — shows live CPU, RAM,
                disk volumes &amp; top processes. Works with Synology, ZimaOS, Plex, Sonarr, Radarr, Lidarr, SABnzbd &amp; Immich.
            </div>
        </div>

        <label style="display:flex;align-items:center;gap:0.6rem;cursor:pointer;margin-bottom:0.75rem;font-size:0.85rem;">
            <input type="checkbox" id="sf_chart_hidden" ${n.chart_hidden ? 'checked' : ''} style="width:18px;height:18px;flex-shrink:0;">
            Leave this one out of the Overview response time graph (it is still watched)
        </label>

        <label style="display:flex;align-items:center;gap:0.6rem;cursor:pointer;margin-bottom:0.75rem;font-size:0.85rem;">
            <input type="checkbox" id="sf_public" ${n.public_status ? 'checked' : ''} style="width:18px;height:18px;flex-shrink:0;">
            <span>Show on the <a href="/status" target="_blank">status page</a>, which anyone can open without a login (name and uptime only)</span>
        </label>

        <div class="form-row"><label>MAC Address (for WOL)</label><input id="sf_mac" value="${escAttr(n.mac||'')}"></div>
        <div class="form-row"><label>RustDesk ID</label>
            <input id="sf_rustdesk" value="${escAttr(n.rustdesk_id||'')}" placeholder="Peer ID (e.g. 123456789) or leave blank to use IP">
            <div style="font-size:0.68rem;color:var(--text-dim);margin-top:0.2rem;">Used by the 🖥 RustDesk button. If blank, the server IP is used.</div>
        </div>
        <div class="form-row"><label>API Key / Token</label><input id="sf_api_key" value="${escAttr(n.api_key||'')}"></div>
        <div class="form-row"><label>Brand Icon</label>
            <input id="sf_icon" value="${escAttr(n.icon||'')}" placeholder="e.g. plex, sonarr, proxmox, synology-dsm">
            <div style="font-size:0.68rem;color:var(--text-dim);margin-top:0.2rem;">
                Slug from <a href="https://github.com/walkxcode/dashboard-icons" target="_blank" style="color:var(--accent);">dashboard-icons</a>
                — leave blank for letter avatar
            </div>
        </div>
        <div class="form-row"><label>Card Accent Color</label>
            <div style="display:flex;align-items:center;gap:0.6rem;">
                <input type="color" id="sf_color" value="${n.card_color || '#3b82f6'}"
                       style="width:44px;height:32px;padding:2px;border:1px solid var(--card-border);border-radius:6px;background:var(--card-bg);cursor:pointer;">
                <span style="font-size:0.72rem;color:var(--text-dim);">Custom border &amp; glow colour for this card. Leave as-is for the default status colour.</span>
                <button type="button" onclick="document.getElementById('sf_color').value='#3b82f6'"
                        style="font-size:0.7rem;padding:0.2rem 0.5rem;background:var(--card-border);border:none;border-radius:4px;color:var(--text-dim);cursor:pointer;">Reset</button>
            </div>
        </div>
        <div class="form-row"><label>Notes</label>
            <textarea id="sf_notes" rows="3"
                      style="width:100%;padding:0.5rem 0.75rem;background:#1e293b;border:1px solid #334155;border-radius:6px;color:var(--text);font-size:0.85rem;resize:vertical;"
                      placeholder="Any notes about this server — location, purpose, contacts, quirks…">${escHtml(n.notes||'')}</textarea>
        </div>
        <hr style="border-color:var(--card-border);margin:0.5rem 0;">
        <div style="font-size:0.75rem;color:var(--text-dim);margin-bottom:0.4rem;">Login credentials (Synology DSM, ZimaOS, etc.)</div>
        <div class="form-row"><label>Username</label><input id="sf_login_user" value="${escAttr(cred.user||'')}"></div>
        <div class="form-row"><label>Password</label><input id="sf_login_pass" type="password" value="${escAttr(cred.pass||'')}"></div>
    `;
}

const CONNECTION_TYPES = {SMB:{port:445},FTP:{port:21},FTPS:{port:990},RDP:{port:3389},SSH:{port:22},Telnet:{port:23},HTTP:{port:80},HTTPS:{port:443},Plex:{port:32400},Custom:{port:0}};

function showCheckFields() {
    const type = document.getElementById('sf_check')?.value;
    if (type === undefined) return;
    document.querySelectorAll('.sf-check').forEach(el => { el.hidden = el.id !== 'sf_check_' + type; });
    document.querySelectorAll('.sf-port').forEach(el => { el.hidden = !!type; });
    document.getElementById('sf_ip_hint').textContent = type ? '(may stay empty)' : '';
}

// The "What to check" part of the form; undefined = port or ping
function readCheck(old) {
    const val = id => document.getElementById(id).value.trim();
    if (val('sf_check') === 'url') return { type: 'url', url: val('sf_url'), text: val('sf_url_text'), status: val('sf_url_status') };
    if (val('sf_check') === 'checkin') return { type: 'checkin', minutes: val('sf_minutes'), token: old?.token || '' };
}

async function saveServer(idx) {
    const loginUser = document.getElementById('sf_login_user').value.trim();
    const loginPass = document.getElementById('sf_login_pass').value;
    const existingShares = (idx !== undefined ? state.nodes[idx].shares : []) || [];
    let shares;
    if (loginUser) {
        // Replace first share entry with the form credentials; keep any others
        const rest = existingShares.slice(1);
        shares = [{ user: loginUser, pass: loginPass }, ...rest];
    } else {
        shares = existingShares;
    }
    const node = {
        group: document.getElementById('sf_group').value.trim(),
        description: document.getElementById('sf_desc').value.trim(),
        name: document.getElementById('sf_name').value,
        ip: document.getElementById('sf_ip').value,
        connections: [{ type: document.getElementById('sf_conn_type').value, port: parseInt(document.getElementById('sf_port').value) || 80 }],
        manage_url: document.getElementById('sf_manage').value,
        manage_label: document.getElementById('sf_manage_label').value,
        tags: document.getElementById('sf_tags').value.split(',').map(t => t.trim()).filter(Boolean),
        mac: document.getElementById('sf_mac').value,
        api_key: document.getElementById('sf_api_key').value.trim(),
        icon:        document.getElementById('sf_icon').value.trim(),
        show_sysmon: document.getElementById('sf_sysmon').checked,
        chart_hidden: document.getElementById('sf_chart_hidden').checked,
        check:       readCheck(idx !== undefined ? state.nodes[idx].check : null),
        public_status: document.getElementById('sf_public').checked,
        card_color:  document.getElementById('sf_color').value,
        notes:       document.getElementById('sf_notes').value.trim(),
        rustdesk_id: document.getElementById('sf_rustdesk').value.trim(),
        favorite:    idx !== undefined ? (state.nodes[idx].favorite || false) : false,
        shares,
        hosts: (idx !== undefined ? state.nodes[idx].hosts : []) || [],
    };
    try {
        if (idx !== undefined) {
            await api('/api/nodes', { method: 'PUT', body: JSON.stringify({ index: idx, node }) });
        } else {
            await api('/api/nodes', { method: 'POST', body: JSON.stringify(node) });
        }
        closeModal();
        toast('💾 Server saved!', 'success');
        fetchStatus();
    } catch (err) {
        toast('❌ Save failed: ' + err.message, 'error');
    }
}

// ─── Notifications ───────────────────────────────────────────────────────

// US carrier → SMS email gateway mapping
const SMS_CARRIER_LIST = [
    { name: 'AT&T',              gateway: 'txt.att.net' },
    { name: 'T-Mobile',          gateway: 'tmomail.net' },
    { name: 'Verizon',           gateway: 'vtext.com' },
    { name: 'Sprint',            gateway: 'messaging.sprintpcs.com' },
    { name: 'Xfinity / Comcast', gateway: 'vtext.com' },
    { name: 'US Cellular',       gateway: 'email.uscc.net' },
    { name: 'Boost Mobile',      gateway: 'sms.myboostmobile.com' },
    { name: 'Cricket',           gateway: 'sms.cricketwireless.net' },
    { name: 'Metro PCS',         gateway: 'mymetropcs.com' },
    { name: 'Google Fi',         gateway: 'msg.fi.google.com' },
    { name: 'Mint Mobile',       gateway: 'tmomail.net' },
    { name: 'Visible',           gateway: 'vtext.com' },
    { name: 'Consumer Cellular', gateway: 'mailmymobile.net' },
    { name: 'Straight Talk',     gateway: 'vtext.com' },
];

function _carrierOptions(selected) {
    return SMS_CARRIER_LIST.map(c =>
        `<option value="${escAttr(c.name)}"${c.name === selected ? ' selected' : ''}>${escHtml(c.name)}</option>`
    ).join('');
}

// Add a new SMS recipient row to the given container element
function addSmsRow(container, r) {
    r = r || {};
    const row = document.createElement('div');
    row.className = 'recip-row';
    row.innerHTML =
        `<input type="text"  class="rn-label"   placeholder="Name"         value="${escAttr(r.label||r.name||'')}">` +
        `<input type="tel"   class="rn-phone"   placeholder="4155551234"   value="${escAttr(r.phone||'')}">` +
        `<select class="rn-carrier"><option value="">-- Carrier --</option>${_carrierOptions(r.carrier||'')}</select>` +
        `<button class="recip-del" title="Remove" onclick="this.closest('.recip-row').remove()">✕</button>`;
    container.appendChild(row);
}

// Add a new email recipient row
function addEmailRow(container, email) {
    const row = document.createElement('div');
    row.className = 'recip-row-email';
    row.innerHTML =
        `<input type="email" placeholder="you@example.com" value="${escAttr(email||'')}">` +
        `<button class="recip-del" title="Remove" onclick="this.closest('.recip-row-email').remove()">✕</button>`;
    container.appendChild(row);
}

// Collect SMS recipients from the DOM rows
function _getSmsRecipients() {
    return [...document.querySelectorAll('#sms_recip_list .recip-row')].map(row => ({
        label:   row.querySelector('.rn-label').value.trim(),
        phone:   row.querySelector('.rn-phone').value.trim().replace(/\D/g, ''),
        carrier: row.querySelector('.rn-carrier').value,
    })).filter(r => r.phone && r.carrier);
}

// Collect email recipients from the DOM rows
function _getEmailRecipients() {
    return [...document.querySelectorAll('#email_recip_list .recip-row-email')]
        .map(row => row.querySelector('input').value.trim())
        .filter(Boolean);
}

async function showNotifications() {
    let cfg = {};
    try { cfg = await api('/api/sms-config'); } catch {}

    const html = `
<!-- ── Gmail / SMTP setup ── -->
<div class="notif-section">
  <div class="notif-section-title">📧 Gmail / SMTP Setup</div>
  <div class="notif-info-box">
    <div class="notif-info-title">📋 How to create a Gmail App Password</div>
    <ol class="notif-info-steps">
      <li>Sign in to your Google Account at
          <a href="https://myaccount.google.com" target="_blank">myaccount.google.com</a></li>
      <li>Click <strong>Security</strong> in the left sidebar</li>
      <li>Under "How you sign in to Google," make sure
          <strong>2-Step Verification is ON</strong>
          — App Passwords will not appear until it is enabled</li>
      <li>In the Security page search bar type <strong>App passwords</strong> or go directly to
          <a href="https://myaccount.google.com/apppasswords" target="_blank">myaccount.google.com/apppasswords</a></li>
      <li>In the name box type <code>NOC Dashboard</code>, then click <strong>Create</strong></li>
      <li>Google shows a <strong>16-character password</strong> (like <code>abcd efgh ijkl mnop</code>) —
          copy it and paste it (with or without spaces) in the App Password field below</li>
      <li>Use your full Gmail address in the Email field (e.g. <code>yourname@gmail.com</code>).
          Leave SMTP Server and Port at their defaults.</li>
    </ol>
    <div class="notif-info-warn">⚠️ Use the App Password — NOT your regular Gmail password.
    If "App passwords" doesn't appear, 2-Step Verification is not yet enabled.</div>
  </div>
  <div class="notif-grid-2">
    <div class="form-row"><label>SMTP Server</label>
      <input id="sms_smtp" value="${escAttr(cfg.smtp_server||'smtp.gmail.com')}" placeholder="smtp.gmail.com">
    </div>
    <div class="form-row"><label>Port</label>
      <input id="sms_port" type="number" value="${cfg.smtp_port||587}">
    </div>
  </div>
  <div class="notif-grid-eq">
    <div class="form-row"><label>Gmail Address</label>
      <input id="sms_user" type="email" value="${escAttr(cfg.smtp_user||'')}" placeholder="yourname@gmail.com">
    </div>
    <div class="form-row"><label>App Password</label>
      <div class="notif-pw-wrap">
        <input id="sms_pass" type="password" value="${escAttr(cfg.smtp_pass||'')}" placeholder="16-char App Password" autocomplete="new-password">
        <button class="notif-pw-eye" onclick="
            var i=document.getElementById('sms_pass');
            i.type=i.type==='password'?'text':'password';
            this.textContent=i.type==='password'?'👁':'🙈';" title="Show/hide">👁</button>
      </div>
    </div>
  </div>
</div>

<!-- ── SMS text alerts ── -->
<div class="notif-section">
  <div class="notif-section-title">📱 SMS Text Alerts</div>
  <label class="notif-toggle-row">
    <input type="checkbox" id="sms_enabled" ${cfg.enabled?'checked':''}>
    <span>Enable SMS text alerts (sends via email-to-SMS gateway)</span>
  </label>
  <div class="recip-col-hdr">
    <span>Name</span><span>Phone Number</span><span>Carrier</span><span></span>
  </div>
  <div class="recip-list" id="sms_recip_list"></div>
  <button class="add-recip-btn" onclick="addSmsRow(document.getElementById('sms_recip_list'))">+ Add Recipient</button>
</div>

<!-- ── Email alerts ── -->
<div class="notif-section">
  <div class="notif-section-title">✉️ Email Alerts</div>
  <label class="notif-toggle-row">
    <input type="checkbox" id="email_enabled" ${cfg.email_enabled?'checked':''}>
    <span>Enable email alerts (uses the same Gmail / SMTP settings above)</span>
  </label>
  <div class="recip-list" id="email_recip_list"></div>
  <button class="add-recip-btn" onclick="addEmailRow(document.getElementById('email_recip_list'))">+ Add Email Address</button>
</div>

<!-- ── ntfy ── -->
<div class="notif-section">
  <div class="notif-section-title">📲 ntfy Push Notifications</div>
  <div class="form-row"><label>ntfy Server URL</label>
    <input id="ntfy_url" placeholder="https://ntfy.sh" value="${escAttr(cfg.ntfy_url||'https://ntfy.sh')}">
  </div>
  <div class="form-row"><label>ntfy Topic</label>
    <input id="ntfy_topic" placeholder="your-topic-name" value="${escAttr(cfg.ntfy_topic||'')}">
  </div>
</div>

<!-- ── Webhooks ── -->
<div class="notif-section">
  <div class="notif-section-title">🔗 Webhook Alerts</div>
  <div class="form-row"><label>Discord Webhook URL</label>
    <input id="discord_webhook" placeholder="https://discord.com/api/webhooks/…" value="${escAttr(cfg.discord_webhook||'')}">
  </div>
  <div class="form-row"><label>Slack Webhook URL</label>
    <input id="slack_webhook" placeholder="https://hooks.slack.com/services/…" value="${escAttr(cfg.slack_webhook||'')}">
  </div>
  <div class="form-row"><label>Any other address (Home Assistant, n8n, …)</label>
    <input id="custom_webhook" placeholder="https://…" value="${escAttr(cfg.custom_webhook||'')}">
    <div style="font-size:0.72rem;color:var(--text-dim);">Gets JSON: title, message, ok (true or false) and time.</div>
  </div>
</div>

<!-- ── Telegram and Pushover ── -->
<div class="notif-section">
  <div class="notif-section-title">💬 Telegram &amp; Pushover</div>
  <div class="notif-grid-eq">
    <div class="form-row"><label>Telegram Bot Token</label>
      <input id="telegram_token" type="password" autocomplete="new-password" placeholder="from @BotFather" value="${escAttr(cfg.telegram_token||'')}">
    </div>
    <div class="form-row"><label>Telegram Chat ID</label>
      <input id="telegram_chat" value="${escAttr(cfg.telegram_chat||'')}">
    </div>
    <div class="form-row"><label>Pushover User Key</label>
      <input id="pushover_user" type="password" autocomplete="new-password" value="${escAttr(cfg.pushover_user||'')}">
    </div>
    <div class="form-row"><label>Pushover App Token</label>
      <input id="pushover_token" type="password" autocomplete="new-password" value="${escAttr(cfg.pushover_token||'')}">
    </div>
  </div>
</div>

<!-- ── Alert triggers ── -->
<div class="notif-section">
  <div class="notif-section-title">🔔 Alert Triggers</div>
  <label class="notif-toggle-row">
    <input type="checkbox" id="sms_offline" ${cfg.alert_offline!==false?'checked':''}>
    <span>Alert when a server goes <strong style="color:var(--red)">OFFLINE</strong></span>
  </label>
  <label class="notif-toggle-row">
    <input type="checkbox" id="sms_online" ${cfg.alert_online!==false?'checked':''}>
    <span>Alert when a server comes back <strong style="color:var(--green)">ONLINE</strong></span>
  </label>
  <label class="notif-toggle-row">
    <input type="checkbox" id="alert_disk" ${cfg.alert_disk!==false?'checked':''}>
    <span>Alert when a disk is <strong style="color:var(--orange)">nearly full</strong></span>
  </label>
  <label class="notif-toggle-row">
    <input type="checkbox" id="alert_load" ${cfg.alert_load!==false?'checked':''}>
    <span>Alert when a server stays <strong style="color:var(--orange)">very busy</strong> (CPU or RAM)</span>
  </label>
  <label class="notif-toggle-row">
    <input type="checkbox" id="alert_cert" ${cfg.alert_cert!==false?'checked':''}>
    <span>Alert when a web page's <strong style="color:var(--orange)">certificate ends soon</strong></span>
  </label>
  <div style="font-size:0.72rem;color:var(--text-dim);">One message when it starts and one when it is over. The limits are under Setup &gt; App Settings.</div>
  <div class="form-row" style="max-width:200px;margin-top:0.4rem;">
    <label>Cooldown between repeat alerts (minutes)</label>
    <input id="sms_cooldown" type="number" min="1" max="1440" value="${cfg.cooldown_minutes||5}">
  </div>
</div>`;

    openModal('🔔 Notifications', html, [
        { text: '💾 Save',        class: 'btn-success', onclick: saveNotifications },
        { text: '📲 Test ntfy',   class: 'btn-primary',  onclick: sendTestNtfy },
        { text: '💬 Test Telegram, Pushover, webhook', class: 'btn-primary', onclick: sendTestPush },
        { text: '📱 Test SMS',    class: 'btn-primary',  onclick: sendTestSms },
        { text: '✉️ Test Email',  class: 'btn-primary',  onclick: sendTestEmail },
    ]);

    // Populate recipient rows after modal is in the DOM
    const smsBox   = document.getElementById('sms_recip_list');
    const emailBox = document.getElementById('email_recip_list');
    (cfg.recipients || []).forEach(r => addSmsRow(smsBox, r));
    (cfg.email_recipients || []).forEach(e => addEmailRow(emailBox, e));
    // Ensure at least one empty row each
    if (!smsBox.children.length)   addSmsRow(smsBox);
    if (!emailBox.children.length) addEmailRow(emailBox);
}

async function saveNotifications() {
    const cfg = {
        enabled:          document.getElementById('sms_enabled').checked,
        smtp_server:      document.getElementById('sms_smtp').value.trim(),
        smtp_port:        parseInt(document.getElementById('sms_port').value) || 587,
        smtp_user:        document.getElementById('sms_user').value.trim(),
        smtp_pass:        document.getElementById('sms_pass').value,
        alert_offline:    document.getElementById('sms_offline').checked,
        alert_online:     document.getElementById('sms_online').checked,
        alert_disk:       document.getElementById('alert_disk').checked,
        alert_load:       document.getElementById('alert_load').checked,
        alert_cert:       document.getElementById('alert_cert').checked,
        cooldown_minutes: parseInt(document.getElementById('sms_cooldown').value) || 5,
        recipients:       _getSmsRecipients(),
        email_enabled:    document.getElementById('email_enabled').checked,
        email_recipients: _getEmailRecipients(),
        ntfy_url:         document.getElementById('ntfy_url').value.trim() || 'https://ntfy.sh',
        ntfy_topic:       document.getElementById('ntfy_topic').value.trim(),
        discord_webhook:  document.getElementById('discord_webhook').value.trim(),
        slack_webhook:    document.getElementById('slack_webhook').value.trim(),
        custom_webhook:   document.getElementById('custom_webhook').value.trim(),
        telegram_token:   document.getElementById('telegram_token').value.trim(),
        telegram_chat:    document.getElementById('telegram_chat').value.trim(),
        pushover_user:    document.getElementById('pushover_user').value.trim(),
        pushover_token:   document.getElementById('pushover_token').value.trim(),
    };
    try {
        await api('/api/sms-config', { method: 'POST', body: JSON.stringify(cfg) });
        closeModal();
        toast('💾 Notification settings saved!', 'success');
    } catch (err) {
        toast('❌ Save failed: ' + err.message, 'error');
    }
}

async function sendTestNtfy() {
    try {
        await api('/api/ntfy-test', { method: 'POST' });
        toast('📲 Test ntfy sent! Check your phone.', 'success');
    } catch (err) {
        toast('❌ ntfy test failed: ' + err.message, 'error');
    }
}

async function sendTestPush() {
    try {
        const res = await api('/api/push-test', { method: 'POST' });
        toast('💬 ' + res.message, 'success');
    } catch (err) {
        toast('❌ Test failed: ' + err.message, 'error');
    }
}

async function sendTestSms() {
    try {
        await api('/api/sms-test', { method: 'POST' });
        toast('📱 Test SMS sent! Check your phone in ~30 seconds.', 'success');
    } catch (err) {
        toast('❌ SMS test failed: ' + err.message, 'error');
    }
}

async function sendTestEmail() {
    try {
        await api('/api/email-test', { method: 'POST' });
        toast('✉️ Test email sent! Check your inbox (and spam folder).', 'success');
    } catch (err) {
        toast('❌ Email test failed: ' + err.message, 'error');
    }
}

// Keep old name as alias so any cached references still work
const showSmsSettings = showNotifications;

// ─── Export/Import ───────────────────────────────────────────────────────
function showExportImport() {
    const html = `
        <div class="form-row">
            <button class="btn btn-primary" onclick="exportConfig()">📥 Export Config</button>
            <span style="font-size:0.8rem;color:var(--text-dim);margin-left:0.5rem;">Download JSON config file</span>
        </div>
        <hr style="border-color:var(--card-border);margin:1rem 0;">
        <div class="form-row"><label>Import Config (paste JSON)</label>
            <textarea id="importJson" rows="8" style="font-family:monospace;font-size:0.75rem;" placeholder='{"version":2,"nodes":[...]}'></textarea>
        </div>`;
    openModal('💾 Config Management', html, [
        { text: '📤 Import', class: 'btn-warning', onclick: importConfig },
    ]);
}

async function exportConfig() {
    const data = await api('/api/config/export');
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `noc_config_${new Date().toISOString().slice(0,10)}.json`;
    a.click();
    toast('📥 Config exported!', 'success');
}

async function importConfig() {
    try {
        const data = JSON.parse(document.getElementById('importJson').value);
        await api('/api/config/import', { method: 'POST', body: JSON.stringify(data) });
        closeModal();
        toast('📤 Config imported!', 'success');
        fetchStatus();
    } catch (e) {
        toast('❌ Invalid JSON: ' + e.message, 'error');
    }
}

// ─── Modal System ────────────────────────────────────────────────────────
function openModal(title, bodyHtml, buttons = []) {
    const container = document.getElementById('modalContainer');
    container.innerHTML = `<div class="modal-overlay" id="modalOverlay">
        <div class="modal">
            <div class="modal-header"><h2>${title}</h2><button class="modal-close" id="modalCloseX">&times;</button></div>
            <div class="modal-body">${bodyHtml}</div>
            <div class="modal-footer" id="modalFooter"></div>
        </div>
    </div>`;
    // Wire up overlay click-to-close and X button
    document.getElementById('modalOverlay').addEventListener('click', e => { if (e.target === e.currentTarget) closeModal(); });
    document.getElementById('modalCloseX').addEventListener('click', closeModal);
    // Wire up action buttons using DOM so arrow-function onclicks (with closures) work correctly
    const footer = document.getElementById('modalFooter');
    buttons.forEach(b => {
        const btn = document.createElement('button');
        btn.className = `btn ${b.class || 'btn-primary'}`;
        btn.textContent = b.text;
        btn.addEventListener('click', b.onclick || closeModal);
        footer.appendChild(btn);
    });
    const closeBtn = document.createElement('button');
    closeBtn.className = 'btn btn-outline';
    closeBtn.textContent = 'Close';
    closeBtn.addEventListener('click', closeModal);
    footer.appendChild(closeBtn);
}

function closeModal() {
    document.getElementById('modalContainer').innerHTML = '';
}

// ─── Helpers ─────────────────────────────────────────────────────────────
function escHtml(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }
function escAttr(s) { return String(s).replace(/"/g, '&quot;').replace(/'/g, '&#39;'); }

// ─── Dark / Light Theme ───────────────────────────────────────────────────
function initTheme() {
    if (localStorage.getItem('noc_theme') === 'light') {
        document.body.classList.add('light');
        const btn = document.getElementById('themeToggle');
        if (btn) btn.textContent = '☀️';
    }
}
function toggleTheme() {
    const isLight = document.body.classList.toggle('light');
    const btn = document.getElementById('themeToggle');
    if (btn) btn.textContent = isLight ? '☀️' : '🌙';
    localStorage.setItem('noc_theme', isLight ? 'light' : 'dark');
}

// ─── Speed Test ───────────────────────────────────────────────────────────
async function runSpeedTest() {
    openModal('🚀 Speed Test', `
        <div style="text-align:center;padding:1.5rem 0;">
            <div style="font-size:2rem;margin-bottom:0.5rem;">⏳</div>
            <div style="font-size:0.9rem;color:var(--text-dim);">Running speed test — this takes about 20–30 seconds…</div>
        </div>
        <div id="speedResult" style="display:none;">
            <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:0.75rem;text-align:center;margin-top:0.5rem;">
                <div style="background:var(--card-bg);border:1px solid var(--card-border);border-radius:10px;padding:1rem;">
                    <div style="font-size:1.6rem;font-weight:700;color:var(--green);" id="spd_dl">—</div>
                    <div style="font-size:0.72rem;color:var(--text-dim);margin-top:0.2rem;">↓ Download (Mbps)</div>
                </div>
                <div style="background:var(--card-bg);border:1px solid var(--card-border);border-radius:10px;padding:1rem;">
                    <div style="font-size:1.6rem;font-weight:700;color:var(--accent);" id="spd_ul">—</div>
                    <div style="font-size:0.72rem;color:var(--text-dim);margin-top:0.2rem;">↑ Upload (Mbps)</div>
                </div>
                <div style="background:var(--card-bg);border:1px solid var(--card-border);border-radius:10px;padding:1rem;">
                    <div style="font-size:1.6rem;font-weight:700;color:var(--yellow);" id="spd_ping">—</div>
                    <div style="font-size:0.72rem;color:var(--text-dim);margin-top:0.2rem;">⚡ Ping (ms)</div>
                </div>
            </div>
            <div style="text-align:center;margin-top:0.6rem;font-size:0.75rem;color:var(--text-dim);">
                Test server: <span id="spd_server">—</span>
            </div>
        </div>
        <div id="speedError" style="display:none;color:var(--red);font-size:0.82rem;text-align:center;padding:0.5rem;"></div>`, []);
    try {
        const res = await api('/api/speedtest', { method: 'POST' });
        if (res.error) {
            document.getElementById('speedError').textContent = '❌ ' + res.error;
            document.getElementById('speedError').style.display = 'block';
        } else {
            document.getElementById('spd_dl').textContent   = res.download_mbps;
            document.getElementById('spd_ul').textContent   = res.upload_mbps;
            document.getElementById('spd_ping').textContent = res.ping_ms;
            document.getElementById('spd_server').textContent = res.server;
            document.querySelector('#speedResult').style.display = 'block';
            document.querySelector('.modal-body > div:first-child').style.display = 'none';
        }
    } catch(e) {
        document.getElementById('speedError').textContent = '❌ Speed test failed: ' + e;
        document.getElementById('speedError').style.display = 'block';
    }
}

// ─── RDP One-Click ────────────────────────────────────────────────────────
function downloadRdp(ip) {
    window.location.href = `/api/server/${encodeURIComponent(ip)}/rdp`;
}

// ─── Init ────────────────────────────────────────────────────────────────
initTheme();
fetchStatus();
startCountdown();
setInterval(fetchStatus, (typeof SCAN_INTERVAL !== "undefined" ? SCAN_INTERVAL : 30) * 1000);

// Keyboard shortcuts
document.addEventListener('keydown', e => {
    if (e.ctrlKey && e.key === 'r') { e.preventDefault(); forceRefresh(); }
    if (e.ctrlKey && e.key === 'f') { e.preventDefault(); document.getElementById('searchBox').focus(); }
    if (e.key === 'Escape') { closeModal(); closeSetupMenu(); document.getElementById('searchBox').value = ''; filterCards(); }
});

// ─── Setup Dropdown ────────────────────────────────────────────────────────
function toggleSetupMenu(e) {
    e.stopPropagation();
    document.getElementById('setupMenu').classList.toggle('open');
}
function closeSetupMenu() {
    document.getElementById('setupMenu').classList.remove('open');
}
document.addEventListener('click', function(e) {
    const menu = document.getElementById('setupMenu');
    if (menu && !menu.closest('.setup-dropdown').contains(e.target)) {
        menu.classList.remove('open');
    }
});

// ─── Backup & Restore ─────────────────────────────────────────────────────
function formatBackupName(filename) {
    // backup_20260521_143022_pre-edit.zip  →  May 21 2026 02:30:22 PM  (pre-edit)
    const m = filename.match(/^backup_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})_(.+)\.zip$/);
    if (!m) return filename;
    const [,yr,mo,dy,hh,mm,ss,reason] = m;
    const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
    const h = parseInt(hh), ampm = h >= 12 ? 'PM' : 'AM', h12 = h % 12 || 12;
    return `${months[parseInt(mo)-1]} ${dy} ${yr}  ${h12}:${mm}:${ss} ${ampm}  <span style="color:var(--text-dim)">(${reason})</span>`;
}
function formatSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1048576) return (bytes/1024).toFixed(1) + ' KB';
    return (bytes/1048576).toFixed(1) + ' MB';
}

async function loadBackupList() {
    const list = document.getElementById('backupList');
    if (!list) return;
    list.innerHTML = '<div style="color:var(--text-dim);font-size:0.8rem;padding:0.5rem 0;">Loading…</div>';
    try {
        const backups = await api('/api/backups');
        if (!backups.length) {
            list.innerHTML = '<div style="color:var(--text-dim);font-size:0.8rem;padding:0.5rem 0;">No backups yet. Click <b>Create Backup Now</b> to make one.</div>';
            return;
        }
        list.innerHTML = backups.map(b => `
            <div class="backup-row">
                <div>
                    <div class="backup-name">${formatBackupName(b.filename)}</div>
                    <div class="backup-meta">${formatSize(b.size)}</div>
                </div>
                <button class="btn btn-outline" style="font-size:0.72rem;padding:0.25rem 0.6rem;"
                    onclick="restoreBackup('${b.filename}')">↩ Restore</button>
            </div>`).join('');
    } catch(e) {
        list.innerHTML = '<div style="color:var(--danger);font-size:0.8rem;">Failed to load backups.</div>';
    }
}

async function createBackup() {
    try {
        const res = await api('/api/backup', { method: 'POST', body: JSON.stringify({reason:'manual'}) });
        toast('✅ Backup created! (' + (res.filename || '') + ')', 'success');
        loadBackupList();
    } catch(e) {
        toast('❌ Backup failed', 'danger');
    }
}

async function restoreBackup(filename) {
    if (!confirm('Restore from:\n' + filename + '\n\nThis replaces your current servers, settings and everything else that is in this backup. Continue?')) return;
    try {
        const res = await api('/api/restore', { method: 'POST', body: JSON.stringify({filename}) });
        if (res.damaged.length) toast('⚠️ Restored, but these files in the backup are damaged: ' + res.damaged.join(', '), 'warning');
        else toast('✅ Restored! Name, login and port from the backup apply after a restart of the NOC.', 'success');
        closeModal();
        fetchStatus();
    } catch(e) {
        toast('❌ Restore failed: ' + (e.message||e), 'danger');
    }
}

// ─── App Settings ─────────────────────────────────────────────────────────
async function showAppSettings() {
    const s = await api('/api/settings');
    const html = `
        <div style="font-size:0.75rem;color:var(--accent);background:rgba(59,130,246,0.1);
                    border:1px solid rgba(59,130,246,0.3);border-radius:8px;
                    padding:0.5rem 0.75rem;margin-bottom:0.85rem;">
            ℹ️ <b>Name, Secret Key,</b> and <b>Port</b> take effect after
            restarting noc_web.py. Username and password changes work straight away.&nbsp; Scan &amp; Ping intervals apply immediately.
        </div>

        <div class="form-row"><label>Dashboard Name</label>
            <input id="s_title" value="${escAttr(s.title||'REGTeches NOC Web Dashboard')}"></div>

        ${s.is_owner ? '' : '<div style="display:none">'}
        <hr style="border-color:var(--card-border);margin:0.6rem 0;">
        <div style="font-size:0.78rem;font-weight:600;margin-bottom:0.35rem;color:var(--text-dim);">Owner's Login (your own)</div>
        <div class="form-row"><label>Username</label>
            <input id="s_auth_user" value="${escAttr(s.auth_user||'admin')}"></div>
        <div class="form-row"><label>New password <span style="color:var(--text-dim);font-weight:400;">(leave empty to keep the current one; 8+ characters)</span></label>
            <input id="s_new_pass" type="password" autocomplete="new-password"></div>
        <div class="form-row"><label>New password again</label>
            <input id="s_new_pass2" type="password" autocomplete="new-password"></div>
        <div class="form-row"><label>Current password <span style="color:var(--text-dim);font-weight:400;">(needed to change the username or password)</span></label>
            <input id="s_current_pass" type="password" autocomplete="current-password"></div>
        ${s.is_owner ? '' : '</div>'}

        <hr style="border-color:var(--card-border);margin:0.6rem 0;">
        <div style="font-size:0.78rem;font-weight:600;margin-bottom:0.35rem;color:var(--text-dim);">Network</div>
        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:0.5rem;">
            <div class="form-row"><label>Server Port</label>
                <input id="s_port" type="number" min="1" max="65535" value="${s.port||8082}"></div>
            <div class="form-row"><label>Scan Interval <span style="font-size:0.68rem;color:var(--text-dim)">(sec)</span></label>
                <input id="s_scan_interval" type="number" min="5" max="3600" value="${s.scan_interval||30}"></div>
            <div class="form-row"><label>Ping Timeout <span style="font-size:0.68rem;color:var(--text-dim)">(sec)</span></label>
                <input id="s_ping_timeout" type="number" min="1" max="30" value="${s.ping_timeout||2}"></div>
        </div>

        <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:0.5rem;">
            <div class="form-row"><label>Low disk warning <span style="font-size:0.68rem;color:var(--text-dim)">(% full, 0 = off)</span></label>
                <input id="s_disk_alert_pct" type="number" min="0" max="100" value="${s.disk_alert_pct ?? 90}"></div>
            <div class="form-row"><label>High load warning <span style="font-size:0.68rem;color:var(--text-dim)">(% CPU or RAM, 0 = off)</span></label>
                <input id="s_load_alert_pct" type="number" min="0" max="100" value="${s.load_alert_pct ?? 90}"></div>
            <div class="form-row"><label>High load for at least <span style="font-size:0.68rem;color:var(--text-dim)">(minutes)</span></label>
                <input id="s_load_alert_minutes" type="number" min="0" max="1440" value="${s.load_alert_minutes ?? 10}"></div>
            <div class="form-row"><label>Certificate warning <span style="font-size:0.68rem;color:var(--text-dim)">(days before it ends, 0 = off)</span></label>
                <input id="s_cert_alert_days" type="number" min="0" max="365" value="${s.cert_alert_days ?? 14}"></div>
            <div class="form-row"><label>Alert after <span style="font-size:0.68rem;color:var(--text-dim)">(failed checks in a row)</span></label>
                <input id="s_alert_after_fails" type="number" min="1" max="100" value="${s.alert_after_fails ?? 2}"></div>
            <div class="form-row"><label>Maintenance reminder <span style="font-size:0.68rem;color:var(--text-dim)">(hours between messages, 0 = off)</span></label>
                <input id="s_maint_reminder_hours" type="number" min="0" max="720" value="${s.maint_reminder_hours ?? 24}"></div>
        </div>

        <label style="display:flex;align-items:center;gap:0.6rem;cursor:pointer;margin-bottom:0.75rem;font-size:0.85rem;">
            <input type="checkbox" id="s_show_calendar" ${s.show_calendar ? 'checked' : ''} style="width:18px;height:18px;flex-shrink:0;">
            📅 Show the calendar on the Overview page
        </label>

        <div class="form-row"><label>RDP Button</label>
            <select id="s_rdp_button">
                <option value="file"${s.rdp_button === 'link' ? '' : ' selected'}>Download an .rdp file (works everywhere)</option>
                <option value="link"${s.rdp_button === 'link' ? ' selected' : ''}>Open an rdp:// link (needs an RDP app registered for links)</option>
            </select></div>

        <hr style="border-color:var(--card-border);margin:0.6rem 0;">
        <div style="font-size:0.78rem;font-weight:600;margin-bottom:0.35rem;color:var(--text-dim);">Flask Secret Key</div>
        <div class="form-row">
            <input id="s_secret_key" autocomplete="off" placeholder="Leave empty to keep the current key">
            <span style="font-size:0.7rem;color:var(--text-dim);margin-top:0.2rem;">
                Used to sign session cookies, so it is never shown. A new one (a long random string) signs everybody out.</span></div>`;
    openModal('🛠️ App Settings', html, [
        { text: '💾 Save Settings', class: 'btn-success', onclick: saveAppSettings },
    ]);
}

async function saveAppSettings() {
    const data = {
        title:         document.getElementById('s_title').value.trim(),
        auth_user:     document.getElementById('s_auth_user').value.trim(),
        new_pass:      document.getElementById('s_new_pass').value,
        current_pass:  document.getElementById('s_current_pass').value,
        secret_key:    document.getElementById('s_secret_key').value.trim(),
        scan_interval: parseInt(document.getElementById('s_scan_interval').value) || 30,
        ping_timeout:  parseInt(document.getElementById('s_ping_timeout').value) || 2,
        port:          parseInt(document.getElementById('s_port').value) || 8082,
        rdp_button:    document.getElementById('s_rdp_button').value,
        show_calendar: document.getElementById('s_show_calendar').checked,
        disk_alert_pct: Math.min(100, Math.max(0, parseInt(document.getElementById('s_disk_alert_pct').value) || 0)),
        load_alert_pct: Math.min(100, Math.max(0, parseInt(document.getElementById('s_load_alert_pct').value) || 0)),
        load_alert_minutes: Math.max(0, parseInt(document.getElementById('s_load_alert_minutes').value) || 0),
        cert_alert_days: Math.max(0, parseInt(document.getElementById('s_cert_alert_days').value) || 0),
        alert_after_fails: Math.max(1, parseInt(document.getElementById('s_alert_after_fails').value) || 2),
        maint_reminder_hours: Math.max(0, parseInt(document.getElementById('s_maint_reminder_hours').value) || 0),
    };
    if (!data.title)     { toast('❌ Dashboard name cannot be empty', 'danger'); return; }
    if (!data.auth_user) { toast('❌ Username cannot be empty', 'danger'); return; }
    if (data.new_pass && data.new_pass.length < 8) { toast('❌ The new password needs at least 8 characters', 'danger'); return; }
    if (data.new_pass !== document.getElementById('s_new_pass2').value) { toast('❌ The two new passwords are not the same', 'danger'); return; }
    if (data.new_pass && !data.current_pass) { toast('❌ Type your current password to change it', 'danger'); return; }
    try {
        await api('/api/settings', { method: 'POST', body: JSON.stringify(data) });
    } catch (e) { toast('❌ ' + e.message, 'danger'); return; }
    closeModal();
    toast(data.new_pass ? '✅ Settings saved. The new password works now.' : '✅ Settings saved! Restart noc_web.py to apply name / port changes.', 'success');
}

// ─── About ───────────────────────────────────────────────────────────────────
function showAbout() {
    const features = [
        '🖥️  Multi-protocol node monitoring (TCP port check)',
        '🌐  Web page, certificate & job check-in monitoring',
        '📡  Real-time ping with history sparklines',
        '📈  Uptime tracking & percentage per node',
        '🔔  SMS, Email, ntfy, Telegram, Pushover, Discord & Slack alerts',
        '🗓️  Maintenance mode with timed windows',
        '🔍  Port scanning & network diagnostics',
        '🗺️  Traceroute & NSLookup built-in',
        '🔭  Network subnet discovery',
        '📊  System info — CPU, RAM, disk (Synology, ZimaOS, agents)',
        '⚡  Wake-on-LAN & remote power control',
        '🖥️  RDP file generation & RustDesk integration',
        '🚀  Internet speed test with history',
        '💾  Auto zip backups & restore',
        '🗓️  Calendar / maintenance event planner',
        '📹  Camera grid (link out, embedded page, HLS or MJPEG)',
        '📋  Master report & per-server reports (printable)',
        '📦  JSON config import / export',
        '🏷️  Tags, groups, search & filter',
        '⭐  Favorites / starred servers',
        '🔐  Logins for more people, two-step sign-in and a lock after wrong passwords',
    ];
    const html = `
        <div style="text-align:center;padding:0.5rem 0 1rem;">
            <div style="font-size:2.5rem;">🖥️</div>
            <div style="font-size:1.2rem;font-weight:700;color:var(--accent);margin-top:0.25rem;">REGTeches NOC Web Dashboard</div>
            <div style="font-size:0.8rem;color:var(--text-dim);margin-top:0.2rem;">Version ${escHtml(APP_VERSION)}</div>
            <div style="font-size:0.75rem;color:var(--purple);margin-top:0.2rem;">Developed by Ronald Goodchild</div>
        </div>
        <hr style="border-color:var(--card-border);margin:0.75rem 0;">
        <div style="font-size:0.75rem;color:var(--text-dim);margin-bottom:0.5rem;text-transform:uppercase;letter-spacing:0.06em;">Features</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.25rem 1rem;font-size:0.78rem;">
            ${features.map(f => `<div style="padding:2px 0;">${f}</div>`).join('')}
        </div>`;
    openModal('ℹ️ About', html, []);
}

// ─── Traceroute ──────────────────────────────────────────────────────────────
async function showTraceroute(ip) {
    openModal('🗺️ Traceroute — ' + ip,
        '<pre id="traceOut" style="background:#050810;color:#38bdf8;padding:1rem;border-radius:6px;font-size:0.75rem;max-height:420px;overflow-y:auto;white-space:pre-wrap;">Running traceroute... (may take up to 60 seconds)</pre>',
        []);
    try {
        const data = await api('/api/traceroute', { method: 'POST', body: JSON.stringify({ host: ip }) });
        const el = document.getElementById('traceOut');
        if (el) el.textContent = data.output || data.error || 'No output';
    } catch(e) {
        const el = document.getElementById('traceOut');
        if (el) el.textContent = 'Request failed: ' + e;
    }
}

// ─── NSLookup ────────────────────────────────────────────────────────────────
async function showNslookup(ip) {
    openModal('🌐 NSLookup — ' + ip,
        '<pre id="nsOut" style="background:#050810;color:#4ade80;padding:1rem;border-radius:6px;font-size:0.75rem;max-height:320px;overflow-y:auto;white-space:pre-wrap;">Running nslookup...</pre>',
        []);
    try {
        const data = await api('/api/nslookup', { method: 'POST', body: JSON.stringify({ host: ip }) });
        const el = document.getElementById('nsOut');
        if (el) el.textContent = data.output || data.error || 'No output';
    } catch(e) {
        const el = document.getElementById('nsOut');
        if (el) el.textContent = 'Request failed: ' + e;
    }
}

async function showBackupRestore() {
    const html = `
        <div style="margin-bottom:0.75rem;display:flex;align-items:center;gap:0.75rem;">
            <button class="btn btn-success" style="font-size:0.82rem;" onclick="createBackup()">➕ Create Backup Now</button>
            <span style="font-size:0.75rem;color:var(--text-dim);">A backup is also made before every change to the server list.</span>
        </div>
        <div style="font-size:0.78rem;color:var(--text-dim);margin-bottom:0.4rem;">
            Each backup is a <b>ZIP of your data</b>: servers, settings, alerts, cameras, calendar and speed tests.
            <b>Create Backup Now</b> adds the saved history; the automatic ones leave it out to keep saving fast.
            They are in <code style="background:rgba(0,0,0,0.3);padding:1px 5px;border-radius:4px;">backups/</code>
            in the data folder and contain passwords, so keep them private.
            The 5 most recent are kept; the oldest is dropped automatically (first-in, first-out).
        </div>
        <hr style="border-color:var(--card-border);margin:0.6rem 0;">
        <div style="font-size:0.82rem;font-weight:600;margin-bottom:0.4rem;">Saved Backups</div>
        <div id="backupList" style="max-height:320px;overflow-y:auto;"></div>`;
    openModal('💾 Backup &amp; Restore', html, []);
    loadBackupList();
}

// ─── Cameras ───────────────────────────────────────────────────────────────
// Battery-safe: the grid never streams. Tiles are static (icon, or a one-time
// snapshot if you opt in). A live feed is only opened on click, and is fully
// torn down when you close the player or go back to the grid — so cameras are
// only "awake" while you're actually watching.
let camerasState = [];
let _camHls = null;

function camTeardown() {
    // Stop any HLS pull; iframe/video players are destroyed when the modal DOM is cleared.
    if (_camHls) { try { _camHls.destroy(); } catch (e) {} _camHls = null; }
}

// Wide modal variant (mirrors openModal but uses .modal-wide for the grid)
function openWideModal(title, bodyHtml, buttons = []) {
    const container = document.getElementById('modalContainer');
    container.innerHTML = `<div class="modal-overlay" id="modalOverlay">
        <div class="modal modal-wide">
            <div class="modal-header"><h2>${title}</h2><button class="modal-close" id="modalCloseX">&times;</button></div>
            <div class="modal-body">${bodyHtml}</div>
            <div class="modal-footer" id="modalFooter"></div>
        </div>
    </div>`;
    // Tear down any live camera feed whenever this modal is dismissed.
    const closeCam = () => { camTeardown(); closeModal(); };
    document.getElementById('modalOverlay').addEventListener('click', e => { if (e.target === e.currentTarget) closeCam(); });
    document.getElementById('modalCloseX').addEventListener('click', closeCam);
    const footer = document.getElementById('modalFooter');
    buttons.forEach(b => {
        const btn = document.createElement('button');
        btn.className = `btn ${b.class || 'btn-primary'}`;
        btn.textContent = b.text;
        btn.addEventListener('click', b.onclick || closeModal);
        footer.appendChild(btn);
    });
    const closeBtn = document.createElement('button');
    closeBtn.className = 'btn btn-outline';
    closeBtn.textContent = 'Close';
    closeBtn.addEventListener('click', closeCam);
    footer.appendChild(closeBtn);
}

function camTileHtml(c) {
    // Snapshot (if set) is loaded ONCE as a static thumbnail — no auto-refresh,
    // so the grid never keeps a battery camera awake. Leave snapshot blank for a
    // plain icon tile and zero camera contact until you click.
    const thumb = c.snapshot
        ? `<img class="cam-thumb" src="${escAttr(c.snapshot)}" alt="" loading="lazy" onerror="this.style.display='none';this.nextElementSibling.style.display='flex';"><div class="cam-noimg" style="display:none;">📹</div>`
        : `<div class="cam-noimg">📹</div>`;
    const isLink = c.type === 'link';
    const overlay = isLink ? '↗' : '▶';
    const tip = isLink ? 'Click to open in a new tab' : 'Click to view live';
    return `<div class="cam-tile" onclick="playCamera('${c.id}')" title="${tip}">
        ${thumb}
        <div class="cam-play">${overlay}</div>
        <div class="cam-caption">📹 ${escHtml(c.name)}</div>
    </div>`;
}

async function showCameras() {
    camTeardown();
    let cams = [];
    try { const d = await api('/api/cameras'); cams = d.cameras || []; }
    catch (e) { toast('Could not load cameras: ' + e.message, 'error'); }
    camerasState = cams;
    let body;
    if (!cams.length) {
        body = `<div class="cam-empty">
            <div style="font-size:2.6rem;margin-bottom:0.5rem;">📹</div>
            <div style="font-size:1rem;color:var(--text);margin-bottom:0.4rem;">No cameras yet</div>
            <div style="max-width:560px;margin:0 auto 0.8rem;line-height:1.5;">Add your cameras via <strong>Manage cameras</strong>. Use type <em>Link out</em> with your Google Home cameras URL to open the live view in a new tab on click, or an embeddable stream URL (go2rtc / HLS / MJPEG) to play inside this page.</div>
        </div>`;
    } else {
        const groups = {};
        cams.forEach(c => { const g = c.group || 'Cameras'; (groups[g] = groups[g] || []).push(c); });
        body = Object.keys(groups).map(g => `
            <div style="font-size:0.78rem;color:var(--text-dim);font-weight:600;margin:0.5rem 0 0.5rem;text-transform:uppercase;letter-spacing:0.04em;">${escHtml(g)}</div>
            <div class="cam-grid">${groups[g].map(camTileHtml).join('')}</div>`).join('');
    }
    openWideModal('📹 Cameras', body, [
        { text: '⚙️ Manage cameras', class: 'btn-outline', onclick: showManageCameras },
    ]);
}

function playCamera(id) {
    camTeardown();   // stop any previous feed before opening this one
    const c = camerasState.find(x => x.id === id);
    if (!c) { toast('Camera not found', 'error'); return; }
    const url = c.url || '';
    // Link-out cameras just open their URL (e.g. Google Home) in a new tab — no embed.
    if (c.type === 'link') {
        if (url) window.open(url, '_blank');
        else toast('No link set for this camera — add one in Manage cameras', 'error');
        return;
    }
    let player;
    if (!url) {
        player = `<div class="cam-empty">No stream URL set for this camera.<br>Use “Manage cameras” to add the stream URL from Scrypted / go2rtc.</div>`;
    } else if (c.type === 'image') {
        player = `<img src="${escAttr(url)}" alt="${escAttr(c.name)}">`;
    } else if (c.type === 'hls') {
        player = `<video id="camVideo" controls autoplay muted playsinline></video>`;
    } else {
        player = `<iframe src="${escAttr(url)}" allow="autoplay; encrypted-media; fullscreen; picture-in-picture" allowfullscreen></iframe>`;
    }
    openWideModal('📹 ' + escHtml(c.name), `<div class="cam-player-wrap">${player}</div>
        ${c.notes ? `<div style="margin-top:0.6rem;font-size:0.82rem;color:var(--text-dim);">${escHtml(c.notes)}</div>` : ''}`,
        [
            { text: '← All cameras', class: 'btn-outline', onclick: showCameras },
            { text: '⇱ Open in new tab', class: 'btn-outline', onclick: () => { if (url) window.open(url, '_blank'); } },
        ]);
    if (c.type === 'hls' && url) initHlsPlayer(url);
}

function initHlsPlayer(url) {
    const v = document.getElementById('camVideo');
    if (!v) return;
    if (v.canPlayType('application/vnd.apple.mpegurl')) { v.src = url; return; }   // native (Safari)
    const start = () => { try { camTeardown(); _camHls = new Hls(); _camHls.loadSource(url); _camHls.attachMedia(v); } catch (e) {} };
    if (window.Hls) { start(); return; }
    const s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/hls.js@1.7.5/dist/hls.min.js';   // pinned version + integrity hash
    s.integrity = 'sha384-OYXwUsBNRex9vwWB4Qxhv5BJQXmysScivKT6Q/AC3xiCOcczxtUcVMrTZ4DbM7M2';
    s.crossOrigin = 'anonymous';
    s.onload = start;
    s.onerror = () => toast('Could not load HLS player (no internet?). Use the Embed page type instead.', 'error');
    document.head.appendChild(s);
}

// ── Manage cameras (add / edit / delete) ──
function camRowHtml(c) {
    c = c || {};
    const t = c.type || 'link';
    const opt = (v, l) => `<option value="${v}"${t === v ? ' selected' : ''}>${l}</option>`;
    return `<tr data-camrow>
        <td><input data-f="name" value="${escAttr(c.name || '')}" placeholder="Front Door"></td>
        <td><input data-f="group" value="${escAttr(c.group || 'Cameras')}" placeholder="Cameras"></td>
        <td><select data-f="type">${opt('link', 'Link out (new tab)')}${opt('iframe', 'Embed page')}${opt('hls', 'HLS (.m3u8)')}${opt('image', 'MJPEG / snapshot')}</select></td>
        <td><input data-f="url" value="${escAttr(c.url || '')}" placeholder="https://home.google.com/.../cameras/grid"></td>
        <td><input data-f="snapshot" value="${escAttr(c.snapshot || '')}" placeholder="(optional) snapshot jpg URL"></td>
        <td><input data-f="notes" value="${escAttr(c.notes || '')}" placeholder=""></td>
        <td><input type="hidden" data-f="id" value="${escAttr(c.id || '')}"><button class="btn btn-sm btn-danger" onclick="this.closest('tr').remove()">✕</button></td>
    </tr>`;
}
window._camRowHtml = () => camRowHtml({});

function showManageCameras() {
    const rows = (camerasState && camerasState.length ? camerasState : []).map(camRowHtml).join('');
    const body = `
        <div style="overflow-x:auto;">
        <table class="cam-row-tbl"><thead><tr>
            <th>Name</th><th>Group</th><th>Type</th><th>Stream URL</th><th>Snapshot URL</th><th>Notes</th><th></th>
        </tr></thead><tbody id="camRows">${rows}</tbody></table>
        </div>
        <button class="btn btn-sm btn-outline" style="margin-top:0.7rem;" onclick="document.getElementById('camRows').insertAdjacentHTML('beforeend', window._camRowHtml())">➕ Add camera</button>
        <div style="margin-top:0.8rem;font-size:0.78rem;color:var(--text-dim);line-height:1.5;">
            <strong>Type guide:</strong> <em>Link out</em> opens the URL in a new tab on click — use your <strong>Google Home cameras URL</strong> (<code>home.google.com/…/cameras/grid</code>) so a tile opens the live view in Google Home. <em>Embed page</em> plays a go2rtc <code>stream.html?src=NAME</code> URL inside this page; <em>HLS</em> takes an <code>.m3u8</code> link; <em>MJPEG / snapshot</em> takes a still/MJPEG image URL.<br>
            🔋 <strong>Battery cams:</strong> the grid never streams — video only starts when you click a tile, and stops when you close it. <strong>Leave Snapshot URL blank</strong> for battery cameras: a snapshot briefly wakes the camera each time the grid opens. (Snapshot thumbnails are best for wired/plugged-in cameras.)
        </div>`;
    openWideModal('⚙️ Manage Cameras', body, [
        { text: '💾 Save', class: 'btn-primary', onclick: camSaveAll },
        { text: '← Back', class: 'btn-outline', onclick: showCameras },
    ]);
}

async function camSaveAll() {
    const rows = [...document.querySelectorAll('#camRows tr[data-camrow]')];
    const cams = rows.map(r => {
        const o = {};
        r.querySelectorAll('[data-f]').forEach(el => { o[el.getAttribute('data-f')] = el.value.trim(); });
        return o;
    }).filter(c => c.name);
    try {
        const d = await api('/api/cameras', { method: 'POST', body: JSON.stringify({ cameras: cams }) });
        camerasState = d.cameras || cams;
        toast('Cameras saved', 'success');
        showCameras();
    } catch (e) { toast('Save failed: ' + e.message, 'error'); }
}
