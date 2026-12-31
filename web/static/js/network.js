// Network page. Every panel shows the best real source it has, or says what would feed it.
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const icon = name => `<svg class="ic" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const num = n => n == null ? '—' : n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e4 ? (n / 1e3).toFixed(1) + 'K' : Number(n).toLocaleString();
const nice = n => n == null ? '—' : n >= 100 ? num(Math.round(n)) : String(+n.toFixed(n >= 10 ? 0 : 1));
const tag = (text, kind = '') => `<span class="tag ${kind}">${esc(text)}</span>`;
const off = (what, needs) => `<div class="off"><b>${esc(what)}: not connected</b><span>${esc(needs)}</span><button type="button" data-setup>Set up</button></div>`;
const NEEDS = {
    router: 'Needs the numbers of your router (read-only key).',
    adguard: 'Needs AdGuard Home as your DNS filter.',
    checks: 'Needs your DNS server and network in Settings.',
};
const COLORS = ['#1e9bff', '#19e0c4', '#a78bfa', '#ffd166', '#dbe4ee', '#ff8fa3'];
const RANGE_HOURS = { '5h': 5, '24h': 24, '7d': 168, '30d': 720 };

let D = null, H = null, range = '24h';
try { range = RANGE_HOURS[localStorage.getItem('noc_net_range')] ? localStorage.getItem('noc_net_range') : '24h'; } catch { /* private window */ }

// One screen: from a laptop window up, the tiles share the window and the text grows or shrinks with it.
// Smaller windows (phones) scroll. The button in the sidebar turns it off; every browser remembers its choice.
let fitted = true, size = 1;
try { fitted = localStorage.getItem('noc_net_fit') !== 'off'; } catch { /* private window */ }
const isFit = () => document.body.classList.contains('fit');
function fitScreen() {
    const w = innerWidth, h = innerHeight, wide = w > 1250 || (w >= 1050 && w > h * 1.2), able = wide ? h >= 600 : w >= 900 && h >= 800;
    const before = isFit() + ' ' + size;
    document.body.classList.toggle('fit', fitted && able);
    document.body.classList.toggle('wide', wide);
    size = isFit() ? Math.round(100 * Math.min(1.8, Math.max(0.78, wide ? Math.min(w / 1750, h / 980) : Math.min(w / 1100, h / 1150)))) / 100 : 1;
    document.documentElement.style.setProperty('--s', size);
    $('fit').hidden = !able;
    $('fit').title = fitted ? 'Show the long page with everything in full' : 'Fit everything on one screen';
    $('fit').lastElementChild.textContent = fitted ? 'Long Page' : 'Fit to Screen';
    if (D && before !== isFit() + ' ' + size) render();
}
addEventListener('resize', fitScreen);
$('fit').onclick = () => { fitted = !fitted; try { localStorage.setItem('noc_net_fit', fitted ? 'on' : 'off'); } catch { /* private window */ } fitScreen(); };

function left(sec) {
    if (sec == null) return 'reserved';
    const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60);
    return h >= 48 ? Math.floor(h / 24) + 'd ' + h % 24 + 'h' : h ? `${h}h ${m}m` : `${m}m`;
}

function failed(name) {
    const s = D.sources[name];
    return s.set_up && s.ok === false ? s.error : null;
}
const need = (what, name) => off(what, failed(name) || (D.sources[name].set_up && D.sources[name].ok == null
    ? 'Set up; waiting for the first answer (or for the key on the router).' : NEEDS[name]));

// "▲ +3 since yesterday": now against the same hour one day ago
function change(key, now, unit = '', scale = 1) {
    const before = (D.day[key] || [])[1];
    if (before == null || now == null) return '<span>no 24h comparison yet</span>';
    const d = +(now - before * scale).toFixed(1);
    return `<span class="${d > 0 ? 'up' : ''}">${d > 0 ? '▲ +' : d < 0 ? '▼ ' : '= '}${d}${unit} (24h)</span>`;
}

const online = () => D.devices.filter(d => d.online);
const unknown = () => D.devices.filter(d => d.online && !d.noc);
const label = d => d.noc || d.name || 'no name';
const sum = (list, key) => list.reduce((t, x) => t + (x[key] || 0), 0);
const dnsMs = () => { const t = D.dns.filter(s => s.ms != null); return t.length ? sum(t, 'ms') / t.length : null; };
const period = a => a.units === 'days' ? `${a.periods} days` : `${a.periods || 24} h`;
const adBlocked = a => a.blocked + a.threats + a.adult;

function health() {
    const watched = D.servers.total - D.servers.maintenance;
    const dead = D.dns.filter(s => !s.online), broken = Object.keys(D.sources).filter(failed);
    if (dead.length && dead.length === D.dns.length) return ['DNS down', 'bad', 'No DNS server answers'];
    if (dead.length) return ['DNS problem', 'warn', `${dead.map(s => s.ip).join(', ')} does not answer`];
    if (D.servers.offline) return [`${D.servers.offline} down`, 'warn', `${D.servers.online} of ${watched} servers up`];
    if (broken.length) return ['Check', 'warn', `No numbers from: ${broken.join(', ')}`];
    if (!D.dns.length) return ['Servers up', 'good', 'DNS is not checked yet'];
    return ['Healthy', 'good', `DNS answers, ${D.servers.online} of ${watched} servers up`];
}

function renderCards() {
    const r = D.router, a = D.adguard, pools = D.subnets.filter(s => s.kind === 'leases'), swept = D.swept;
    const card = (ic, name, value, foot, cls = '') => `<div class="card">${icon(ic)}<div>${esc(name)}<b class="${cls}">${value}</b>${foot}</div></div>`;
    const none = needs => `<span>${esc(needs)}</span>`;
    const all = pools.length ? pools : D.subnets, size = sum(all, 'size'), pct = size ? Math.round(100 * sum(all, 'used') / size) : null;
    const alerts = D.sign_ins.length, [state, kind, why] = health();
    $('cards').innerHTML = [
        r ? card('server', 'Active DHCP Leases', num(r.leases), change('leases', r.leases))
            : swept ? card('server', 'Devices Answering', online().length, change('devices', online().length))
                : card('server', 'Active DHCP Leases', '—', none('not connected: router')),
        pct == null ? card('gauge', 'Lease Utilization', '—', none('not connected: router'))
            : card('gauge', pools.length ? 'Lease Utilization' : 'Address Use', pct + '%', `<span>${sum(all, 'used')} of ${size} addresses</span>`),
        D.rates.dhcp_rate != null ? card('swap', 'DHCP Requests/hour', nice(D.rates.dhcp_rate * 60), change('dhcp_rate', D.rates.dhcp_rate * 60, '', 60))
            : card('swap', 'DHCP Requests/hour', '—', none(r ? 'counting, ready in a minute' : 'not connected: router')),
        D.rates.dns_rate != null ? card('globe', 'DNS Queries/min', nice(D.rates.dns_rate), change('dns_rate', D.rates.dns_rate))
            : a ? card('globe', `DNS Queries (${period(a)})`, num(a.queries), change('ad_queries', a.queries))
                : dnsMs() != null ? card('globe', 'DNS Look-up Time', nice(dnsMs()) + ' <small>ms</small>', change('dns_ms', dnsMs(), ' ms'))
                    : card('globe', 'DNS Queries/min', '—', none('not connected: router')),
        a ? card('shield', `Blocked Queries (${period(a)})`, num(adBlocked(a)), change('ad_blocked', adBlocked(a)))
            : card('shield', 'NOC Sign-in Alerts', alerts, none('DNS filter not connected'), alerts ? 'warn' : ''),
        card('nodes', 'Network Health', esc(state), `<span>${esc(why)}</span>`, kind),
    ].join('');
}

function renderSources() {
    const names = { dns: 'DNS checks', devices: 'Device search', router: 'Router', adguard: 'AdGuard Home' };
    $('sources').innerHTML = '<span>Sources:</span>' + Object.entries(names).map(([k, name]) => {
        const s = D.sources[k];
        return `<span title="${esc(s.error || '')}">${s.ok ? '🟢' : s.ok === false ? '🔴' : '⚪'} ${name}${s.ok ? '' : s.ok === false ? ': problem' : s.set_up ? ': waiting' : ': not connected'}</span>`;
    }).join('') + '<button type="button" data-setup>⚙️ Set up</button>';
}

// ─── Charts ───────────────────────────────────────────────────────────────
const charts = {};
const endTag = {        // the newest value in a small box at the end of each line
    id: 'endTag',
    afterDatasetsDraw(chart) {
        const c = chart.ctx, taken = [];
        chart.data.datasets.forEach((set, i) => {
            const points = chart.getDatasetMeta(i).data;
            let k = set.data.length - 1;
            while (k >= 0 && set.data[k] == null) k--;
            if (k < 0) return;
            const { x, y } = points[k], text = nice(set.data[k]), w = c.measureText(text).width + 12;
            c.save();
            c.font = '600 11px Segoe UI, sans-serif';
            c.fillStyle = '#0a2036'; c.strokeStyle = set.borderColor;
            const bx = Math.min(x - w / 2, chart.width - w - 1), free = at => taken.every(t => Math.abs(t - at) >= 19);
            let by = Math.max(y - 24, 1);
            if (!free(by)) by = free(y + 6) ? y + 6 : by + 20;      // two lines that end close together
            taken.push(by);
            c.beginPath(); c.roundRect(bx, by, w, 18, 4); c.fill(); c.stroke();
            c.fillStyle = set.borderColor; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText(text, bx + w / 2, by + 9);
            c.beginPath(); c.arc(x, y, 3, 0, 7); c.fill();
            c.restore();
        });
    },
};

function draw(id, labels, sets, legend, extra = {}) {
    if (!window.Chart) return false;
    const datasets = sets.map(s => ({
        label: s.label, data: s.data, borderColor: s.color, backgroundColor: s.color + '42', yAxisID: s.axis || 'y',
        fill: true, borderWidth: 2.5, pointRadius: 0, pointHitRadius: 10, tension: 0.35, spanGaps: false,
    }));
    const old = charts[id];
    if (old && old.textSize === size && old.data.datasets.map(s => s.label).join() === sets.map(s => s.label).join()) {
        old.data.labels = labels;
        datasets.forEach((s, i) => { old.data.datasets[i].data = s.data; });
        old.update('none');
        return true;
    }
    if (old) old.destroy();
    const font = { size: Math.round(11 * size) }, ticks = { color: '#cfe0f0', font }, grid = { color: '#12304d88' };
    const scales = { x: { ticks: { ...ticks, maxTicksLimit: 9, maxRotation: 0, autoSkipPadding: 14 }, grid }, y: { beginAtZero: true, ticks: { ...ticks, maxTicksLimit: 6 }, grid, ...extra.y } };
    if (sets.some(s => s.axis === 'y1')) scales.y1 = { position: 'right', beginAtZero: true, ticks: { ...ticks, maxTicksLimit: 6, precision: 0 }, grid: { display: false } };
    charts[id] = new Chart($(id), {
        type: 'line', data: { labels, datasets }, plugins: [endTag],
        options: {
            responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false }, scales,
            layout: { padding: { top: 8 } },
            plugins: { legend: { display: legend, position: 'bottom', labels: { color: '#d5e2ef', boxWidth: 8, boxHeight: 8, usePointStyle: true, font } } },
        },
    });
    charts[id].textSize = size;
    return true;
}

function when(date, long) {
    const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    return long ? date.toLocaleDateString([], { month: 'short', day: 'numeric' }) + ' ' + time : time;
}

// AdGuard Home keeps one number per hour (or per day); the last one is now
function adLabels(a) {
    const step = a.units === 'days' ? 864e5 : 36e5, n = a.queries_over_time.length;
    return a.queries_over_time.map((_, i) => { const d = new Date(Date.now() - (n - 1 - i) * step); return a.units === 'days' ? d.toLocaleDateString([], { month: 'short', day: 'numeric' }) : when(d); });
}

function renderActivity() {
    const s = (H || {}).series || {}, a = D.adguard;
    const labels = H ? Array.from({ length: Math.round(RANGE_HOURS[H.range] * 3600 / H.block_seconds) }, (_, i) => when(new Date((H.start + i * H.block_seconds) * 1000), H.block_seconds > 1800)) : [];
    let title, sets, x = labels, ranged = true;
    if (s.dns_rate) {
        title = 'DHCP & DNS Activity';
        sets = [{ label: 'DNS queries/min', data: s.dns_rate, color: '#1e9bff' }, { label: 'DHCP requests/hour (right)', data: (s.dhcp_rate || []).map(v => v == null ? null : v * 60), color: '#19e0a4', axis: 'y1' }];
    } else if (a && a.queries_over_time.length) {
        title = `DNS Activity (AdGuard Home, ${period(a)})`; x = adLabels(a); ranged = false;
        sets = [{ label: `DNS queries per ${a.units === 'days' ? 'day' : 'hour'}`, data: a.queries_over_time, color: '#1e9bff' }, { label: 'Blocked', data: a.blocked_over_time, color: '#19e0a4' }];
    } else {
        title = 'DNS Look-up Time & Devices';
        sets = [];
        if (s.dns_ms) sets.push({ label: 'DNS look-up time (ms)', data: s.dns_ms, color: '#1e9bff' });
        // Devices are counted every 10 minutes: carry the count into the next block when blocks are shorter
        if (s.devices) sets.push({ label: 'Devices answering (right)', data: s.devices.map((v, i, all) => v ?? (H.block_seconds < 900 ? all[i - 1] ?? all[i - 2] : null) ?? null), color: '#19e0a4', axis: 'y1' });
    }
    $('activityTitle').textContent = title;
    $('range').hidden = !ranged;
    const shown = sets.length > 0 && draw('chActivity', x, sets, true);
    $('activityBox').hidden = !shown; $('activityOff').hidden = shown;
    if (!shown) $('activityOff').innerHTML = sets.length ? 'The graph needs Chart.js from the jsDelivr CDN, which could not be loaded.' : need('Activity', 'dns');
}

function renderSubnets() {
    $('subnets').innerHTML = D.subnets.length ? D.subnets.map(s => `<div class="sub">${icon('nodes')}<div>${esc(s.name)}<small>${esc(s.cidr)}</small></div>
        <div class="bar"><i class="${s.pct >= 90 ? 'hot' : s.pct < 60 ? 'low' : ''}" style="width:${s.pct || 0}%"></i></div>
        <div class="num"><b>${s.pct == null ? '—' : s.pct + '%'}</b><small>${s.used} of ${s.size}</small></div></div>`).join('')
        + `<div class="hint">${[D.subnets.some(s => s.kind === 'leases') && 'Leases out of the DHCP pool.', D.subnets.some(s => s.kind === 'answering') && 'Addresses that answer a ping, out of all addresses. Sleeping devices are not counted.'].filter(Boolean).join(' ')}</div>`
        : D.sources.devices.set_up && D.sources.devices.ok == null ? '<div class="off">Looking for devices… this takes about a minute.</div>' : need('Subnet use', 'devices' in D.sources && D.sources.devices.set_up ? 'devices' : 'router');
}

function renderDns() {
    const a = D.adguard, servers = D.dns;
    if (a && a.types.length) {
        const top = a.types.slice(0, 5), rest = a.sample - top.reduce((t, x) => t + x[1], 0);
        if (rest) top.push(['Other', rest]);
        let at = 0;
        const parts = top.map(([, n], i) => { const from = at; at += 100 * n / a.sample; return `${COLORS[i]} ${from}% ${at}%`; });
        $('dnsLeft').innerHTML = `<h3>Query types (newest ${num(a.sample)} queries)</h3><div class="donut"><div class="ring" style="background:conic-gradient(${parts})"><span>${num(a.queries)}<small>queries, ${period(a)}</small></span></div>
            <ul>${top.map(([k, n], i) => `<li><i style="background:${COLORS[i]}"></i>${esc(k)}<b>${(100 * n / a.sample).toFixed(1)}%</b></li>`).join('')}</ul></div>`;
    } else {
        $('dnsLeft').innerHTML = servers.length ? `<h3>Your DNS servers</h3><table><tr><th>Server</th><th>State</th><th class="num">Look-up</th><th class="num">Cached</th></tr>${servers.map(s =>
            `<tr><td>${esc(s.ip)}</td><td>${s.online ? tag('Online', 'good') : tag('Down', 'bad')}</td><td class="num">${nice(s.ms)} ms</td><td class="num">${nice(s.cached_ms)} ms</td></tr>`).join('')}</table>
            <div class="hint">Measured by the NOC every minute. Query types need AdGuard Home.</div>` : need('DNS servers', 'dns');
    }
    const known = servers.filter(s => s.dnssec != null), ads = servers.filter(s => s.blocks_ads != null);
    const cache = a && a.cache_pct != null ? a.cache_pct : D.rates.cache_pct, ms = a ? a.ms : dnsMs();
    const tile = (ic, name, value, cls = '') => `<div class="tile">${icon(ic)}<div>${name}<b class="${cls}">${value}</b></div></div>`;
    $('dnsTiles').innerHTML = tile('layers', a && a.cache_pct != null ? 'Cache hit ratio' : 'Answered by router', cache == null ? 'not connected' : Math.round(cache) + '%', cache == null ? '' : 'good')
        + tile('bolt', a ? 'Avg response' : 'Look-up time', ms == null ? '—' : nice(ms) + ' ms', ms == null ? '' : ms > 150 ? 'warn' : 'good')
        + tile('shield', 'DNSSEC check', !known.length ? 'unknown' : known.every(s => s.dnssec) ? 'Working' : 'Off', !known.length ? '' : known.every(s => s.dnssec) ? 'good' : 'warn')
        + tile('block', 'Ad blocking', !ads.length ? 'unknown' : ads.every(s => s.blocks_ads) ? 'On' : ads.some(s => s.blocks_ads) ? 'Partly' : 'Off', !ads.length ? '' : ads.every(s => s.blocks_ads) ? 'good' : 'warn');
    $('dnsTop').innerHTML = a ? `<h3>Top queried domains (${period(a)})</h3><table><tr><th>Domain</th><th class="num">Queries</th></tr>${a.top_domains.slice(0, isFit() ? 20 : 6).map(([d, n]) => `<tr><td title="${esc(d)}">${esc(d)}</td><td class="num">${n.toLocaleString()}</td></tr>`).join('')}</table>` : need('Top queried domains', 'adguard');
}

function leaseRows(list) {
    const lease = !!D.router;
    return `<table><tr><th>IP Address</th>${lease ? '<th>MAC Address</th>' : ''}<th>Name</th><th>Network</th><th>State</th>${lease ? '<th class="num">Lease left</th>' : '<th>In the NOC</th>'}</tr>${list.map(d =>
        `<tr><td>${esc(d.ip)}</td>${lease ? `<td>${esc(d.mac || '—')}</td>` : ''}<td title="${esc(label(d))}">${esc(label(d))}</td><td>${esc(d.net)}</td><td>${d.online ? tag('Active', 'good') : d.online === false ? tag('Quiet') : tag('Leased')}</td>${lease ? `<td class="num">${d.lease ? left(d.left) : 'no lease'}</td>` : `<td>${d.noc ? 'yes' : 'no'}</td>`}</tr>`).join('')}</table>`;
}

function renderLeases() {
    const list = [...D.devices].sort((x, y) => !!y.online - !!x.online || !!y.lease - !!x.lease);
    $('leaseTitle').innerHTML = D.router ? 'DHCP Lease Details <small>(recent / active)</small>' : 'Devices on the Network <small>(found by the NOC)</small>';
    $('viewAll').hidden = !list.length;
    $('leases').innerHTML = !list.length ? need('DHCP leases', 'router') : leaseRows(isFit() ? list : list.slice(0, 7))
        + (D.router ? '' : `<div class="hint">MAC address and lease time: not connected. ${esc(failed('router') || NEEDS.router)} <button type="button" class="link" data-setup>Set up</button></div>`);
}

function renderSecurity() {
    const a = D.adguard;
    const pct = a ? a.queries_over_time.map((q, i) => q ? 100 * (a.blocked_over_time[i] || 0) / q : 0) : [];
    const shown = pct.length > 0 && draw('chThreat', adLabels(a), [{ label: 'Blocked %', data: pct, color: '#19e0a4' }], false, { y: { suggestedMax: 20 } });
    $('threatTitle').textContent = a ? `Blocked DNS queries (%), ${period(a)}` : 'Blocked DNS queries';
    $('threatBox').hidden = !shown; $('threatOff').hidden = shown;
    if (!shown) $('threatOff').innerHTML = a ? 'No graph (Chart.js could not be loaded, or no queries yet).' : need('DNS filter', 'adguard');
    const count = (ic, name, n, cls) => `<div class="count">${icon(ic)}${esc(name)}<b class="${n ? cls : ''}">${num(n)}</b></div>`;
    const signs = D.sign_ins.length, certs = D.problems.filter(p => p.kind === 'cert').length;
    $('counts').innerHTML = (a ? count('block', 'Blocked by lists', a.blocked, 'good') + count('shield', 'Malware / phishing', a.threats, 'bad') + count('lock', 'NOC sign-in alerts', signs, 'warn')
        : count('lock', 'NOC sign-in alerts', signs, 'warn') + count('shield', 'Certificate warnings', certs, 'bad') + count('globe', 'DNS servers down', D.dns.filter(s => !s.online).length, 'bad'))
        + count('laptop', 'Devices not in the NOC', unknown().length, 'warn');
    const events = [...(a ? a.events.map(e => ({ ...e, at: new Date(e.time), detail: e.domain })) : []),
        ...D.sign_ins.map(e => ({ ...e, at: new Date(e.time.replace(' ', 'T')), detail: 'NOC' }))].sort((x, y) => y.at - x.at).slice(0, isFit() ? 30 : 6);
    const today = new Date().toDateString();
    $('events').innerHTML = events.length ? `<table><tr><th>Time</th><th>Event</th><th>Domain</th><th>Severity</th></tr>${events.map(e =>
        `<tr><td>${when(e.at, e.at.toDateString() !== today)}</td><td title="${esc(e.event)}">${esc(e.event)}</td><td title="${esc(e.detail)}">${esc(e.detail)}</td><td>${tag(e.severity, { High: 'bad', Medium: 'warn', Low: 'good' }[e.severity])}</td></tr>`).join('')}</table>`
        : `<div class="hint">Nothing since the NOC started. ${a ? '' : 'Only sign-ins to the NOC are watched; blocked websites need AdGuard Home.'}</div>`;
}

function renderHealth() {
    const [state, kind] = health(), r = D.sources.router, up = (D.day.dns_up || [])[0];
    const unit = (name, text, cls) => `<div class="unit"><span>${esc(name)}</span>${tag(text, cls)}</div>`;
    const alone = D.dns.length === 1, second = D.dns.length > 1;
    $('health').innerHTML = `<div class="tree"><div class="root">Home Network Services<small class="${kind}">${esc(state)}</small></div><div class="wire"></div>
        <div class="pair"><div><h3>DHCP</h3>${D.router ? unit('Router ' + D.router.host, 'Online', 'good') : r.set_up && r.ok === false ? unit('Router', 'No answer', 'bad') : unit('Router', 'Not connected')}</div>
        <div><h3>DNS</h3>${D.dns.map(s => unit(s.ip, s.online ? 'Online' : 'Down', s.online ? 'good' : 'bad')).join('') || unit('DNS server', 'Not connected')}
        ${D.adguard ? unit('AdGuard Home', D.adguard.protection ? 'Filtering' : 'Paused', D.adguard.protection ? 'good' : 'warn') : ''}</div></div></div>
        <div class="strip"><div>DNS uptime (24 h)<b class="${up == null ? '' : up >= 99 ? 'good' : 'warn'}">${up == null ? '—' : (Math.floor(up * 100) / 100) + '%'}</b></div>
        <div>NOC servers up<b class="${D.servers.offline ? 'warn' : 'good'}">${D.servers.online} / ${D.servers.total - D.servers.maintenance}</b></div></div>
        <div class="hint">${alone ? 'No failover: there is one DNS server. If it stops, names stop working at home.' : second ? 'More than one DNS server is checked. ' : ''} There is no cluster here, so replication and failover tests do not apply.</div>`;
}

function renderClients() {
    const a = D.adguard, on = online(), all = D.devices.length;
    const name = ip => (D.devices.find(d => d.ip === ip) || {}).noc || (a.client_names || {})[ip] || (D.devices.find(d => d.ip === ip) || {}).name || '';
    if (a) {
        $('topClients').innerHTML = `<h3>Top clients by DNS traffic (${period(a)})</h3><table><tr><th>Client</th><th class="num">Queries</th></tr>${a.top_clients.slice(0, isFit() ? 20 : 6).map(([ip, n]) =>
            `<tr><td>${esc(ip)} ${name(ip) ? `(${esc(name(ip))})` : ''}</td><td class="num">${n.toLocaleString()}</td></tr>`).join('')}</table>`
            + (a.top_clients.length === 1 ? '<div class="hint">Only one client: the router asks for everybody. Turn on “AdGuard Home Handle Client Requests” on a GL.iNet router to see each device.</div>' : '');
    } else {
        $('topClients').innerHTML = D.swept ? `<h3>Devices that are not in the NOC list</h3><table><tr><th>Device</th><th class="num">Answers in</th></tr>${unknown().slice(0, isFit() ? 40 : 6).map(d =>
            `<tr><td>${esc(d.ip)} (${esc(label(d))})</td><td class="num">${nice(d.ms)} ms</td></tr>`).join('') || '<tr><td colspan="2">None: the NOC knows them all.</td></tr>'}</table>
            <div class="hint">Top clients by DNS traffic: not connected. ${esc(NEEDS.adguard)}</div>` : need('Top clients', 'adguard');
    }
    const bar = (text, n, of, cls = '') => `<div class="over"><span>${esc(text)}</span><b>${n}</b><div class="bar"><i class="${cls}" style="width:${of ? 100 * n / of : 0}%"></i></div></div>`;
    $('overview').innerHTML = all ? '<h3>Network overview (devices)</h3>' + bar('Watched by the NOC', D.devices.filter(d => d.noc).length, all) + bar('Other devices', D.devices.filter(d => !d.noc).length, all, 'low')
        + (D.router ? bar('With a DHCP lease', D.devices.filter(d => d.lease).length, all) + bar('Reserved in the router', D.router.reserved, all, 'low') : '')
        : need('Devices', 'devices');
    const traffic = a ? num(a.queries) : D.day.dns_rate && D.day.dns_rate[0] != null ? '≈ ' + num(Math.round(D.day.dns_rate[0] * 1440)) : 'not connected';
    $('totals').innerHTML = `<div>Known devices<b>${all || '—'}</b></div><div>Active now<b>${D.swept ? on.length : '—'}</b></div><div>DNS queries (${a ? period(a) : '24 h'})<b>${traffic}</b></div>`;
}

function render() {
    renderCards(); renderSources(); renderActivity(); renderSubnets(); renderDns(); renderLeases(); renderSecurity(); renderHealth(); renderClients();
    if (window.renderMap) renderMap();          // network_map.js draws it itself when it loads later
    $('bellCount').hidden = !D.problems.length; $('bellCount').textContent = D.problems.length;
}

async function getJson(url, options) {
    const r = await fetch(url, options);
    if (r.redirected && r.url.includes('/login')) { location.href = '/login'; throw new Error('signed out'); }
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || 'HTTP ' + r.status);
    return data;
}

async function load() {
    try {
        const want = range, [d, h] = await Promise.all([getJson('/api/network'), getJson('/api/network/history?range=' + want).catch(() => null)]);
        if (want !== range) return;
        D = d; H = h;
        $('loadError').hidden = true;
        render();
    } catch (e) {
        $('loadError').hidden = false;
        $('loadError').textContent = '❌ The NOC does not answer (' + e.message + '). The numbers below are old.';
    }
}

// ─── Search, dialogs ──────────────────────────────────────────────────────
function open(title, html) { $('dlgTitle').textContent = title; $('dlgBody').innerHTML = html; if (!$('dlg').open) $('dlg').showModal(); }
const has = (d, q) => [d.ip, d.mac, d.name, d.noc, d.net].join(' ').toLowerCase().includes(q);

$('search').oninput = () => {
    const q = $('search').value.trim().toLowerCase();
    $('results').hidden = !q || !D;
    if (!q || !D) return;
    const a = D.adguard, found = D.devices.filter(d => has(d, q)).slice(0, 12).map(d =>
        `<div>💻 ${esc(label(d))}<small>${esc([d.ip, d.mac, d.net, d.online ? 'active' : 'quiet'].filter(Boolean).join(' · '))}</small></div>`);
    if (a) for (const [list, what] of [[a.top_domains, 'queries'], [a.top_blocked, 'times blocked']])
        found.push(...list.filter(([n]) => n.toLowerCase().includes(q)).map(([n, c]) => `<div>🌐 ${esc(n)}<small>${c.toLocaleString()} ${what}</small></div>`));
    $('results').innerHTML = found.join('') || '<div>Nothing found</div>';
};
document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); $('search').focus(); $('search').select(); }
    if (e.key === 'Escape') $('results').hidden = true;
});

$('viewAll').onclick = () => {
    open(D.router ? 'All DHCP leases and devices' : 'All devices found', '<input class="filter" id="filter" placeholder="Filter…" aria-label="Filter"><div id="allRows" class="scroll"></div>');
    const show = () => { const q = $('filter').value.trim().toLowerCase(); $('allRows').innerHTML = leaseRows(D.devices.filter(d => has(d, q))); };
    $('filter').oninput = show; show();
};
$('bell').onclick = () => {
    const what = p => p.kind === 'down' ? 'is down' + (p.reason ? ': ' + p.reason : '') : p.kind === 'disk' ? `disk ${p.used_pct}% full` : p.kind === 'load' ? `${p.metric} at ${p.value}%` : p.kind === 'cert' ? `certificate ends in ${p.days} days` : p.kind;
    open('🔔 What needs attention', D && D.problems.length ? '<table>' + D.problems.map(p => `<tr><td><b>${esc(p.name)}</b></td><td>${esc(what(p))}</td></tr>`).join('') + '</table>' : 'Nothing: all servers of the NOC are fine.');
};

// Which source every panel uses right now
$('help').onclick = () => {
    if (!D) return;
    const r = !!D.router, a = !!D.adguard, s = !!D.swept, d = D.dns.length > 0, LIVE = tag('Live', 'good'), SUB = tag('Stand-in', 'warn'), OFF = tag('Not connected');
    const rows = [
        ['Leases, lease use, lease table', r ? LIVE : s ? SUB : OFF, r ? 'DHCP leases of the router' : s ? 'Devices that answer a ping (no MAC or lease time)' : NEEDS.router],
        ['DHCP requests', r ? LIVE : OFF, r ? 'Counter of dnsmasq on the router' : NEEDS.router],
        ['DNS queries, activity graph', r || a ? LIVE : d ? SUB : OFF, r ? 'Counters of dnsmasq on the router' : a ? 'AdGuard Home' : d ? 'Time of a DNS look-up, measured by the NOC every minute' : NEEDS.checks],
        ['Query types, top domains, top clients', a ? LIVE : OFF, a ? 'AdGuard Home' : NEEDS.adguard],
        ['Cache hit ratio', a || r ? LIVE : OFF, a ? 'AdGuard Home, newest queries' : r ? 'dnsmasq: answered without asking the internet' : 'Needs the router or AdGuard Home.'],
        ['DNSSEC and ad blocking', d ? LIVE : OFF, d ? 'Tested by the NOC with a broken signature and a known ad address' : NEEDS.checks],
        ['Blocked threats and events', a ? LIVE : SUB, a ? 'AdGuard Home, plus sign-ins to the NOC' : 'Failed sign-ins to the NOC and certificate warnings'],
        ['HA cluster', SUB, 'There is no cluster at home: this shows if DHCP, DNS and your servers work'],
        ['DNS tunneling, newly seen domains', OFF, 'No source at home measures these, so they are left out'],
        ['World map', D.map.connected && D.map.list ? LIVE : OFF, !D.map.connected ? 'Needs the open connections of your router' : D.map.list ? 'Open connections of the router; countries from a list on the NOC' : 'Needs the list of countries (button on the panel)'],
    ];
    open('❔ Where the numbers come from', `<table><tr><th>Panel</th><th>State</th><th>Source</th></tr>${rows.map(([p, t, w]) => `<tr><td>${esc(p)}</td><td>${t}</td><td>${esc(w)}</td></tr>`).join('')}</table>
        <p class="hint">Everything is read-only: this page never changes your router or your DNS. Updated ${esc(D.time)}.</p>`);
};

async function setup() {
    let c;
    try { c = await getJson('/api/network/setup'); } catch (e) { open('⚙️ Settings', esc(e.message)); return; }
    showSetup(c);
}

function showSetup(c, message = '') {
    const guess = c.suggest, fresh = !c.dns_servers.length && !c.subnets.length;
    const nets = fresh && guess ? 'Home = ' + guess.cidr : c.subnets.map(n => `${n.name} = ${n.cidr}`).join('\n');
    const dns = fresh && guess ? guess.router : c.dns_servers.join(', ');
    open('⚙️ Where this page gets its numbers', `<form id="setupForm">
        <fieldset><legend>1. Checks by the NOC (no login needed)</legend>
            <label>DNS servers, separated by commas (usually your router)<input name="dns" value="${esc(dns)}" placeholder="192.168.1.1"></label>
            <label>Networks to search for devices, one per line: name = network<textarea name="nets" rows="2" placeholder="Home = 192.168.1.0/24">${esc(nets)}</textarea></label>
            <label>Home on the world map: latitude, longitude (rounded; empty = no lines)<input name="home" value="${esc((c.home || []).join(', '))}" placeholder="40.7, -74.0"></label>
            ${fresh && guess ? '<div class="hint">Filled in with a guess from your server list. Check it before you save.</div>' : ''}</fieldset>
        <fieldset><legend>2. Router: DHCP leases and counters (OpenWrt or GL.iNet)</legend>
            <div class="cols"><label>Router address<input name="host" value="${esc(c.router.host)}" placeholder="empty = not used"></label><label>SSH username<input name="user" value="${esc(c.router.user)}"></label></div>
            ${c.router.command ? `<label>Run this once on the router (ssh ${esc(c.router.user)}@${esc(c.router.host)}). It adds a key that can only read the leases, counters and open connections:<textarea class="cmd" id="cmd" readonly>${esc(c.router.command)}</textarea></label><button type="button" id="copy" class="link">📋 Copy</button>`
            : `<div class="hint">${esc(c.router.key_error || 'Save the address first: the NOC then makes its own key and shows one command for the router. No router password is asked or stored.')}</div>`}</fieldset>
        <fieldset><legend>3. AdGuard Home: domains, blocked names, clients</legend>
            <label>Address<input name="url" value="${esc(c.adguard.url)}" placeholder="http://192.168.1.1:3000 (empty = not used)"></label>
            <div class="cols"><label>Username<input name="aduser" value="${esc(c.adguard.user)}" autocomplete="off"></label>
            <label>Password<input name="adpass" type="password" autocomplete="new-password" placeholder="${c.adguard.password_set ? 'saved; empty = keep' : ''}"></label></div></fieldset>
        <button class="primary">💾 Save</button> <span id="setupMsg">${esc(message)}</span></form>`);
    const f = $('setupForm');
    if ($('copy')) $('copy').onclick = async () => {
        try { await navigator.clipboard.writeText($('cmd').value); $('copy').textContent = '✅ Copied'; }
        catch { $('cmd').select(); $('copy').textContent = 'Press Ctrl + C to copy'; }     // no clipboard on plain http
    };
    f.onsubmit = async e => {
        e.preventDefault();
        const subnets = f.nets.value.split('\n').filter(l => l.trim()).map(l => { const at = l.lastIndexOf('='); return { name: at < 0 ? '' : l.slice(0, at), cidr: l.slice(at + 1).trim() }; });
        try {
            const saved = await getJson('/api/network/setup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
                home: f.home.value.trim() ? f.home.value.split(',').map(x => x.trim()) : null, dns_servers: f.dns.value.split(/[,\s]+/).filter(Boolean), subnets, router: { host: f.host.value, user: f.user.value },
                adguard: { url: f.url.value, user: f.aduser.value, password: f.adpass.value } }) });
            showSetup(saved, '✅ Saved. The first numbers come in a few seconds.');
            for (const wait of [3, 12, 40]) setTimeout(load, wait * 1000);
        } catch (err) { $('setupMsg').textContent = '❌ ' + err.message; }
    };
}

$('settings').onclick = setup;
document.addEventListener('click', e => {
    if (e.target.closest('[data-setup]')) setup();
    if (!e.target.closest('.search')) $('results').hidden = true;
    if (!e.target.closest('.me')) document.querySelector('.me').open = false;
});
$('dlgClose').onclick = () => $('dlg').close();
$('dlg').onclick = e => { if (e.target === $('dlg')) $('dlg').close(); };
document.querySelectorAll('.side a[href^="#"]').forEach(a => a.addEventListener('click', () => {
    document.querySelectorAll('.side a').forEach(x => x.classList.toggle('on', x === a));
}));
$('range').value = range;
$('range').onchange = () => { range = $('range').value; try { localStorage.setItem('noc_net_range', range); } catch { /* private window */ } load(); };

fitScreen();
load();
setInterval(() => { if (!document.hidden) load(); }, 30000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
