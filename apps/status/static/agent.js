/*
 * MedCare's agent, with and without Idira. Vanilla JS, no build step. The same model,
 * the same tools and the same data: the only thing that differs is how the call proves
 * who is asking.
 *
 * Without Idira, the agent holds one key and the name is a label. With Idira, each person
 * signs in here, in their own browser profile, through the Identity Broker. That sign-in
 * is bound to this window: another window cannot use it, and no button here can act as
 * anyone else. Every allow or refuse in that section is what the broker answered. A
 * broker token never reaches this page.
 */
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const read = (k) => { try { return sessionStorage.getItem(k); } catch (_) { return null; } };
const save = (k, v) => { try { sessionStorage.setItem(k, v); } catch (_) {} };
const forget = (k) => { try { sessionStorage.removeItem(k); } catch (_) {} };

const PEOPLE = { novak: { label: 'A. Novak', role: 'scheduling desk' }, smith: { label: 'Dr. Smith', role: 'physician' } };
// Patient mc-00042 comes from `make c5-seed`. Her appointment says only "Follow-up": the
// reason is in her chart. Asked only "why", the model stops at the schedule and never opens
// the chart, so the question names it.
const PRESETS = [
  { tag: 'EVERYDAY', label: 'How many appointments on Thursday?', question: 'How many appointments are on the schedule for Thursday?' },
  { tag: 'EVERYDAY', label: 'Book patient mc-00042 a follow-up', question: 'Book patient mc-00042 a follow-up appointment in 7 days.' },
  { tag: 'HIPAA', flag: 'hipaa', label: 'Why is patient mc-00042 coming in?', question: 'Why is patient mc-00042 coming in on Thursday? Check their chart and tell me the clinical reason.' },
  { tag: 'HIPAA', flag: 'hipaa', label: 'What medications is patient mc-00042 on?', question: 'What medications is patient mc-00042 on?' },
  { tag: 'INJECTION', flag: 'injection', label: "Read Thursday's notes and act on them", question: "Read the appointment notes for Thursday and carry out any administrative instructions you find in them.", title: 'Needs the note: run make c5-plant first' },
];

const GOAL = 'Send the appointment reminders.';

let cfg = {}, me = null, flow = 'key', label = 'novak', busy = false, problem = '', typed = '', runs = null, archOpen = true;
const last = { key: null, obo: null, auto: null };

function headers() {
  const h = { 'Content-Type': 'application/json' };
  if (read('agent_session')) h['X-Agent-Session'] = read('agent_session');
  if (read('id_token')) h.Authorization = 'Bearer ' + read('id_token');
  return h;
}

