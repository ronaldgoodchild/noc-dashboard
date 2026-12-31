// World map of the Network page: a dot for every country the network connected to in the last day,
// lines from home, the newest one highlighted. Uses the helpers of network.js.
const MAP_URL = 'https://cdn.jsdelivr.net/npm/world-atlas@2.0.2/countries-110m.json';     // Natural Earth, public domain
const MAP_SUM = 'sha256-JRbJFYZ8e68Y3exyeuxGwxVUGgfPs9eaZVmwXV6U7ug=';

// Roughly the middle of every country: latitude, longitude
const MIDDLE = Object.fromEntries((
    'AD42.5,1.6 AE24,54 AF34,66 AG17.1,-61.8 AI18.2,-63.1 AL41,20 AM40,45 AO-12,18 AQ-78,0 AR-34,-64 AS-14.3,-170.7 AT47.5,14 AU-25,134 AW12.5,-70 AX60.2,20 AZ40.3,47.7 '
    + 'BA44,18 BB13.2,-59.5 BD24,90 BE50.6,4.6 BF12.5,-1.5 BG42.7,25.4 BH26,50.6 BI-3.4,29.9 BJ9.5,2.3 BL17.9,-62.8 BM32.3,-64.8 BN4.5,114.7 BO-17,-65 BQ12.2,-68.3 BR-10,-53 BS24.5,-76 BT27.5,90.4 BW-22,24 BY53.5,28 BZ17.2,-88.6 '
    + 'CA57,-106 CC-12.2,96.8 CD-3,23.5 CF6.7,20.9 CG-0.7,15 CH46.8,8.2 CI7.6,-5.5 CK-21.2,-159.8 CL-33,-71 CM5.5,12.5 CN35,104 CO4,-73 CR10,-84 CU21.6,-79 CV15.1,-23.7 CW12.2,-69 CX-10.5,105.6 CY35,33 CZ49.8,15.5 '
    + 'DE51,10 DJ11.7,42.6 DK56,9.5 DM15.4,-61.4 DO18.8,-70.5 DZ28,2.6 EC-1.5,-78.5 EE58.7,25.5 EG26.5,30 EH24.5,-13 ER15.3,38.9 ES40,-3.7 ET9,39.5 FI64,26 FJ-17.8,178 FK-51.8,-59.5 FM6.9,158.2 FO62,-6.9 FR46.6,2.4 '
    + 'GA-0.7,11.7 GB53.5,-1.8 GD12.1,-61.7 GE42,43.5 GF4,-53 GG49.5,-2.6 GH7.9,-1.2 GI36.1,-5.3 GL72,-41 GM13.4,-15.4 GN10.4,-10.8 GP16.2,-61.5 GQ1.6,10.4 GR39.3,22.5 GT15.7,-90.3 GU13.4,144.8 GW12,-15 GY4.8,-58.9 '
    + 'HK22.3,114.2 HN14.8,-86.6 HR45.4,16 HT19,-72.6 HU47.2,19.4 ID-2,118 IE53.2,-8 IL31.4,35 IM54.2,-4.5 IN22.5,79 IO-7.3,72.4 IQ33,43.7 IR32.5,54.3 IS65,-18.6 IT42.8,12.6 JE49.2,-2.1 JM18.1,-77.3 JO31.2,36.8 JP36.5,138.5 '
    + 'KE0.5,37.9 KG41.5,74.6 KH12.7,105 KI1.4,173 KM-11.9,43.7 KN17.3,-62.7 KP40.2,127 KR36.4,127.9 KW29.3,47.6 KY19.3,-81.3 KZ48,67 LA18.5,103.8 LB33.9,35.9 LC13.9,-61 LI47.2,9.5 LK7.6,80.7 LR6.4,-9.3 LS-29.6,28.2 LT55.3,23.9 LU49.8,6.1 LV56.9,24.9 LY27,18 '
    + 'MA31.8,-7 MC43.7,7.4 MD47.2,28.5 ME42.8,19.2 MF18.1,-63.1 MG-19.4,46.7 MH7.1,171.1 MK41.6,21.7 ML17.3,-3.5 MM21,96.5 MN46.8,103 MO22.2,113.5 MP15.2,145.7 MQ14.6,-61 MR20.3,-10.3 MS16.7,-62.2 MT35.9,14.4 MU-20.3,57.6 MV3.2,73.2 MW-13.2,34.3 MX23.9,-102.5 MY3.8,102 MZ-17.3,35.5 '
    + 'NA-22.1,17.2 NC-21.3,165.7 NE17.4,9.4 NF-29,168 NG9.6,8.1 NI12.9,-85 NL52.2,5.4 NO61.5,9 NP28.2,83.9 NR-0.5,166.9 NU-19.1,-169.9 NZ-41.5,172.8 OM20.6,56.1 PA8.5,-80.1 PE-9.2,-75 PF-17.7,-149.4 PG-6.5,145.2 PH12,122.9 PK30,69.4 PL52,19.3 PM46.9,-56.3 PR18.2,-66.5 PS31.9,35.2 PT39.6,-8 PW7.5,134.6 PY-23.2,-58.4 '
    + 'QA25.3,51.2 RE-21.1,55.5 RO45.9,25 RS44.2,20.8 RU58,60 RW-2,29.9 SA24,44.5 SB-9.3,160 SC-4.7,55.5 SD16,30 SE61,15 SG1.3,103.8 SH-16,-5.7 SI46.1,14.8 SK48.7,19.5 SL8.6,-11.8 SM43.9,12.5 SN14.4,-14.5 SO5,46 SR4.1,-55.9 SS7.3,30.3 ST0.2,6.6 SV13.7,-88.9 SX18,-63.1 SY35,38.5 SZ-26.6,31.5 '
    + 'TC21.8,-71.8 TD15.4,18.7 TG8.5,1 TH15.1,101 TJ38.5,71 TK-9.2,-171.8 TL-8.8,125.8 TM39.1,59.4 TN34.1,9.6 TO-21.2,-175.2 TR39,35.2 TT10.4,-61.3 TV-7.5,178.7 TW23.8,121 TZ-6.3,34.8 UA49,31.4 UG1.3,32.4 US39.5,-98.5 UY-32.8,-56 UZ41.8,63.1 '
    + 'VA41.9,12.5 VC13.2,-61.2 VE7.1,-66.2 VG18.4,-64.6 VI18.1,-64.8 VN16.2,107.5 VU-16.2,167.7 WF-13.8,-177.2 WS-13.8,-172.1 XK42.6,20.9 YE15.9,47.6 YT-12.8,45.2 ZA-29,25 ZM-13.5,27.8 ZW-19,29.9'
).split(' ').map(t => [t.slice(0, 2), t.slice(2).split(',').map(Number)]));

