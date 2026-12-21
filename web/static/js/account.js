// My Login (password, two-step sign-in) and People (who can sign in). Uses api, toast, openModal from dashboard.js.

const _val = id => document.getElementById(id).value;
const ROLE_TEXT = { admin: '🛡️ Administrator', viewer: '👁️ Viewer' };

async function _try(fn) {
    try { return await fn(); } catch (e) { toast('❌ ' + e.message, 'danger'); return null; }
}
const _send = (url, method, data) => _try(() => api(url, { method, body: JSON.stringify(data) }));

// ─── My Login ────────────────────────────────────────────────────────────────
async function showMyLogin() {
    const me = await _try(() => api('/api/account'));
    if (!me) return;
    const low = me.twofa && me.backup_left < 3 ? ' <b style="color:var(--yellow,#eab308);">Turn it off and on again for new ones.</b>' : '';
    openModal('👤 My Login', `
        <p style="margin-bottom:0.8rem;">Signed in as <b>${escHtml(me.name)}</b> · ${ROLE_TEXT[me.role]}${me.is_owner ? ' (owner)' : ''}</p>
        <div class="form-row"><label>Current password <span style="color:var(--text-dim);font-weight:400;">(needed for every change here)</span></label>
            <input id="ml_current" type="password" autocomplete="current-password"></div>

        <h3 class="login-part">🔐 Two-step sign-in: ${me.twofa ? 'on' : 'off'}</h3>
        <p class="login-note">${me.twofa
            ? `Signing in needs a code from your authenticator app. Backup codes left: ${me.backup_left}.${low}`
            : 'Signing in then also needs a code from an app on your phone (Google Authenticator, Microsoft Authenticator, Authy and others).'}</p>
        <button class="btn ${me.twofa ? 'btn-danger' : 'btn-success'}" onclick="${me.twofa ? 'turnOff2fa()' : 'start2fa()'}">${me.twofa ? 'Turn off' : 'Turn on'}</button>

        <h3 class="login-part">🔑 New password</h3>
        <div class="form-row"><label>New password <span style="color:var(--text-dim);font-weight:400;">(8+ characters)</span></label>
            <input id="ml_new" type="password" autocomplete="new-password"></div>
        <div class="form-row"><label>New password again</label>
            <input id="ml_new2" type="password" autocomplete="new-password"></div>
        <button class="btn btn-primary" onclick="saveMyPassword()">Change password</button>`);
}

async function saveMyPassword() {
    if (_val('ml_new') !== _val('ml_new2')) { toast('❌ The two new passwords are not the same', 'danger'); return; }
    const done = await _send('/api/account/password', 'POST', { current_pass: _val('ml_current'), new_pass: _val('ml_new') });
    if (done) { closeModal(); toast('✅ Password changed. Other devices have to sign in again.', 'success'); }
}

async function start2fa() {
    const s = await _send('/api/account/2fa/start', 'POST', { current_pass: _val('ml_current') });
    if (!s) return;
    openModal('🔐 Turn on two-step sign-in', `
        <p class="login-note">1. Open your authenticator app and ${s.qr ? 'scan this picture' : 'add an account with this key'}:</p>
        ${s.qr ? `<div class="login-qr">${s.qr}</div><p class="login-note">Cannot scan it? Type this key in the app:</p>` : ''}
        <code class="login-key" id="twofaKey">${escHtml(s.secret.match(/.{1,4}/g).join(' '))}</code>
        <p class="login-note">2. Type the 6-digit code the app shows:</p>
        <div class="form-row"><input id="ml_code" inputmode="numeric" autocomplete="one-time-code" maxlength="7"></div>`,
        [{ text: '✅ Turn on', class: 'btn-success', onclick: enable2fa }]);
    document.getElementById('ml_code').focus();
}

async function enable2fa() {
    const done = await _send('/api/account/2fa/enable', 'POST', { code: _val('ml_code') });
    if (!done) return;
    openModal('🔐 Two-step sign-in is on', `
        <p><b>Save these backup codes now.</b> They are shown only this once.</p>
        <p class="login-note">Each code signs you in one time if you do not have your phone.</p>
        <pre class="login-key" id="backupCodes">${done.backup_codes.map(escHtml).join('\n')}</pre>
        <button class="btn btn-outline" onclick="copyToClipboard(document.getElementById('backupCodes').textContent, this)">📋 Copy</button>`);
}

