/*
 * MedCare demo status -- the front end. Vanilla JS, no build step. One read-only
 * screen, redrawn every two seconds. There is nothing here to press except
 * sign-in: every step of the demo is a make target in the terminal.
 */

const $ = (s, r = document) => r.querySelector(s);

/* -------------------------------------------------- sign-in and the API
 * The page is static, on S3 behind CloudFront. config.json names the API (the
 * backend on the demo host, via CloudFront). Sign-in is Idira Identity,
 * authorization code with PKCE; the code is exchanged by the backend (the
 * tenant requires a client secret, which never reaches the browser). Every API
 * call carries the ID token. */
let cfg = { api: '' };
let timer = null;
const b64url = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes)))
  .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const randomString = () => b64url(crypto.getRandomValues(new Uint8Array(32)));
const store = (k, v) => { try { sessionStorage.setItem(k, v); } catch (_) {} };
const load = (k) => { try { return sessionStorage.getItem(k); } catch (_) { return null; } };
const forget = (k) => { try { sessionStorage.removeItem(k); } catch (_) {} };

async function signIn() {
  const auth = await (await fetch(cfg.api + '/auth/config')).json();
  const verifier = randomString(), state = randomString();
  store('pkce_verifier', verifier); store('pkce_state', state);
  const challenge = b64url(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier)));
  const url = new URL(auth.authorization_endpoint);
  Object.entries({ response_type: 'code', client_id: auth.client_id, redirect_uri: auth.redirect_uri,
    scope: 'openid profile', state, code_challenge: challenge, code_challenge_method: 'S256' })
    .forEach(([k, v]) => url.searchParams.set(k, v));
  location.assign(url.toString());
}

async function finishSignIn(params) {
  if (params.get('state') !== load('pkce_state')) throw new Error('sign-in state mismatch; try again');
  const r = await fetch(cfg.api + '/auth/token', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code: params.get('code'), code_verifier: load('pkce_verifier') }) });
  const t = await r.json();
  if (!r.ok || !t.id_token) throw new Error('sign-in failed: ' + JSON.stringify(t));
  store('id_token', t.id_token); forget('pkce_verifier'); forget('pkce_state');
  history.replaceState(null, '', location.pathname);
}

function signedOut(why) {
  forget('id_token'); clearInterval(timer);
  $('#main').innerHTML = `<h1>Sign in</h1><p class="lede">${esc(why || 'Sign in with your Idira Identity account to see the status page.')}</p>
    <button id="signin">Sign in with Idira</button>`;
  $('#signin').onclick = signIn;
}

async function getStatus() {
  try {
    const r = await fetch(cfg.api + '/api/status', { headers: { Authorization: 'Bearer ' + load('id_token') } });
    if (r.status === 401) { signedOut('Your sign-in expired. Sign in again to continue.'); return null; }
    if (!r.ok) return { error: `the status API answered HTTP ${r.status}` };
    return await r.json();
  } catch (e) {
    return { error: 'The status API is unreachable. Is the host running?' };
  }
}

/* ---------------------------------------------------------------- drawing */
const ago = (t) => (t ? `${Math.max(0, Math.round(Date.now() / 1000 - t))} s ago` : '');
const MODE = { today: ['today', 'warn'], idira: ['idira', 'good'] };
const HEALTH = { healthy: 'good', failing: 'bad', unreachable: 'bad' };

function modeBadge(mode) {
  const [label, tone] = MODE[mode] || ['unknown', ''];
  return `<span class="badge ${tone}">${esc(label)}</span>`;
}

function fingerprints(f) {
  if (!f.at) return '<p class="note warn">No fingerprints yet: the timer has not written its file.</p>';
  const rows = Object.entries(f.roles).map(([k, v]) => `<tr><td class="mono">${esc(k)}</td><td class="mono">${esc(v)}</td></tr>`).join('');
  return `<p class="dim small">As of ${esc(new Date(f.at * 1000).toLocaleTimeString())}${f.stale ? ' · <b class="bad-text">stale</b>' : ''}</p>
    <table><tr><th>Account</th><th>Fingerprint</th></tr>${rows}</table>`;
}