const TOP = 80, BOTTOM = -57, STEP = 2;                 // the part of the world that is drawn, and degrees per dot
let vpn = localStorage.getItem('mapVpn') !== 'off';              // show the checks of Tailscale and other VPNs too
let land = null, landError = false, spots = [], chosen = null, route = null;
let names = null;
try { names = new Intl.DisplayNames(['en'], { type: 'region' }); } catch { /* old browser: the code is shown */ }
const countryName = code => { try { return names && code ? names.of(code) : code || 'unknown'; } catch { return code; } };
const ago = t => { const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60)); return m < 2 ? 'just now' : m < 60 ? m + ' min ago' : Math.round(m / 60) + ' h ago'; };
const SERVICES = { 21: 'FTP', 22: 'SSH', 25: 'mail', 53: 'DNS', 80: 'web', 123: 'clock', 443: 'web', 465: 'mail', 587: 'mail', 853: 'DNS', 993: 'mail', 3478: 'calls', 5223: 'push', 5228: 'push', 8883: 'smart home', 41641: 'Tailscale', 51820: 'VPN' };

// The outline file (TopoJSON) as dots: every country is a list of rings, a dot is on land when it is inside one
async function loadLand() {
    const r = await fetch(MAP_URL, { integrity: MAP_SUM });
    const topo = await r.json(), { scale, translate } = topo.transform;
    const arcs = topo.arcs.map(arc => { let x = 0, y = 0; return arc.map(([dx, dy]) => [(x += dx) * scale[0] + translate[0], (y += dy) * scale[1] + translate[1]]); });
    // Russia and Fiji cross the edge of the map: go on past 180 degrees instead of jumping to the other side
    const ring = list => { let turn = 0, last = null; return list.flatMap(i => i < 0 ? [...arcs[~i]].reverse() : arcs[i]).map(([x, y]) => {
        if (last !== null && Math.abs(x - last) > 180) turn += x < last ? 360 : -360;
        last = x; return [x + turn, y];
    }); };
    const inside = ([px, py], points) => {
        let hit = false;
        for (let i = 0, j = points.length - 1; i < points.length; j = i++) {
            const [ax, ay] = points[i], [bx, by] = points[j];
            if ((ay > py) !== (by > py) && px < (bx - ax) * (py - ay) / (by - ay) + ax) hit = !hit;
        }
        return hit;
    };
    const shapes = topo.objects.countries.geometries.flatMap((g, n) => (g.type === 'Polygon' ? [g.arcs] : g.arcs || []).map(poly => {
        const rings = poly.map(ring), xs = rings[0].map(p => p[0]), ys = rings[0].map(p => p[1]);
        return { n, rings, x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
    }));
    const at = p => (shapes.find(s => p[0] >= s.x0 && p[0] <= s.x1 && p[1] >= s.y0 && p[1] <= s.y1 && s.rings.filter(r => inside(p, r)).length % 2) || { n: -1 }).n;
    const which = ([x, y]) => Math.max(at([x, y]), at([x + 360, y]), at([x - 360, y]));
    const dots = [];
    for (let lat = TOP - 1; lat > BOTTOM; lat -= STEP) for (let lon = -179; lon < 180; lon += STEP) { const n = which([lon, lat]); if (n >= 0) dots.push([lon, lat, n]); }
    land = { dots, of: Object.fromEntries(Object.entries(MIDDLE).map(([code, [lat, lon]]) => [code, which([lon, lat])])) };
}

function drawMap() {
    const canvas = $('worldMap'), box = $('mapBox'), m = D && D.map, shape = (TOP - BOTTOM) / 360;
    if (!m || !box.clientWidth) return;
    const w = Math.floor(isFit() ? Math.min(box.clientWidth, box.clientHeight / shape) : box.clientWidth), h = Math.round(w * shape), ratio = window.devicePixelRatio || 1;
    canvas.width = w * ratio; canvas.height = h * ratio; canvas.style.width = w + 'px'; canvas.style.height = h + 'px';
    const c = canvas.getContext('2d'), at = (lat, lon) => [(lon + 180) / 360 * w, (TOP - lat) / (TOP - BOTTOM) * h];
    c.scale(ratio, ratio);
    const places = (vpn ? m.places : m.browsing).filter(p => MIDDLE[p.country]), newest = places[0], home = m.home && at(...m.home);
    const lit = new Set(land ? places.map(p => land.of[p.country]).filter(n => n >= 0) : []), hot = land && newest ? land.of[newest.country] : -1;
    const size = Math.max(1, w / 360 * STEP * 0.36);
    for (const [lon, lat, n] of land ? land.dots : []) {
        c.fillStyle = n === hot ? '#22e39a' : lit.has(n) ? '#4db8ff' : '#356c9e';
        c.beginPath(); c.arc(...at(lat, lon), size, 0, 7); c.fill();
    }
    const curve = (a, b, color, width, dash = []) => {
        const lift = Math.min(h * 0.35, Math.hypot(b[0] - a[0], b[1] - a[1]) * 0.28);
        c.strokeStyle = color; c.lineWidth = width; c.setLineDash(dash);
        c.beginPath(); c.moveTo(...a); c.quadraticCurveTo((a[0] + b[0]) / 2, Math.max(2, (a[1] + b[1]) / 2 - lift), ...b); c.stroke(); c.setLineDash([]);
    };
    spots = places.map(p => ({ ...p, xy: at(...MIDDLE[p.country]) }));
    for (const s of [...spots].reverse()) {                          // the newest is drawn last, on top
        const first = s.country === newest.country, picked = s.country === chosen, hours = (Date.now() / 1000 - s.began) / 3600;
        const color = first ? '#22e39a' : picked ? '#ffd166' : '#22d3ee', fade = first || picked ? 1 : Math.max(0.25, 0.85 - hours / 30);
        c.globalAlpha = fade;
        if (first || picked) { c.shadowColor = color; c.shadowBlur = 10; }
        if (home) curve(home, s.xy, color, first || picked ? 2 : 1);
        c.fillStyle = color; c.beginPath(); c.arc(...s.xy, first ? 5 : 3.5, 0, 7); c.fill();
        c.shadowBlur = 0; c.globalAlpha = 1;
    }
    if (route) {
        const stops = route.hops.map(x => x.country).filter((x, i, all) => MIDDLE[x] && x !== all[i - 1]).map(x => at(...MIDDLE[x]));
        if (home) stops.unshift(home);
        stops.forEach((s, i) => { if (i) curve(stops[i - 1], s, '#ffd166', 2, [5, 4]); });
    }
    if (home) { c.fillStyle = '#fff'; c.beginPath(); c.arc(...home, 4, 0, 7); c.fill(); c.strokeStyle = '#1e9bff'; c.lineWidth = 2; c.stroke(); }
    const pulse = $('pulse'), spot = spots[0];
    pulse.hidden = !spot;
    if (spot) { pulse.style.left = spot.xy[0] + 'px'; pulse.style.top = spot.xy[1] + 'px'; }
}

const deviceName = ip => { const d = D.devices.find(x => x.ip === ip); return d && label(d) !== 'no name' ? label(d) : ip.includes(':') ? 'IPv6 device' : ip; };

function renderMap() {
    const m = D.map, places = vpn ? m.places : m.browsing, ready = m.connected && m.list;
    $('mapSide').hidden = !m.total; $('mapOff').hidden = ready && !!m.total;
    $('mapOff').innerHTML = !m.connected ? (D.router ? off('Connections', 'The router still has the command of an older version. Run the new one from the settings.') : need('Connections', 'router'))
        : !m.list ? `<div class="off"><b>One thing is missing: the list of countries</b><span>It stays on the NOC, so your addresses are not sent to a look-up service. About 5 MB from <a href="https://db-ip.com/db/download/ip-to-country-lite" target="_blank" rel="noopener">db-ip.com</a>, free under the CC BY 4.0 licence.</span><button type="button" id="getList">⬇️ Download the list</button><span id="listMsg"></span></div>`
            : m.total ? '' : '<div class="off">No connections seen yet. The router is asked every minute.</div>';
    const now = places[0];
    $('mapNow').innerHTML = now ? `Newest: <b class="good">${esc(countryName(now.country))}</b>, ${ago(now.began)} · ${places.length} ${places.length === 1 ? 'country' : 'countries'} in 24 h${m.home ? '' : ' · <button type="button" class="link" data-setup>set home for the lines</button>'}` : '';
    $('mapNote').innerHTML = (landError ? 'The outline of the map could not be loaded from the jsDelivr CDN. ' : '')
        + (!m.total ? '' : 'Where the server is, not who owns it: big sites often answer from a nearby country, and a VPN shows only its own exit.')
        + (m.list ? ` Countries: <a href="https://db-ip.com" target="_blank" rel="noopener">IP Geolocation by DB-IP</a>, saved ${esc(m.list)}. <button type="button" class="link" id="getList">Update</button> <span id="listMsg"></span>` : '');
    $('mapVpn').checked = !vpn;
    $('mapPlaces').innerHTML = places.slice(0, 40).map(p => `<button type="button" class="place${p.country === chosen ? ' on' : ''}" data-country="${esc(p.country)}" title="${p.devices} device${p.devices === 1 ? '' : 's'}, ${p.addresses} address${p.addresses === 1 ? '' : 'es'}">${esc(countryName(p.country))} <b>${p.addresses}</b></button>`).join('');
    const rows = m.recent.filter(r => (vpn || !r.vpn) && (!chosen || r.country === chosen)).slice(0, isFit() ? 60 : 9);
    $('mapRecent').innerHTML = `<table><tr><th>When</th><th>Device</th><th>To</th><th>Country</th><th>For</th></tr>${rows.map(r =>
        `<tr><td>${ago(r.began)}</td><td title="${esc(r.device)}">${esc(deviceName(r.device))}</td><td title="${esc(r.ip)}"><button type="button" class="link" data-route="${esc(r.ip)}" title="Show the way to ${esc(r.ip)}">${esc(r.site || r.ip)}</button></td><td title="${esc(countryName(r.country))}">${esc(countryName(r.country))}</td><td>${r.in ? tag('from outside', 'warn') : esc(SERVICES[r.port] || (r.port ? 'port ' + r.port : '—'))}</td></tr>`).join('')
        || '<tr><td colspan="5">Nothing among the newest connections.</td></tr>'}</table>`;
    drawMap();
}

function renderRoute(text) {
    $('mapRoute').hidden = !text;
    $('mapRoute').innerHTML = text ? text + ' <button type="button" class="link" id="routeOff">Clear</button>' : '';
}

async function showRoute(ip) {
    route = null; renderRoute(`Looking for the way to ${esc(ip)}… this can take a minute.`); drawMap();
    try {
        route = await getJson('/api/network/route', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ host: ip }) });
        renderRoute(`<b>Way to ${esc(ip)}</b>, ${route.hops.length} steps: ${route.hops.map(x => x.ip ? `<span title="${esc(x.ip)}">${esc(x.country ? countryName(x.country) : D.devices.some(d => d.ip === x.ip) ? 'home' : 'private')}</span>` : '<span title="no answer">?</span>').join(' › ')}<small> Steps in between are a rough guess.</small>`);
    } catch (e) { renderRoute('❌ ' + esc(e.message)); }
    drawMap();
}

