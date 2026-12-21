// Runs inside the NOC pages when they are shown by the desktop program (noc_desktop.py).
// Adds shares, mapped drives, Remote Desktop / SSH and alarm sounds to the normal web pages.
(() => {
    if (window.__nocDesktop) return;
    window.__nocDesktop = true;
    // After a quick change of page this can arrive before the new page has been read
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();

    function start() {
    const native = () => window.pywebview.api;
    const esc = s => { const d = document.createElement('div'); d.textContent = s == null ? '' : s; return d.innerHTML.replace(/"/g, '&quot;'); };

    const style = document.createElement('style');
    style.textContent = `
        .dk-over { position:fixed; inset:0; z-index:10050; background:rgba(0,0,0,.65); display:flex; align-items:center; justify-content:center; padding:1rem; }
        .dk-box { background:#0f172a; color:#e2e8f0; border:1px solid #334155; border-radius:14px; width:100%; max-width:560px; max-height:90vh; overflow:auto; padding:1.25rem 1.4rem; font-size:.88rem; box-shadow:0 25px 50px rgba(0,0,0,.5); }
        .dk-box h2 { font-size:1.05rem; margin:0 0 .9rem; color:#e2e8f0; }
        .dk-row { display:flex; gap:.5rem; align-items:center; padding:.5rem 0; border-top:1px solid #1e293b; }
        .dk-row b { flex:1; min-width:0; overflow-wrap:anywhere; font-weight:600; }
        .dk-box button { background:#1e293b; border:1px solid #334155; color:#e2e8f0; border-radius:8px; padding:.45rem .75rem; cursor:pointer; font-size:.82rem; white-space:nowrap; }
        .dk-box button:hover { border-color:#3b82f6; }
        .dk-box button.dk-main { background:#2563eb; border-color:#2563eb; color:#fff; }
        .dk-box input[type=text] { flex:1; min-width:0; padding:.5rem .7rem; background:#1e293b; border:1px solid #334155; border-radius:8px; color:#e2e8f0; }
        .dk-note { color:#94a3b8; font-size:.8rem; line-height:1.5; margin:0 0 .7rem; overflow-wrap:anywhere; }
        .dk-foot { display:flex; flex-wrap:wrap; gap:.5rem; justify-content:flex-end; margin-top:1rem; }
        .dk-say { min-height:1.2em; margin-top:.6rem; font-size:.82rem; overflow-wrap:anywhere; }
        .dk-toast { position:fixed; left:50%; bottom:1.5rem; transform:translateX(-50%); z-index:10060; max-width:90vw; background:#7f1d1d; color:#fff; border:1px solid #ef4444; border-radius:10px; padding:.7rem 1.1rem; font-size:.85rem; }
        .dk-corner { position:fixed; right:1rem; bottom:1rem; z-index:10000; background:#1e293b; border:1px solid #334155; color:#e2e8f0; border-radius:8px; padding:.5rem .9rem; cursor:pointer; }
        .mini-conn.dk-link { cursor:pointer; } .mini-conn.dk-link:hover { outline:1px solid #3b82f6; }`;
    document.head.appendChild(style);

    function toast(text) {
        document.querySelectorAll('.dk-toast').forEach(t => t.remove());
        const t = document.createElement('div');
        t.className = 'dk-toast';
        t.setAttribute('role', 'alert');
        t.textContent = '⚠️ ' + text;
        document.body.appendChild(t);
        setTimeout(() => t.remove(), 7000);
    }
    async function ask(name, ...args) {
        const reply = await native()[name](...args);
        if (!reply.ok) toast(reply.error);
        return reply;
    }
    function dialog(title, body) {
        document.querySelectorAll('.dk-over').forEach(o => o.remove());
        const over = document.createElement('div');
        over.className = 'dk-over';
        over.innerHTML = `<div class="dk-box" role="dialog" aria-modal="true"><h2>${esc(title)}</h2>${body}</div>`;
        over.onclick = e => { if (e.target === over || e.target.closest('[data-close]')) over.remove(); };
        document.body.appendChild(over);
        return over;
    }

    // ── Desktop menu ──
    async function desktopMenu() {
        const info = await ask('info');
        if (!info.ok) return;
        const here = info.mode === 'local';
        const box = dialog('🖥️ Desktop', `
            <p class="dk-note">${here ? 'This PC watches the servers itself, as long as this program is open.' : 'Connected to ' + esc(info.base)}<br>
                Desktop ${esc(info.version)}${here ? '<br>Data folder: ' + esc(info.data) : ''}</p>
            <div class="dk-row"><b>🔊 Alarm sound when a server goes down</b><button id="dkTest">Test</button><input type="checkbox" id="dkSound" style="width:18px;height:18px" aria-label="Alarm sound" ${info.sound ? 'checked' : ''}></div>
            <div class="dk-row"><b>⛶ Full screen (F11)</b><button id="dkFull">Switch</button></div>
            <div class="dk-row"><b>🔄 Where the servers are watched from</b><button id="dkChange">Change...</button></div>
            ${here ? '<div class="dk-row"><b>📜 Event log, server list and backups</b><button id="dkData">Open folder</button></div>' : ''}
            <div class="dk-row"><b>🚀 My programs</b><button id="dkAddTool">➕ Add...</button></div>
            <div id="dkTools"></div>
            <div class="dk-foot"><button data-close>Close</button></div>`);
        if (here) box.querySelector('#dkData').onclick = () => ask('open_data');
        const list = box.querySelector('#dkTools');
        async function showTools() {
            const reply = await ask('tools');
            if (!reply.ok) return;
            list.innerHTML = reply.tools.map((t, i) => `<div class="dk-row"><b>${esc(t.name)}${t.found ? '' : ' <span class="dk-note">(not found)</span>'}</b>
                <button class="dk-main" data-run="${i}" ${t.found ? '' : 'disabled'}>Start</button>
                <button data-drop="${i}" title="Remove from this list" aria-label="Remove ${esc(t.name)} from this list">✕</button></div>`).join('')
                || '<p class="dk-note">Add the programs you use with your servers, and start them from here.</p>';
            list.querySelectorAll('[data-run]').forEach(b => { b.onclick = () => ask('run_tool', reply.tools[b.dataset.run].name); });
            list.querySelectorAll('[data-drop]').forEach(b => { b.onclick = async () => { await ask('remove_tool', reply.tools[b.dataset.drop].name); showTools(); }; });
        }
        showTools();
        box.querySelector('#dkAddTool').onclick = async () => { await ask('add_tool'); showTools(); };
        box.querySelector('#dkTest').onclick = () => ask('alarm', true);
        box.querySelector('#dkSound').onchange = e => ask('set_sound', e.target.checked);
        box.querySelector('#dkFull').onclick = () => { box.remove(); ask('full_screen'); };
        box.querySelector('#dkChange').onclick = () => ask('change_noc');
    }
    // The button does not wait for an answer: one can get lost when the page changes right after the start
    const logout = document.querySelector('a[href="/logout"]');
    const button = document.createElement('button');
    button.textContent = '🖥️ Desktop';
    button.title = 'Settings of this program';
    button.id = 'dkMenu';
    button.className = logout ? 'btn btn-outline' : 'dk-corner';
    button.onclick = desktopMenu;
    if (logout) logout.before(button); else document.body.appendChild(button);
    ask('info').then(info => {
        if (logout && info.mode === 'local') logout.style.display = 'none';   // the window signs itself in
    });
    document.addEventListener('keydown', e => {
        if (e.key === 'F11') { e.preventDefault(); ask('full_screen'); }
        if (e.key === 'F5') { e.preventDefault(); location.reload(); }
        if (e.key === 'Escape') document.querySelectorAll('.dk-over').forEach(o => o.remove());
    });

    // ── Shares ──
    async function changeShares(server, change) {
        // Read the saved list first: the page itself only has a copy with extra status fields
        const all = await (await fetch('/api/nodes')).json();
        const index = all.findIndex(n => n.name === server.name && (n.ip || '') === server.ip);
        if (index < 0) return toast('This server is not in the list any more.');
        const node = all[index];
        node.shares = node.shares || [];
        if (!node.shares.length || node.shares[0].name) node.shares.unshift({ user: '', pass: '' });   // place of the login
        change(node.shares);
        const reply = await fetch('/api/nodes', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ index, node }) });
        if (!reply.ok) return toast('The NOC could not save that.');
        server.shares = node.shares;
        if (typeof fetchStatus === 'function') fetchStatus();
        shares(server);
    }
    function shares(server) {
        const named = (server.shares || []).filter(s => s.name);
        const box = dialog('📁 Shares on ' + server.name, `
            ${named.map((s, i) => `<div class="dk-row"><b>${esc(s.icon || '📁')} ${esc(s.name)}</b>
                <button class="dk-main" data-open="${i}">Open</button><button data-map="${i}" title="Give it a drive letter">💾 Map drive</button>
                <button data-copy="${i}" title="Copy the path of this share">📋</button>
                <button data-del="${i}" title="Remove from this list" aria-label="Remove ${esc(s.name)} from this list">✕</button></div>`).join('')}
            <div class="dk-row"><input type="text" id="dkName" placeholder="Name of a share, e.g. media" aria-label="Name of a share" spellcheck="false">
                <button class="dk-main" id="dkOpen">Open</button><button id="dkMap">💾 Map drive</button><button id="dkAdd" title="Keep it in this list">➕ Keep</button></div>
            <div class="dk-say" role="status"></div>
            <div class="dk-foot"><button id="dkAll">📂 Show everything on this server</button><button data-close>Close</button></div>`);
        const say = text => { box.querySelector('.dk-say').textContent = text; };
        const typed = () => box.querySelector('#dkName').value.trim();
        async function go(action, name) {
            if (!name) return say('Type the name of the share first.');
            const own = named.find(s => s.name === name && s.user);
            const login = own || (server.shares || []).find(s => s.user) || {};
            say('⏳ Connecting...');
            const reply = await native()[action](server.ip, name, login.user || '', login.pass || '');
            say(!reply.ok ? '⚠️ ' + reply.error : reply.drive ? `✅ ${name} is now drive ${reply.drive}` : '✅ Opened in File Explorer');
        }
        box.querySelectorAll('[data-open]').forEach(b => { b.onclick = () => go('open_share', named[b.dataset.open].name); });
        box.querySelectorAll('[data-map]').forEach(b => { b.onclick = () => go('map_drive', named[b.dataset.map].name); });
        box.querySelectorAll('[data-copy]').forEach(b => {
            b.onclick = async () => {
                const reply = await native().copy_share(server.ip, named[b.dataset.copy].name);
                say(reply.ok ? '✅ Copied: ' + reply.path : '⚠️ ' + reply.error);
            };
        });
        box.querySelectorAll('[data-del]').forEach(b => {
            b.onclick = () => changeShares(server, list => {
                const at = list.findIndex(s => s.name === named[b.dataset.del].name);
                if (at >= 0) list.splice(at, 1);
            });
        });
        box.querySelector('#dkName').onkeydown = e => { if (e.key === 'Enter') go('open_share', typed()); };
        box.querySelector('#dkOpen').onclick = () => go('open_share', typed());
        box.querySelector('#dkMap').onclick = () => go('map_drive', typed());
        box.querySelector('#dkAdd').onclick = () => {
            const name = typed();
            if (!name) return say('Type the name of the share first.');
            if (named.some(s => s.name.toLowerCase() === name.toLowerCase())) return say('That share is already in the list.');
            changeShares(server, list => list.push({ name, icon: '📁', user: '', pass: '' }));
        };
        box.querySelector('#dkAll').onclick = async () => {
            say('⏳ Connecting...');
            const reply = await native().open_share(server.ip, '', '', '');
            say(reply.ok ? '✅ Opened in File Explorer' : '⚠️ ' + reply.error);
        };
    }

    // ── Server cards: clickable connections and a Shares button ──
    const opens = ['RDP', 'SSH', 'Telnet', 'FTP', 'HTTP', 'HTTPS'];
    function dressCards() {
        if (typeof state === 'undefined' || !state.nodes) return;
        document.querySelectorAll('.mini-card:not([data-dk])').forEach(card => {
            card.dataset.dk = '1';
            const name = card.querySelector('.mini-name');
            const same = state.nodes.filter(n => n.ip === card.dataset.ip);
            const server = same.find(n => name && name.textContent.trim().endsWith(' ' + n.name)) || same[0];
            if (!server) return;
            const list = server.connections || [];
            card.querySelectorAll('.mini-conn').forEach((badge, i) => {
                const c = list[i];
                if (!c || !(c.type === 'SMB' || opens.includes(c.type))) return;
                badge.classList.add('dk-link');
                badge.title = c.type === 'SMB' ? 'Open the shares of this server' : `Open ${c.type}`;
                badge.onclick = e => {
                    e.stopPropagation();
                    if (c.type === 'SMB') shares(server); else ask('connect', c.type, server.ip, c.port);
                };
            });
            const footer = card.querySelector('.mini-footer');
            if (footer && (list.some(c => c.type === 'SMB') || (server.shares || []).some(s => s.name))) {
                const b = document.createElement('button');
                b.className = 'btn btn-sm btn-outline dk-shares';
                b.textContent = '📁 Shares';
                b.title = 'Open or map the shares of this server';
                b.onclick = () => shares(server);
                footer.prepend(b);
            }
        });
    }

    // ── Use the programs on this PC instead of a download or a link ──
    if (typeof downloadRdp === 'function') {
        window.downloadRdp = ip => {
            const server = (typeof state !== 'undefined' && state.nodes || []).find(n => n.ip === ip) || {};
            const c = (server.connections || []).find(x => x.type === 'RDP') || {};
            ask('connect', 'RDP', ip, c.port || 3389);
        };
    }
    if (typeof launchRustDesk === 'function') window.launchRustDesk = target => ask('rustdesk', target);
    const openNew = window.open.bind(window);
    window.open = (url, ...rest) => {
        const to = url ? new URL(url, location.href) : null;
        if (to && to.origin === location.origin) { ask('open_page', to.pathname + to.search); return null; }
        return openNew(url, ...rest);
    };
    document.addEventListener('click', e => {
        const link = e.target.closest && e.target.closest('a[href]');
        if (!link) return;
        const remote = /^(ssh|rdp):\/\/(.+?)(?::(\d+))?\/?$/i.exec(link.getAttribute('href'));
        if (remote) {
            e.preventDefault();
            ask('connect', remote[1].toUpperCase(), remote[2], remote[3] || 0);
        } else if (link.target === '_blank' && link.origin === location.origin) {
            e.preventDefault();
            ask('open_page', link.pathname + link.search);
        }
    }, true);

    // ── Alarm: sounds when the pop-up shows a server that was not in it before ──
    let sounded = new Set();
    function checkAlarm() {
        const now = new Set([...document.querySelectorAll('#problemPopup .pb-down b')].map(b => b.textContent));
        const fresh = [...now].some(name => !sounded.has(name));
        sounded = now;
        if (fresh) native().alarm(false);
    }
    let waiting = false;
    const look = () => { waiting = false; dressCards(); checkAlarm(); };
    new MutationObserver(() => { if (!waiting) { waiting = true; setTimeout(look, 50); } }).observe(document.body, { childList: true, subtree: true });
    look();
    }
})();
