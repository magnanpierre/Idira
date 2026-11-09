/*
 * The rotation scene. Vanilla JS, no build step. Everything here is read from the application and
 * the database: the page starts nothing, and works out the order of events only from what it saw.
 */
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const load = (k) => { try { return sessionStorage.getItem(k); } catch (_) { return null; } };
const store = (k, v) => { try { sessionStorage.setItem(k, v); } catch (_) {} };
const clock = (t) => new Date(t * 1000).toLocaleTimeString();

let cfg = {}, before = null, beats = [], story = null, timer = null, archOpen = true;

// What really runs. Keep this true to tenant/secretshub.py, tenant/privilegecloud.py and docs/ARCHITECTURE.md.
const OWNERS = { idira: 'Idira', aws: 'AWS', demo: 'MedCare demo' };
const PATHS = [
  { label: 'The password changes', chain: [
    ['Privilege Cloud', 'The system of record. Here, a person asks for the change', 'idira'],
    ['a job'],
    ['Connector', "Secrets Rotation Service, on MedCare's Windows host. No inbound access", 'idira'],
    ['ALTER USER, over the private network'],
    ['EHR database', 'The old password stops working now', 'demo'],
  ] },
  { label: 'The new value reaches the application', chain: [
    ['Privilege Cloud', 'Holds the new password', 'idira'],
    ['a sync policy, for this safe'],
    ['Secrets Hub', 'Pushes it through a role in the AWS account, not a stored key', 'idira'],
    ['the new value', 'good'],
    ['AWS Secrets Manager', 'Telehealth changes nothing: it still looks here', 'aws'],
    ['read on each connection'],
    ['Telehealth', 'Reads the EHR table again, with no restart', 'demo'],
  ] },
];

function architecture() {
  const row = (path) => `<div class="path-label">${esc(path.label)}</div><ol class="path">${path.chain.map(([title, text, kind]) => (kind
    ? `<li class="node ${kind}"><b>${esc(title)}</b><span>${esc(text)}</span><i>${OWNERS[kind]}</i></li>`
    : `<li class="link ${text || ''}"><span>${esc(title)}</span></li>`)).join('')}</ol>`;
  return `<details class="arch" ${archOpen ? 'open' : ''}><summary>What really happens</summary>
    ${PATHS.map(row).join('')}
    <ul class="sources">
      <li><b>Why it goes down:</b> the first row finishes before the second. Until the new value is in AWS, telehealth keeps presenting the old password, and the database refuses it. Measured: under a minute.</li>
      <li><b>How telehealth reads AWS:</b> no stored key. Its SPIFFE identity from Secure Workload Access is exchanged at Idira Secrets Manager for 15-minute AWS credentials.</li>
      <li><b>Why a pair means no outage:</b> a rotation changes one account at a time. With two accounts, telehealth's own code fails over to the other until the sync arrives. The product's dual-account feature is not configured here. <code>make rotation-reset</code> turns that on.</li>
    </ul></details>`;
}

// One rotation, as it was seen: the first of each of these, then how long it all took.
function follow(now) {
  const t = now.telehealth;
  if (!before || !t || !before.telehealth) return;
  if (now.fingerprint && before.fingerprint && now.fingerprint !== before.fingerprint) {
    story = { changed: now.at, oldWritten: t.aws_written_at, down: null, written: null, up: null };
  }
  if (!story) return;
  if (!story.down && t.failed > before.telehealth.failed) story.down = now.at;
  if (!story.written && t.aws_written_at && t.aws_written_at !== story.oldWritten) story.written = t.aws_written_at;
  if (story.down && !story.up && t.ok > before.telehealth.ok && t.last_ok_at > story.down) story.up = now.at;
}