async function turnOff2fa() {
    if (!_val('ml_current')) { toast('❌ Type your current password first', 'danger'); return; }
    if (!confirm('Turn off two-step sign-in? Only your password protects your login then.')) return;
    const done = await _send('/api/account/2fa/disable', 'POST', { current_pass: _val('ml_current') });
    if (done) { toast('Two-step sign-in is off', 'warning'); showMyLogin(); }
}

// ─── People ──────────────────────────────────────────────────────────────────
let _people = [];

async function showPeople() {
    const list = await _try(() => api('/api/users'));
    if (!list) return;
    _people = list;
    const rows = list.map((u, i) => `<tr>
        <td><b>${escHtml(u.name)}</b>${u.is_me ? ' (you)' : ''}</td>
        <td>${u.is_owner ? '👑 Owner' : ROLE_TEXT[u.role]}</td>
        <td>${u.twofa ? '🔐 On' : 'Off'}</td>
        <td>${u.is_me || u.is_owner ? '' : `<button class="btn btn-sm btn-outline" onclick="editPerson(${i})">✏️ Edit</button>
            <button class="btn btn-sm btn-danger" onclick="deletePerson(${i})">🗑️ Delete</button>`}</td></tr>`).join('');
    openModal('👥 People', `
        <table class="people-table"><thead><tr><th>Username</th><th>Role</th><th>Two-step</th><th></th></tr></thead><tbody>${rows}</tbody></table>
        <h3 class="login-part">➕ Add a person</h3>
        <div class="form-row"><label>Username</label><input id="pp_name" autocomplete="off" maxlength="40"></div>
        <div class="form-row"><label>First password <span style="color:var(--text-dim);font-weight:400;">(8+ characters; they can change it in My Login)</span></label>
            <input id="pp_pass" type="password" autocomplete="new-password"></div>
        <div class="form-row"><label>Role</label>${_roleSelect('viewer')}</div>`,
        [{ text: '➕ Add', class: 'btn-success', onclick: addPerson }]);
}

function _roleSelect(role) {
    return `<select id="pp_role">
        <option value="viewer"${role === 'viewer' ? ' selected' : ''}>Viewer: can look at everything, cannot change or run anything</option>
        <option value="admin"${role === 'admin' ? ' selected' : ''}>Administrator: can do everything, also add people</option></select>`;
}

async function addPerson() {
    const done = await _send('/api/users', 'POST', { name: _val('pp_name'), password: _val('pp_pass'), role: _val('pp_role') });
    if (done) { toast('✅ Login added', 'success'); showPeople(); }
}

function editPerson(i) {
    const u = _people[i];
    openModal(`✏️ ${escHtml(u.name)}`, `
        <div class="form-row"><label>Role</label>${_roleSelect(u.role)}</div>
        <div class="form-row"><label>New password <span style="color:var(--text-dim);font-weight:400;">(leave empty to keep the current one)</span></label>
            <input id="pp_pass" type="password" autocomplete="new-password"></div>
        ${u.twofa ? `<label class="login-check"><input type="checkbox" id="pp_reset"> Turn off their two-step sign-in (lost phone)</label>` : ''}`,
        [{ text: '💾 Save', class: 'btn-success', onclick: async () => {
            const done = await _send('/api/users', 'PUT', { id: u.id, role: _val('pp_role'), password: _val('pp_pass'),
                reset_2fa: !!document.getElementById('pp_reset')?.checked });
            if (done) { toast('✅ Saved', 'success'); showPeople(); }
        } }]);
}

async function deletePerson(i) {
    if (!confirm(`Delete the login "${_people[i].name}"? They are signed out right away.`)) return;
    if (await _send('/api/users', 'DELETE', { id: _people[i].id })) { toast('Login deleted', 'success'); showPeople(); }
}