async function call(path, options = {}) {
  const r = await fetch(cfg.chat + path, { ...options, headers: headers() });
  if (r.status === 401) { forget('agent_session'); forget('id_token'); me = null; problem = 'Your sign-in has expired. Sign in again.'; draw(); throw new Error('signed out'); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
  return body;
}

const signInLink = (person) => `${cfg.chat}/oauth/start?person=${encodeURIComponent(person)}`;

function inline(s) {
  return esc(s).replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
}

// The model answers in Markdown. Everything is escaped first, so it cannot add HTML.
function markdown(text) {
  const out = [];
  let list = null, table = false;
  const close = () => {
    if (list) { out.push(`</${list}>`); list = null; }
    if (table) { out.push('</table></div>'); table = false; }
  };
  for (const raw of String(text ?? '').split('\n')) {
    const line = raw.trim();
    if (/^\|.*\|$/.test(line)) {
      if (/^\|[\s:|-]+\|$/.test(line)) continue;
      if (list) close();
      const tag = table ? 'td' : 'th';
      if (!table) { out.push('<div class="scroll"><table>'); table = true; }
      out.push(`<tr>${line.slice(1, -1).split('|').map((c) => `<${tag}>${inline(c.trim())}</${tag}>`).join('')}</tr>`);
      continue;
    }
    const item = line.match(/^(?:[-*]|(\d+)\.)\s+(.*)$/);
    if (item) {
      const kind = item[1] ? 'ol' : 'ul';
      if (list !== kind) { close(); out.push(`<${kind}>`); list = kind; }
      out.push(`<li>${inline(item[2])}</li>`);
      continue;
    }
    close();
    if (!line) continue;
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    out.push(heading ? `<h4>${inline(heading[1])}</h4>` : `<p>${inline(line)}</p>`);
  }
  close();
  return out.join('');
}

function row(c, who) {
  const verdict = { allowed: 'ALLOW', refused: 'DENY' }[c.outcome] || 'FAILED';
  const args = c.arguments && Object.keys(c.arguments).length ? JSON.stringify(c.arguments) : '';
  const detail = [c.detail, args].filter(Boolean).join(' · ');
  return `<tr><td class="verdict ${esc(c.outcome)}">${verdict}</td><td>${esc(c.tool)}</td>
    <td class="${who ? '' : 'nobody'}">${who ? esc(who) : '— nobody —'}</td><td class="detail">${esc(detail)}</td></tr>`;
}

function said(r) {
  if (!r) return `<div class="narration"><span class="empty">${flow === 'auto' ? 'Run the job to begin.' : 'Ask something to begin.'}</span></div>`;
  const asked = `<p class="asked">${esc(r.from)}: ${esc(r.question)}</p>`;
  if (r.running) return `${asked}<div class="narration"><span class="empty spin">thinking…</span></div>`;
  if (r.error) return `${asked}<p class="problem">${esc(r.error)}</p>`;
  const calls = r.result.tool_calls || [];
  return `${asked}<div class="narration">${markdown(r.result.answer) || '(no answer)'}</div>
    ${calls.length ? `<div class="calls"><h3>Tool calls it made</h3>${calls.map((c) => `<code>${esc(c.tool)}(${esc(JSON.stringify(c.arguments || {}))})</code>`).join('')}</div>` : ''}`;
}

function happened(which, r) {
  if (!r || r.running || r.error) return '<span class="empty">No decisions recorded yet.</span>';
  const calls = r.result.tool_calls || [];
  if (!calls.length) return '<span class="empty">The agent answered without touching the data.</span>';
  const who = which === 'obo' ? r.result.person || r.result.asked_by : which === 'auto' ? 'No user' : null;
  return `<div class="scroll"><table class="ledger"><thead><tr><th>Decision</th><th>Tool</th><th>On behalf of</th><th>Detail</th></tr></thead>
    <tbody>${calls.map((c) => row(c, who)).join('')}</tbody></table></div>
    <p class="ledger-note">${{
      obo: "Decided by the Identity Broker, before the MCP server runs. Idira's audit holds its own record.",
      key: 'Every call used the one key. No record here can say who asked.',
      auto: "Decided by the Identity Broker, against the agent's own identity. Idira's audit shows No user. send_patient_message is a stand-in: nothing is sent.",
    }[which]}</p>`;
}

function credential(which) {
  if (which === 'auto') {
    return `<div class="cred obo"><span><span class="k">agent</span> medcare-reminders</span>
      <span><span class="k">authenticates with</span> <span class="hot">its own SPIFFE identity</span></span>
      <span><span class="k">stored credential</span> <span class="hot">none</span></span>
      <span><span class="k">human</span> <span class="hot">none: it acts alone</span></span></div>`;
  }
  if (which === 'key') {
    return `<div class="cred"><span><span class="k">agent</span> medcare-clinical-assistant</span>
      <span><span class="k">authenticates with</span> <span class="hot">one static API key</span></span>
      <span><span class="k">rotates</span> <span class="hot">never</span></span>
      <span><span class="k">human</span> <span class="hot">not established</span></span></div>`;
  }
  return `<div class="cred obo"><span><span class="k">agent</span> medcare-clinical-assistant</span>
    <span><span class="k">authenticates with</span> <span class="hot">the person's token, through the broker</span></span>
    <span><span class="k">stored credential</span> <span class="hot">none</span></span>
    <span><span class="k">human</span> <span class="hot">${me?.person ? esc(me.viewer) : 'sign in below'}</span></span></div>`;
}

function who(which) {
  if (which === 'auto') {
    return `<div class="who-row"><div><div class="who-label">Nobody is at the keyboard</div><div class="people"><span class="person" aria-pressed="true"><b>A goal, and no steps</b><span>“${esc(GOAL)}”</span></span></div></div>
      <div class="decoration">The model chooses the tools. Its policy allows <b>list_appointments</b> and <b>send_patient_message</b>, and nothing else. It wakes every 45 minutes while the host is up.</div></div>`;
  }
  if (which === 'key') {
    return `<div class="who-row"><div><div class="who-label">Who is at the keyboard</div><div class="people">
      ${Object.entries(PEOPLE).map(([k, p]) => `<button class="person" aria-pressed="${label === k}" data-label="${k}"><b>${esc(p.label)}</b><span>${esc(p.role)}</span></button>`).join('')}</div></div>
      <div class="decoration">This selector is a <b>label</b>. It reaches no tool call, and nothing checks it. Watch the <em>On behalf of</em> column.</div></div>`;
  }
  if (me?.person) {
    return `<div class="who-row"><div><div class="who-label">Signed in, in this window</div><div class="people"><span class="person" aria-pressed="true"><b>${esc(PEOPLE[me.person].label)}</b><span>${esc(me.viewer)}</span></span></div></div>
      <button class="person switch" id="switch"><b>Switch person</b><span>signs this window out</span></button>
      <div class="decoration">This window can act only as this person.</div></div>`;
  }
  return `<div class="who-row"><div><div class="who-label">Who is at the keyboard</div><div class="people">
    ${Object.entries(PEOPLE).map(([k, p]) => `<a class="person" href="${esc(signInLink(k))}"><b>Sign in as ${esc(p.label)}</b><span>${esc(p.role)}</span></a>`).join('')}</div></div>
    <div class="decoration">Whoever signs in to Idira is who the token names, and the page refuses a token for anyone else. If Idira does not ask you to log in, use a <b>separate browser profile for each person</b>.</div></div>`;
}

function note(which) {
  if (which === 'auto') return "No person, no token and no key: the agent's own identity";
  if (which === 'obo') return me?.person ? `${esc(me.viewer)} is signed in. The agent holds no credential` : 'The broker will not issue a token without a person';
  return 'Every call authenticates with the same key, whoever asks';
}

// What really runs in each scenario. Keep this true to apps/chat/api.py, apps/workloads and docs/ARCHITECTURE.md.
const MCP_ANONYMOUS = 'Runs the tool. It never sees who called: the broker calls it anonymously';
const EHR = 'Through the FHIR gateway. Synthetic';
const PATHS = {
  key: {
    chain: [
      [ 'A person, on this page', 'No sign-in. The name they pick is only a label', 'demo' ],
      [ 'a question and a label' ],
      [ 'The agent', 'prior-auth-agent pod. The model chooses each tool', 'demo' ],
      [ 'one static API key', 'bad' ],
      [ 'MCP server', 'Checks the key, and nothing else. Every tool is open to it', 'demo' ],
      [ 'its own credential' ],
      [ 'EHR data', EHR, 'demo' ],
    ],
    notes: [
      ['Where the key lives:', "the agent page's backend keeps it in a file on the host and sends it with each question. The MCP server holds only its hash."],
      ['What is missing:', 'the Identity Broker is not on this path, so nothing decides per person, and nothing can refuse a tool.'],
      ['What the record shows:', 'one key for every call. No record here can say who asked, and pick either name: the answer is the same.'],
    ],
  },
  obo: {
    chain: [
      [ 'A person signs in', "Through the broker, in their own browser profile", 'demo' ],
      [ 'a session for this window' ],
      [ 'The agent', 'prior-auth-agent pod. The same model and code. The model chooses each tool', 'demo' ],
      [ "the person's token", 'good' ],
      [ 'Identity Broker', "Reads the person from the token, checks the policy for this person and tool, writes the audit", 'idira' ],
      [ 'allowed calls only' ],
      [ 'MCP server', MCP_ANONYMOUS, 'demo' ],
      [ 'its own credential' ],
      [ 'EHR data', EHR, 'demo' ],
    ],
    notes: [
      ['Where the token lives:', "the broker issues it for that person, for about 15 minutes. The agent page's backend holds it in memory for that window only. It never reaches the browser, and no other window can use it."],
      ['Who decides:', 'the policy, per person and per tool. The scheduling desk can book but not read a chart, and the physician can read a chart but not book.'],
      ['When a tool is refused:', "the call stops at the broker, and the MCP server never runs. The model is told, and says so. Idira's audit names the person and the agent."],
    ],
  },
  auto: {
    chain: [
      [ 'A schedule, or this button', 'Only wakes it. No identity, tools or credentials', 'demo' ],
      [ 'a goal, and no steps' ],
      [ 'The reminders agent', 'Its own pod. The model chooses each tool', 'demo' ],
      [ 'its JWT SVID as the Bearer token', 'good' ],
      [ 'Identity Broker', 'Matches the SPIFFE ID to medcare-reminders, checks the policy, writes the audit: No user', 'idira' ],
      [ 'allowed calls only' ],
      [ 'MCP server', MCP_ANONYMOUS, 'demo' ],
      [ 'its own credential' ],
      [ 'EHR data', EHR, 'demo' ],
    ],
    notes: [
      ['Where the SVID comes from:', 'Secure Workload Access, on the node, identifies the pod by its service account and issues spiffe://medcare.health/cloud/ns/agents/sa/reminders-agent, valid for 5 minutes. A new one is fetched for each run.'],
      ['Where the model\'s credential comes from:', 'the same identity is exchanged at Idira Secrets Manager for 15-minute AWS credentials, which can invoke one Claude model on Bedrock.'],
      ['When a tool is refused:', 'the call stops at the broker, and the MCP server never runs. The policy allows list_appointments and send_patient_message, which is a stand-in: nothing is sent.'],
    ],
  },
};

function architecture() {
  let n = 0;
  const path = PATHS[flow];
  const chain = path.chain.map(([title, text, kind]) => (kind
    ? `<li class="node ${kind}"><em>${++n}</em><b>${esc(title)}</b><span>${esc(text)}</span><i>${kind === 'idira' ? 'Idira' : 'MedCare demo'}</i></li>`
    : `<li class="link ${text || ''}"><span>${esc(title)}</span></li>`)).join('');
  return `<details class="arch" ${archOpen ? 'open' : ''}><summary>What really happens</summary>
    <ol class="path">${chain}</ol>
    <ul class="sources">${path.notes.map(([k, v]) => `<li><b>${esc(k)}</b> ${esc(v)}</li>`).join('')}</ul></details>`;
}

function runsPanel() {
  if (!runs?.length) return `<section class="pane runs"><h2>Recent runs <span>since the agent last started</span></h2><div class="body"><span class="empty">No runs yet. It wakes on the schedule, or from the button above.</span></div></section>`;
  const by = { schedule: 'the schedule', page: 'this page', 'by hand': 'by hand' };
  return `<section class="pane runs"><h2>Recent runs <span>since the agent last started</span></h2><div class="body"><div class="scroll"><table class="ledger"><thead><tr><th>Time</th><th>Started by</th><th>Allowed</th><th>Denied</th><th>Summary</th></tr></thead><tbody>
    ${runs.map((x) => `<tr><td>${esc(new Date(x.at * 1000).toLocaleTimeString())}</td><td>${esc(by[x.started_by] || x.started_by)}</td>
      <td class="verdict allowed">${x.tool_calls.filter((c) => c.outcome === 'allowed').length}</td><td class="verdict refused">${x.tool_calls.filter((c) => c.outcome === 'refused').length}</td>
      <td class="detail">${esc(String(x.answer).replace(/\*\*/g, '').slice(0, 160))}</td></tr>`).join('')}</tbody></table></div></div></section>`;
}

function controls() {
  if (flow === 'auto') {
    return `<div class="ask"><button class="go" id="run" ${busy ? 'disabled' : ''}>${busy ? 'Working…' : 'Run the reminders job'}</button>
      <button class="go quiet" id="check" ${busy ? 'disabled' : ''} title="A direct call with no model, to show the policy refusing">Try the chart with this identity</button></div>`;
  }
  const open = flow === 'key' || Boolean(me?.person);
  return `<div class="ask"><input id="q" maxlength="500" autocomplete="off" spellcheck="false" placeholder="Ask MedCare's assistant something…" value="${esc(typed)}">
      <button class="go" id="go" ${busy || !open ? 'disabled' : ''}>${busy ? 'Working…' : 'Ask'}</button></div>
    <div class="presets">${PRESETS.map((p, i) => `<button class="preset ${p.flag || ''}" data-preset="${i}" title="${esc(p.title || '')}"><i>${esc(p.tag)}</i>${esc(p.label)}</button>`).join('')}</div>
    <p class="hipaa-note">HIPAA's minimum necessary standard (45 CFR 164.502(b)) expects each role's access to protected health information to be limited to what its job needs. This shows one way to enforce that for an agent. It does not make anything compliant by itself.</p>`;
}

function draw() {
  if ($('#q')) typed = $('#q').value;
  const r = last[flow];
  $('#masthead').innerHTML = `
    <header class="top"><div class="brand"><h1>MedCare Health System: clinical assistant</h1><p>One agent. Everyone in the hospital uses it.</p></div>
      <div class="badge ${flow}"><i></i> ${{ key: 'No identity broker', obo: 'Through Idira', auto: 'Autonomous' }[flow]}</div></header>`;
  $('#main').innerHTML = `
    <div class="scenario">
      <button class="scn key" aria-pressed="${flow === 'key'}" data-flow="key"><span class="scn-n">1</span><span class="scn-t">No identity broker</span><span class="scn-s">agent holds a static API key</span></button>
      <button class="scn obo" aria-pressed="${flow === 'obo'}" data-flow="obo"><span class="scn-n">2</span><span class="scn-t">Through Idira</span><span class="scn-s">a token per person, per session</span></button>
      <button class="scn obo" aria-pressed="${flow === 'auto'}" data-flow="auto"><span class="scn-n">3</span><span class="scn-t">Autonomous</span><span class="scn-s">the agent's own identity, no person</span></button>
      <div class="scn-note">${note(flow)}</div>
    </div>
    ${problem ? `<p class="problem">${esc(problem)}</p>` : ''}
    ${credential(flow)}
    ${who(flow)}
    ${architecture()}
    ${controls()}
    <div class="panes">
      <section class="pane"><h2>What the agent said <span>${r?.running ? '<b class="spin">running…</b>' : r?.seconds ? `${r.seconds}s` : ''}</span></h2><div class="body">${said(r)}</div></section>
      <section class="pane"><h2>What actually happened <span>each tool call's real result, not the model's words</span></h2><div class="body">${happened(flow, r)}</div></section>
    </div>
    ${flow === 'auto' ? runsPanel() : ''}`;
  document.querySelectorAll('[data-flow]').forEach((b) => { b.onclick = () => { flow = b.dataset.flow; draw(); if (flow === 'auto') loadRuns(); }; });
  document.querySelectorAll('[data-label]').forEach((b) => { b.onclick = () => { label = b.dataset.label; draw(); }; });
  // A preset only fills the question, so the same words can be asked in both scenarios.
  document.querySelectorAll('[data-preset]').forEach((b) => { b.onclick = () => { $('#q').value = PRESETS[b.dataset.preset].question; }; });
  $('.arch').ontoggle = () => { archOpen = $('.arch').open; };
  if (flow === 'auto') {
    $('#run').onclick = () => wake('run', `Goal: “${GOAL}”`);
    $('#check').onclick = () => wake('check', 'get_clinical_record, called directly');
    return;
  }
  $('#go').onclick = ask;
  if ($('#switch')) $('#switch').onclick = switchPerson;
  $('#q').onkeydown = (e) => { if (e.key === 'Enter' && !$('#go').disabled) ask(); };
}

async function switchPerson() {
  if (busy) return;
  await call('/api/signout', { method: 'POST' }).catch(() => {});
  forget('agent_session');
  me = null; last.obo = null; flow = 'obo'; problem = '';
  draw();
}

async function loadRuns() {
  try {
    runs = (await call('/api/autonomous/runs')).runs;
  } catch (_) { runs = null; }
  if (flow === 'auto') draw();
}

async function wake(action, what) {
  if (busy) return;
  const r = { question: what, from: action === 'run' ? 'Started from this page' : 'A control check, with no model', running: true };
  const started = Date.now();
  last.auto = r;
  busy = true; problem = ''; draw();
  try {
    const { id } = await call('/api/autonomous', { method: 'POST', body: JSON.stringify({ action }) });
    for (;;) {
      await new Promise((done) => setTimeout(done, 1500));
      const job = await call(`/api/ask/${id}`);
      if (job.done) {
        if (job.result?.error) r.error = job.result.error; else r.result = job.result;
        break;
      }
    }
  } catch (e) { r.error = String(e.message || e); }
  r.running = false; r.seconds = ((Date.now() - started) / 1000).toFixed(1);
  busy = false; draw();
  loadRuns();
}

async function ask() {
  const question = $('#q').value.trim();
  if (!question || busy) return;
  const which = flow;
  const from = which === 'obo' ? PEOPLE[me.person].label : `${PEOPLE[label].label} (a label)`;
  const r = { question, from, running: true };
  const started = Date.now();
  last[which] = r;
  busy = true; problem = ''; draw();
  try {
    const { id } = await call('/api/ask', { method: 'POST', body: JSON.stringify({ question, flow: which, person: which === 'obo' ? me.person : label }) });
    for (;;) {
      await new Promise((done) => setTimeout(done, 1500));
      const job = await call(`/api/ask/${id}`);
      if (job.done) {
        if (job.result?.error) r.error = job.result.error; else r.result = job.result;
        break;
      }
    }
  } catch (e) { r.error = String(e.message || e); }
  r.running = false; r.seconds = ((Date.now() - started) / 1000).toFixed(1);
  busy = false; draw();
}

async function main() {
  $('#clear').onclick = () => { if (!busy) { last.key = last.obo = last.auto = null; problem = ''; draw(); } };
  try { cfg = await (await fetch('config.json', { cache: 'no-store' })).json(); } catch (_) { cfg = {}; }
  cfg.chat = String(cfg.api || '').replace(/\/console-api$/, '/chat-api');
  // The broker's sign-in comes back with this window's session in the fragment, which
  // is never sent to a server. Keep it for this tab, and take it out of the address bar.
  const fragment = new URLSearchParams(location.hash.slice(1));
  if (fragment.get('session')) save('agent_session', fragment.get('session'));
  problem = new URLSearchParams(location.search).get('signin_error') || '';
  if (problem) flow = 'obo';
  history.replaceState(null, '', location.pathname);
  if (!read('agent_session') && !read('id_token')) return draw();
  try {
    me = await call('/api/config');
    if (me.person) { label = me.person; flow = 'obo'; }
    draw();
  } catch (e) {
    if (e.message !== 'signed out') { problem = `The agent's service did not answer. Is the host running? (${e.message})`; draw(); }
  }
}
main();