function storyPanel() {
  if (!story) {
    return `<section class="panel howto"><h2>Waiting for a rotation</h2>
      <p class="sub">Change the password of <b>ehr_tele_a</b> in Privilege Cloud, in the safe MedCare-EHR-Telehealth, or run <code>make rotation-go</code>. Then watch.</p>
      <p class="sub">This scene needs telehealth on one account: <code>make rotation-scene</code>. On its pair of accounts it fails over, and nothing fails at all: <code>make rotation-reset</code>.</p>
      <p class="sub">Nothing here after a minute? The change may have failed in Privilege Cloud, which would leave this page unchanged. Check the account's status there. <code>make rotation-repair</code> resets it.</p></section>`;
  }
  const took = (a, b) => (a && b ? `${Math.round(b - a)} s later` : '');
  const row = (time, text, after) => (time ? `<li><time>${esc(clock(time))}</time><span>${text}</span><b class="took">${after}</b></li>` : '');
  return `<section class="panel"><h2>This rotation, as it was seen</h2><ol class="steps-done">
    ${row(story.changed, 'The password changed in the database: Privilege Cloud rotated it', '')}
    ${row(story.down, "Telehealth's visits start failing: AWS still holds the old value", took(story.changed, story.down))}
    ${row(story.written, 'Secrets Hub wrote the new value to AWS Secrets Manager', took(story.changed, story.written))}
    ${row(story.up, 'Telehealth read it and recovered, with no restart', took(story.changed, story.up))}
    ${story.up || story.down ? '' : '<li><span class="dim">Nothing has failed yet. If nothing does, telehealth is on its pair of accounts.</span></li>'}
  </ol></section>`;
}

function draw(now) {
  const t = now?.telehealth;
  const down = t && t.last_error_at && (!t.last_ok_at || t.last_error_at > t.last_ok_at);
  const fresh = t && t.aws_written_at;
  $('#main').innerHTML = `
    <h1>Rotate a password, under load</h1>
    <p class="lede">Telehealth reads the EHR table every few seconds. Its password comes from AWS Secrets Manager. Privilege Cloud rotates it, and Secrets Hub syncs it.</p>
    <div class="state ${!t ? 'unknown' : down ? 'down' : ''}"><b>${!t ? 'No answer from telehealth' : down ? 'Telehealth is failing' : 'Telehealth is reading the table'}</b>
      <span>${!t ? 'Is the host running?' : down ? esc(t.last_error) : `as ${esc(t.db_user)}`}</span></div>
    <section class="panel"><h2>Every visit <span class="live">newest on the right</span></h2><div class="beat" role="img" aria-label="Recent visits, green for read and red for failed">${beats.map((b) => `<i class="${b ? '' : 'bad'}"></i>`).join('')}</div>
      <p class="small dim">${t ? `${esc(t.ok)} read · <b class="${t.failed ? 'bad-text' : ''}">${esc(t.failed)}</b> failed, since it started` : ''}</p></section>
    <div class="facts">
      <div class="fact ${story && !story.up ? 'changed' : ''}"><div class="k">The password in the database</div><div class="v">${esc(now?.fingerprint || '—')}</div><div class="s">A fingerprint of its hash, never the password</div></div>
      <div class="fact ${story?.written && !story.up ? 'changed' : ''}"><div class="k">The value in AWS, written at</div><div class="v">${fresh ? esc(clock(fresh)) : '—'}</div><div class="s">From the secret telehealth last read</div></div>
      <div class="fact"><div class="k">Account</div><div class="v">${esc(now?.account || '—')}</div><div class="s">Safe MedCare-EHR-Telehealth</div></div>
    </div>
    ${storyPanel()}
    ${architecture()}`;
  $('.arch').ontoggle = () => { archOpen = $('.arch').open; };
}

async function tick() {
  let now = null;
  try {
    const r = await fetch(`${cfg.api}/api/rotation`, { headers: { Authorization: `Bearer ${load('id_token')}` } });
    if (r.status === 401) return location.assign('../?signin=1');
    if (r.ok) now = await r.json();
  } catch (_) { /* the page says there is no answer */ }
  if (now?.telehealth && before?.telehealth) {
    const fresh = [...Array(Math.max(0, now.telehealth.ok - before.telehealth.ok)).fill(true), ...Array(Math.max(0, now.telehealth.failed - before.telehealth.failed)).fill(false)];
    beats = [...beats, ...fresh].slice(-120);
  }
  if (now) follow(now);
  draw(now);
  if (now) before = now;
}

async function main() {
  if (!load('id_token')) { store('return_to', 'rotation/'); return location.assign('../?signin=1'); }
  try { cfg = await (await fetch('../config.json', { cache: 'no-store' })).json(); } catch (_) { cfg = {}; }
  await tick();
  timer = setInterval(tick, 2000);
}
main();