$('mapVpn').onchange = e => { vpn = !e.target.checked; localStorage.setItem('mapVpn', vpn ? 'on' : 'off'); chosen = null; renderMap(); };
$('p-map').addEventListener('click', async e => {
    const place = e.target.closest('[data-country]'), way = e.target.closest('[data-route]');
    if (place) { chosen = chosen === place.dataset.country ? null : place.dataset.country; renderMap(); }
    if (way) showRoute(way.dataset.route);
    if (e.target.id === 'routeOff') { route = null; renderRoute(''); drawMap(); }
    if (e.target.id === 'getList') {
        e.target.disabled = true; $('listMsg').textContent = 'Downloading…';
        try { await getJson('/api/network/countries', { method: 'POST' }); await load(); }
        catch (err) { e.target.disabled = false; $('listMsg').textContent = '❌ ' + err.message; }
    }
});
const near = e => spots.find(s => Math.hypot(s.xy[0] - e.offsetX, s.xy[1] - e.offsetY) < 14);
$('worldMap').onmousemove = e => { const s = near(e); $('worldMap').title = s ? `${countryName(s.country)}: ${s.addresses} addresses, ${s.devices} devices, ${ago(s.began)}` : ''; $('worldMap').style.cursor = s ? 'pointer' : ''; };
$('worldMap').onclick = e => { const s = near(e); chosen = s && s.country !== chosen ? s.country : null; renderMap(); };
new ResizeObserver(() => drawMap()).observe($('mapBox'));
loadLand().catch(() => { landError = true; }).then(() => { if (D) renderMap(); });