function clearinghouse(c, claims) {
  const job = claims ? `<p class="small"><b>Claims job:</b> ${modeBadge(claims.mode)} <span class="badge ${HEALTH[claims.health] || ''}">${esc(claims.health)}</span>
    ${esc(claims.ok ?? '—')} accepted · ${esc(claims.failed ?? '—')} failed${claims.last_ok_at ? ` · last accepted ${ago(claims.last_ok_at)}` : ''}
    ${claims.error ? `<span class="bad-text mono">${esc(claims.error)}</span>` : ''}</p>` : '';
  if (!c.reachable) return `${job}<p class="note warn">The clearinghouse is not answering.</p>`;
  const rows = c.callers.map((g) => `<tr><td class="mono">${esc(g.from)}</td><td class="mono">${esc(g.key)}${g.key === c.valid_key ? '' : ' <span class="dim">(old)</span>'}</td>
    <td class="mono small">${esc(g.agent)}</td><td class="nums">${esc(g.accepted)}</td><td class="nums ${g.refused ? 'bad-text' : ''}">${esc(g.refused)}</td><td class="small">${esc(ago(g.last_at))}</td></tr>`).join('');
  return `${job}<p class="dim small">Accepts key <span class="mono">${esc(c.valid_key)}</span> now. Its last ${esc(c.calls)} calls, by address and key fingerprint:</p>
    <div class="scroll"><table><tr><th>From</th><th>Key</th><th>User agent</th><th>Accepted</th><th>Refused</th><th>Last call</th></tr>${rows}</table></div>
    ${c.shared ? '<p class="note warn"><b>One key, more than one address.</b> Nothing in this log says which of them is MedCare.</p>' : ''}`;
}

function timeline(events) {
  if (!events.length) return '<p class="dim small">Nothing has changed since the page\'s backend started. Changes appear here as they happen.</p>';
  return `<ol class="timeline">${events.map((e) => `<li class="${esc(e.tone)}"><time>${esc(new Date(e.t * 1000).toLocaleTimeString())}</time><span>${esc(e.text)}</span></li>`).join('')}</ol>`;
}

function evidencePanel(e) {
  if (!e) return '<section class="panel"><h2>Where the answers come from</h2><p class="sub">Nothing collected yet: run <code>make questions</code>.</p></section>';
  const open = $('details.proof')?.open ? 'open' : '';
  const age = Math.round((Date.now() / 1000 - e.at) / 60);
  const when = new Date(e.at * 1000).toLocaleTimeString();
  const d = e.discover, c = e.control, g = e.govern;
  return `<section class="panel"><h2>Where the answers come from <span class="live">from Idira's services, as of ${esc(when)} (${esc(age)} min ago): make questions</span></h2>
    <details class="proof" ${open}><summary>Show what they said</summary>
    <h3>Discover: Secrets Hub's inventory</h3><div class="scroll"><table><tr><th>Store</th><th>Kind</th><th>Secrets</th><th>Onboarded</th><th>Last scan</th><th>Secrets, and who owns them</th></tr>
      ${d.stores.map((s) => `<tr><td><b>${esc(s.name)}</b></td><td>${esc(s.kind)}</td><td class="nums">${esc(s.secrets)}</td><td class="nums">${esc(s.onboarded)}</td><td class="small">${s.last_scan ? esc(new Date(s.last_scan).toLocaleString()) : '—'}</td><td class="small">${s.secrets_list.map((x) => `<div><span class="mono">${esc(x.name)}</span> · ${x.owner ? esc(x.owner) : '<b class="bad-text">no owner</b>'}</div>`).join('')}</td></tr>`).join('')}</table></div>
    ${d.other_secrets ? `<p class="small dim">${esc(d.other_secrets)} more in these stores belong to other demos on this tenant, and are not counted.</p>` : ''}
    <h3>Control: who read from Secrets Manager, last ${esc(e.window_minutes)} minutes</h3><div class="scroll"><table><tr><th>Identity</th><th>Proves who it is with</th><th>Reads</th></tr>
      ${c.readers.map((r) => `<tr><td class="mono small">${esc(r.identity)}</td><td>${esc(r.proves_with)}</td><td class="nums">${esc(r.reads)}</td></tr>`).join('')}</table></div>
    <div class="scroll"><table><tr><th>Old long-lived key</th><th>State, from IAM</th></tr>
      ${(c.old_keys || []).map((k) => `<tr><td class="mono small">${esc(k.user)}</td><td class="${k.state === 'Inactive' ? '' : 'bad-text'}">${esc(k.state)}</td></tr>`).join('')}</table></div>
    <h3>Govern: who is accountable</h3><div class="scroll"><table><tr><th>Kind</th><th>Name</th><th>Owner</th></tr>
      ${(g.accountable || []).map((x) => `<tr><td>${esc(x.kind)}</td><td class="mono small">${esc(x.name)}</td><td class="small">${x.owners.length ? x.owners.map(esc).join(', ') : '<b class="bad-text">no owner</b>'}</td></tr>`).join('')}</table></div>
    <h3>Govern: who may read what, from Secrets Manager</h3><div class="scroll"><table><tr><th>What</th><th>Who</th></tr>
      ${(g.grants || []).map((x) => `<tr><td>${esc(x.what)}</td><td class="mono small">${x.who.map(esc).join(', ') || '—'}</td></tr>`).join('')}</table></div>
    <h3>Govern: the sync policies, and the audit</h3><div class="scroll"><table><tr><th>Sync policy</th><th>Safe</th><th>State</th><th>Created by</th></tr>
      ${g.policies.map((p) => `<tr><td>${esc(p.name)}</td><td class="mono small">${esc(p.safe)}</td><td>${esc(p.state)}</td><td class="small">${esc(p.created_by)}</td></tr>`).join('')}</table></div>
      <p class="small dim">Audit records for MedCare, last ${esc(e.window_minutes)} minutes: ${Object.entries(g.by_service).map(([k, v]) => `${esc(k)} ${esc(v)}`).join(' · ')}${e.cut_short ? ' (a busy window: counted up to a limit)' : ''}</p>
    </details></section>`;
}

