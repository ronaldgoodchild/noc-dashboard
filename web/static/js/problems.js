// Pop-up for outages, nearly full disks and busy servers, shared by the Overview and the console.
// "Got it" hides a problem in this browser until it is solved and comes back (or a disk gets 2% fuller).
const PB_KEY = 'noc_seen_problems';

function pbEsc(s) { const d = document.createElement('div'); d.textContent = s == null ? '' : s; return d.innerHTML; }

function problemLine(p) {
    if (p.kind === 'disk') {
        return `<span class="pb-icon">💾</span><b>${pbEsc(p.name)}</b><span class="pb-what">LOW DISK SPACE: ${p.used_pct}% full${p.free_gb != null ? `, ${p.free_gb} GB left` : ''}</span>`;
    }
    if (p.kind === 'load') {
        return `<span class="pb-icon">🔥</span><b>${pbEsc(p.name)}</b><span class="pb-what">HIGH LOAD: ${pbEsc(p.metric)} at ${p.value}% for ${p.minutes} min</span>`;
    }
    if (p.kind === 'cert') {
        return `<span class="pb-icon">🔐</span><b>${pbEsc(p.name)}</b><span class="pb-what">CERTIFICATE ${p.days < 0 ? 'HAS EXPIRED' : `ENDS IN ${p.days} DAY${p.days === 1 ? '' : 'S'}`}</span>`;
    }
    const m = p.minutes;
    const ago = m == null ? '' : m < 1 ? ', just now' : m < 60 ? `, for ${m} min` : m < 2880 ? `, for ${Math.floor(m / 60)} h ${m % 60} min` : `, since ${p.since}`;
    return `<span class="pb-icon">🔴</span><b>${pbEsc(p.name)}</b><span class="pb-what">DOWN${ago}${p.reason ? `: ${pbEsc(p.reason)}` : ''}</span><span class="pb-dim">${pbEsc(p.group)} · ${pbEsc(p.ip)}</span>`;
}

function pbSeen() { try { return JSON.parse(localStorage.getItem(PB_KEY)) || {}; } catch { return {}; } }
function pbSave(seen) { try { localStorage.setItem(PB_KEY, JSON.stringify(seen)); } catch { /* private window */ } }

function showProblemPopup(problems) {
    problems = problems || [];
    // Forget solved problems, so the same one pops up again next time
    const seen = pbSeen(), now = new Set(problems.map(p => p.id));
    Object.keys(seen).forEach(id => { if (!now.has(id)) delete seen[id]; });
    pbSave(seen);

    const fresh = problems.filter(p => p.confirmed && (!(p.id in seen) || (p.kind === 'disk' && p.used_pct >= seen[p.id] + 2)));
    let box = document.getElementById('problemPopup');
    if (!fresh.length) { if (box) box.remove(); return; }
    const isNew = !box;
    if (isNew) {
        box = document.createElement('div');
        box.id = 'problemPopup';
        box.className = 'pb-overlay';
        box.innerHTML = `<div class="pb-popup" role="alertdialog" aria-modal="true" aria-labelledby="pbTitle">
            <div class="pb-popup-title" id="pbTitle"></div><div class="pb-popup-list"></div>
            <div class="pb-popup-foot"><button class="btn btn-primary" id="pbOk">✔ Got it</button></div></div>`;
        document.body.appendChild(box);
    }
    const count = kind => fresh.filter(p => p.kind === kind).length;
    const down = count('down'), disk = count('disk'), load = count('load'), cert = count('cert');
    box.querySelector('.pb-popup').classList.toggle('pb-only-disk', !down);
    document.getElementById('pbTitle').textContent = '🚨 ' + [down ? `${down} server${down > 1 ? 's' : ''} down` : '', disk ? 'Low disk space' : '', load ? 'High load' : '', cert ? 'Certificate ends soon' : ''].filter(Boolean).join(' · ');
    box.querySelector('.pb-popup-list').innerHTML = fresh.map(p => `<div class="pb-row pb-${p.kind}">${problemLine(p)}</div>`).join('');
    document.getElementById('pbOk').onclick = () => {
        const s = pbSeen();
        fresh.forEach(p => { s[p.id] = p.kind === 'disk' ? p.used_pct : 1; });
        pbSave(s);
        box.remove();
    };
    if (isNew) document.getElementById('pbOk').focus();
}