function draw(s) {
  if (!s) return;
  if (s.error) { $('#main').innerHTML = `<div class="note bad">${esc(s.error)}</div>`; return; }
  const open = $('details.ev')?.open;
  $('#main').innerHTML = `
    <section class="questions">${s.questions.map((q) => `<div class="question">
      <div class="q-act">${esc(q.act)}</div><p>${esc(q.text)}</p>
      <span class="badge ${{ completely: 'good', partly: 'warn' }[q.state] || 'bad'}">${esc(q.state)}</span>${q.answer ? `<p class="q-answer">${esc(q.answer)}</p>` : ''}</div>`).join('')}</section>
    ${evidencePanel(s.evidence)}
    <section class="panel"><h2>What just happened <span class="live">changes the page saw for itself</span></h2>${timeline(s.events)}</section>
    <div id="estate"></div>
    <section class="panel"><h2>The clearinghouse's log <span class="live">demo stand-in for a payer partner, not Idira</span></h2>
      ${clearinghouse(s.clearinghouse, s.workloads.find((w) => w.id === 'claims-job'))}
    </section>
    <section class="panel"><h2>EHR database passwords</h2>
      <p class="sub">A fingerprint of each account's stored password hash: it changes when the password does. Nobody sees a value.</p>
      ${fingerprints(s.fingerprints)}
    </section>
    <details class="ev" ${open ? 'open' : ''}><summary>Evidence: the calls behind this screen, and the raw response</summary>
      <pre>${s.calls.map(esc).join('\n')}</pre><pre class="raw">${esc(JSON.stringify(s, null, 2))}</pre></details>`;
  renderEstate($('#estate'), s.workloads);
}

async function refresh() { draw(await getStatus()); }

async function main() {
  try { cfg = await (await fetch('config.json', { cache: 'no-store' })).json(); } catch (_) { cfg = { api: '' }; }
  const params = new URLSearchParams(location.search);
  // A refusal from Identity comes back here. Say so: this account may not be on the
  // medcare_week app's Permissions list.
  if (params.get('error')) {
    history.replaceState(null, '', location.pathname);
    return signedOut(`Identity refused this sign-in: ${params.get('error_description') || params.get('error')}`);
  }
  if (params.get('code')) {
    try { await finishSignIn(params); } catch (e) { return signedOut(String(e)); }
    // Back to the page that asked for the sign-in.
    const back = load('return_to');
    if (back === 'rotation/') { forget('return_to'); return location.replace(back); }
  }
  // The landing page's button: straight to Identity. Signed in already, just the page.
  if (params.get('signin')) history.replaceState(null, '', location.pathname);
  if (!load('id_token')) {
    if (!params.get('signin')) return location.replace('home/');  // the landing page
    try { return await signIn(); } catch (_) { return signedOut('Sign-in is unavailable: the demo host may be stopped.'); }
  }
  await refresh();
  if (load('id_token')) timer = setInterval(refresh, 2000);
}
main();
