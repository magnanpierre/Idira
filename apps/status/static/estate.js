/*
 * The estate as a picture of the migration, shared by the live page and the mock.
 *
 * ESTATE is what each workload IS: fixed facts from
 * the policies in infra/terraform/env/monday.tf. It never says what state a workload
 * is in. That comes from `rows`, the live page's read; with no rows (the mock) every
 * workload is on today. Nothing here reads anything or decides anything.
 */

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const TEAMS = ['Infrastructure', 'Cloud', 'Engineering'];

const ESTATE = [
  { id: 'hl7-bridge', name: 'HL7 bridge', team: 'Infrastructure', runs: 'Data centre', awsKey: false,
    does: 'Moves lab results from the labs into the EHR',
    starts: 'svc_hl7 in a config file, shared with the pharmacy', reach: 'the EHR database, and rotating it breaks the pharmacy',
    proves: 'its own IAM role', gets: 'its own pair of accounts, from its own safe', products: ['sm', 'pc'] },
  { id: 'pharmacy-sync', name: 'Pharmacy sync', team: 'Infrastructure', runs: 'Data centre', awsKey: false,
    does: 'Keeps medication orders in step with the pharmacy',
    starts: 'the same svc_hl7, in its own copy of the file', reach: 'the EHR database, as the same account as the HL7 bridge',
    proves: 'its own IAM role', gets: 'its own pair of accounts, from its own safe', products: ['sm', 'pc'] },
  { id: 'claims-job', name: 'Claims job', team: 'Infrastructure', runs: 'Data centre', awsKey: false,
    does: 'Submits insurance claims to the clearinghouse every night',
    starts: 'clearinghouse key pasted in a script, with a copy in Vault', reach: 'submitting claims as MedCare, from anywhere',
    proves: 'its own IAM role', gets: 'the key, set once in Secrets Manager', products: ['sm'] },
  { id: 'imaging-export', name: 'Imaging export', team: 'Infrastructure', runs: 'Data centre', awsKey: true,
    does: 'Copies imaging studies to a research storage bucket',
    starts: 'AWS key in a file, also on a laptop', reach: 'the research bucket, from anywhere',
    proves: 'its own IAM role', gets: '15-minute AWS credentials', products: ['sm'], expires: true },
  { id: 'patient-portal', name: 'Patient portal', team: 'Cloud', runs: 'Kubernetes', awsKey: true,
    does: 'Where patients see their records and documents',
    starts: 'database password and AWS key in Kubernetes Secrets', reach: 'its database account and the documents bucket',
    proves: 'a SPIFFE identity', gets: 'its credential, and 15-minute AWS credentials', products: ['sm', 'swa'], expires: true },
  { id: 'telehealth', name: 'Telehealth', team: 'Cloud', runs: 'Kubernetes', awsKey: true,
    does: 'Runs video visits and records them in the EHR',
    starts: 'AWS key in a Kubernetes Secret', reach: 'its database password, in AWS Secrets Manager',
    proves: 'a SPIFFE identity', gets: 'its database account, kept in AWS Secrets Manager by Secrets Hub', products: ['sm', 'swa', 'sh', 'pc'], expires: true },
  { id: 'appointment-reminders', name: 'Appointment reminders', team: 'Cloud', runs: 'AWS Lambda', awsKey: false,
    does: 'Sends patients reminders of upcoming appointments',
    starts: 'FHIR secret in an environment variable', reach: 'the whole clinical API',
    proves: 'its execution role', gets: 'the secret, at runtime', products: ['sm'] },
  { id: 'ci-pipeline', name: 'Portal deploy pipeline', team: 'Engineering', runs: 'GitHub Actions', awsKey: true,
    does: 'Builds and deploys new releases of the patient portal',
    starts: 'AWS key as repository secrets, with no expiry', reach: 'the documents bucket, for anyone who can add a workflow',
    proves: "GitHub's token for that one run", gets: '15-minute AWS credentials', products: ['sm'], expires: true },
  { id: 'prior-auth-agent', name: 'Prior-auth agent + MCP server', team: 'Engineering', runs: 'Kubernetes', awsKey: true,
    does: 'Answers clinical and scheduling questions, and books appointments',
    starts: 'AWS key, and one broad FHIR key', reach: 'the whole clinical API, for whoever asks',
    proves: 'a SPIFFE identity', gets: 'the FHIR secret, and 15-minute AWS credentials', products: ['sm', 'swa', 'ib'], expires: true,
    gap: 'On the agent page it acts for a signed-in person, through the Identity Broker. Its first scenario keeps one shared key, for comparison.' },
];

const PRODUCTS = [
  { id: 'sm', name: 'Secrets Manager', does: 'decides what each identity may read' },
  { id: 'swa', name: 'Secure Workload Access', does: 'gives Kubernetes workloads an identity' },
  { id: 'pc', name: 'Privilege Cloud', does: 'owns and rotates the EHR accounts' },
  { id: 'sh', name: 'Secrets Hub', does: 'keeps AWS Secrets Manager in step' },
  { id: 'ib', name: 'Identity Broker', does: 'makes an agent act for one person' },
];

// How each workload gets in on Idira, step by step. Keep this true to docs/ARCHITECTURE.md.
const HOW = {
  "hl7-bridge": [
    "Signs an AWS request (GetCallerIdentity) with its own IAM role, medcare-week-hl7. Nothing secret is sent",
    "Idira Secrets Manager (authn-iam) has AWS STS check the signature, and learns which role signed it",
    "It maps that role to the workload's identity and returns a short-lived Secrets Manager token",
    "Reads its two accounts from its own safe, kept in step by Privilege Cloud. If a login fails, it fetches again and uses the other account"
  ],
  "pharmacy-sync": [
    "Signs an AWS request (GetCallerIdentity) with its own IAM role, medcare-week-pharmacy. Nothing secret is sent",
    "Idira Secrets Manager (authn-iam) has AWS STS check the signature, and learns which role signed it",
    "It maps that role to the workload's identity and returns a short-lived Secrets Manager token",
    "Reads its two accounts from its own safe. If a login fails, it fetches again and uses the other account"
  ],
  "claims-job": [
    "Signs an AWS request (GetCallerIdentity) with its own IAM role, medcare-week-claims. Nothing secret is sent",
    "Idira Secrets Manager (authn-iam) has AWS STS check the signature, and learns which role signed it",
    "It maps that role to the workload's identity and returns a short-lived Secrets Manager token",
    "Reads the clearinghouse key. If the clearinghouse refuses it, it fetches the key again"
  ],
  "imaging-export": [
    "Signs an AWS request (GetCallerIdentity) with its own IAM role, medcare-week-imaging. Nothing secret is sent",
    "Idira Secrets Manager (authn-iam) has AWS STS check the signature, and learns which role signed it",
    "It maps that role to the workload's identity and returns a short-lived Secrets Manager token",
    "Asks for its AWS access: Idira assumes a writer role for it and returns credentials that expire in 15 minutes (ASIA)"
  ],
  "patient-portal": [
    "The SWA agent on the node checks the pod and issues a SPIFFE identity, spiffe://medcare.health/cloud/ns/portal/sa/patient-portal, valid for 5 minutes",
    "Idira Secrets Manager (authn-jwt) checks it against the trust domain's keys, and that this identity has a grant",
    "It returns a short-lived Secrets Manager token for that workload",
    "Reads its database login, and gets 15-minute AWS credentials for the documents bucket"
  ],
  "telehealth": [
    "The SWA agent on the node checks the pod and issues a SPIFFE identity, spiffe://medcare.health/cloud/ns/telehealth/sa/telehealth, valid for 5 minutes",
    "Idira Secrets Manager (authn-jwt) checks it against the trust domain's keys, and that this identity has a grant",
    "It returns a short-lived Secrets Manager token for that workload",
    "Gets 15-minute AWS credentials, and with them reads its database account from AWS Secrets Manager, which Secrets Hub keeps in step with Privilege Cloud"
  ],
  "appointment-reminders": [
    "Signs an AWS request with the Lambda's own execution role. Nothing secret is sent",
    "Idira Secrets Manager (authn-iam) has AWS STS check it, and maps the role to the function's identity",
    "Returns a short-lived token, and the function reads the FHIR client secret when it runs"
  ],
  "ci-pipeline": [
    "GitHub issues a token for this one run, naming the workflow, the repository and the branch",
    "Idira Secrets Manager (authn-jwt) checks it against GitHub's published keys and requires this exact repository",
    "Returns a short-lived token as the pipeline's identity",
    "Asks for its AWS access: credentials that expire in 15 minutes (ASIA), used to deploy"
  ],
  "prior-auth-agent": [
    "Each pod, the agent and the MCP server, gets its own SPIFFE identity from the SWA agent",
    "Idira Secrets Manager (authn-jwt) checks each one and returns a short-lived token",
    "The MCP server reads the FHIR secret. The agent gets 15-minute AWS credentials to call one model",
    "On the agent page, a person signs in to the Identity Broker. The agent sends each tool call with that person's token, and the broker checks the policy before the tool runs"
  ]
};
const HOW_OPEN = new Set();
document.addEventListener('toggle', (e) => {
  const d = e.target;
  if (d.matches && d.matches('details.how')) { if (d.open) HOW_OPEN.add(d.dataset.id); else HOW_OPEN.delete(d.dataset.id); }
}, true);

function estateState(rows) {
  const byId = Object.fromEntries((rows || []).map((r) => [r.id, r]));
  return ESTATE.map((w) => ({ ...w, live: byId[w.id] || null, mode: rows ? (byId[w.id]?.mode || null) : 'today' }));
}

function card(w, live) {
  const onIdira = w.mode === 'idira', r = w.live;
  const facts = onIdira
    ? `<dl><dt>What it does</dt><dd>${esc(w.does)}</dd><dt>Proves who it is with</dt><dd>${esc(w.proves)}</dd><dt>Gets</dt><dd>${esc(w.gets)}</dd>
       <dt>Stored secret in use</dt><dd class="good-text"><b>none</b></dd></dl>
       ${HOW[w.id] ? `<details class="how" data-id="${esc(w.id)}" ${HOW_OPEN.has(w.id) ? 'open' : ''}><summary>How it gets in</summary><ol>${HOW[w.id].map((x) => `<li>${esc(x)}</li>`).join('')}</ol></details>` : ''}
       ${w.gap ? `<p class="gap">${esc(w.gap)}</p>` : ''}`
    : `<dl><dt>What it does</dt><dd>${esc(w.does)}</dd><dt>Starts with</dt><dd>${esc(w.starts)}</dd><dt>If stolen, reaches</dt><dd class="bad-text">${esc(w.reach)}</dd></dl>`;
  const failing = r && (r.health === 'failing' || r.health === 'unreachable');
  const counters = live && r && r.ok !== null
    ? `<span>${esc(r.ok)} ok · <b class="${r.failed ? 'bad-text' : ''}">${esc(r.failed)}</b> failed</span>` : '';
  const key = r?.key_kind ? `<span class="badge">${esc(r.key_kind)}</span>` : '';
  const state = w.mode === 'idira' ? 'idira' : w.mode === 'today' ? 'today' : 'unknown';
  return `<article class="wcard ${state} ${failing ? 'failing' : ''}">
    <header><h3>${esc(w.name)}</h3><span class="state">${esc(state === 'idira' ? 'on Idira' : state)}</span></header>
    <p class="runs">${esc(w.runs)}</p>
    ${facts}
    ${live && r ? `<footer><span class="dot ${failing ? 'bad' : r.health === 'healthy' ? 'good' : ''}"></span><span>${esc(r.health)}</span>${counters}${key}</footer>
      ${r.detail && w.id === 'ci-pipeline' ? `<p class="runs">${esc(r.detail)}</p>` : ''}
      ${r.error ? `<p class="bad-text small mono">${esc(r.error)}</p>` : ''}` : ''}
  </article>`;
}

/* ----------------------------------------------------------------- the map
 * Workloads in the middle. Stored secrets on the left, Idira on the right: each
 * line swings from left to right as a workload moves. */
const STORES = [
  { id: 'files', name: 'Config files', row: 0.5 }, { id: 'script', name: 'Script file, copy in Vault', row: 2 },
  { id: 'keyfile', name: 'AWS key file', row: 3 }, { id: 'k8s', name: 'Kubernetes Secrets', row: 4.6 },
  { id: 'asm', name: 'AWS Secrets Manager', row: 5.8 }, { id: 'env', name: 'Environment variable', row: 6.9 },
  { id: 'repo', name: 'GitHub repository secrets', row: 8 },
];
const USES = { 'hl7-bridge': ['files'], 'pharmacy-sync': ['files'], 'claims-job': ['script'], 'imaging-export': ['keyfile'],
  'patient-portal': ['k8s'], telehealth: ['k8s', 'asm'], 'appointment-reminders': ['env'], 'ci-pipeline': ['repo'], 'prior-auth-agent': ['k8s'] };
const PROOF = { 'hl7-bridge': 'IAM role', 'pharmacy-sync': 'IAM role', 'claims-job': 'IAM role', 'imaging-export': 'IAM role',
  'patient-portal': 'SPIFFE', telehealth: 'SPIFFE', 'appointment-reminders': 'execution role', 'ci-pipeline': 'GitHub token', 'prior-auth-agent': 'SPIFFE' };
const RIGHT = [
  { id: 'pc', name: 'Privilege Cloud', row: 0.2 }, { id: 'sm', name: 'Secrets Manager', row: 2.6, tall: true },
  { id: 'swa', name: 'Secure Workload Access', row: 4.9 }, { id: 'sh', name: 'Secrets Hub', row: 6 },
  { id: 'kept', name: 'AWS Secrets Manager (kept)', row: 7.1 }, { id: 'ib', name: 'Identity Broker', row: 8.2 },
];

// The four ways a workload proves who it is, each as one chain. kind: who runs that step.
const AUTHS = [
  { name: 'AWS role', authn: 'authn-iam', who: 'HL7 bridge, pharmacy sync, claims job, imaging export, appointment reminders', chain: [
    ['Workload', 'Signs a GetCallerIdentity request with its own IAM role', 'demo'],
    ['AWS STS', 'Confirms which role signed it', 'aws'],
    ['Secrets Manager', 'Maps the role to the workload, returns a short-lived token', 'idira'],
    ['Its secret', 'Or 15-minute AWS credentials, minted for it', 'idira'] ] },
  { name: 'SPIFFE, from Secure Workload Access', authn: 'authn-jwt', who: 'Patient portal, telehealth, the agent and MCP server', chain: [
    ['Pod', 'Asks the SWA agent on its node', 'demo'],
    ['Secure Workload Access', 'Checks the pod, issues a 5-minute SPIFFE identity', 'idira'],
    ['Secrets Manager', 'Checks it against the trust domain and its grant', 'idira'],
    ['Its secret', 'And 15-minute AWS credentials', 'idira'] ] },
  { name: "GitHub's token for the run", authn: 'authn-jwt', who: 'Portal deploy pipeline', chain: [
    ['Workflow run', 'Asks GitHub for a token for this run', 'demo'],
    ['GitHub', 'Issues it, naming the workflow, repository and branch', 'other'],
    ['Secrets Manager', "Checks GitHub's keys, requires this exact repository", 'idira'],
    ['15-minute AWS credentials', 'Used to deploy', 'idira'] ] },
  { name: 'A person, through the Identity Broker', authn: 'OAuth sign-in', who: 'The agent, on the agent page', chain: [
    ['Person', 'Signs in, in their own browser profile', 'demo'],
    ['Identity Broker', "Issues the agent that person's token", 'idira'],
    ['Identity Broker', 'Checks the policy for this person and this tool', 'idira'],
    ['MCP server', 'Runs only the calls the policy allows', 'demo'] ] },
  { name: 'Then: how the 15-minute AWS credentials are made', authn: 'AWS issuer', who: 'Imaging export, patient portal, telehealth, the pipeline and the agent', chain: [
    ['Workload', 'Already proved who it is. Reads a dynamic secret, for example research-writer', 'demo'],
    ['Secrets Manager AWS issuer', 'Mints new credentials instead of returning a stored value', 'idira'],
    ['AWS STS AssumeRole', 'Into a narrow role: for imaging, write to the research bucket only. Lifetime 15 minutes', 'aws'],
    ['Temporary credentials', 'Start with ASIA. When they expire, the workload asks again', 'demo'],
    ['The one long-lived key', "The issuer's own, kept in Secrets Manager. No workload can read it, and it can only assume these roles", 'idira'] ] },
];
const KIND = { demo: 'MedCare demo', idira: 'Idira', aws: 'AWS', other: 'GitHub' };

function renderAuths() {
  return `<section class="panel auths"><h2>How each machine proves who it is</h2>
    <p class="sub">Four kinds of proof, and none is a stored secret. Each row reads left to right.</p>
    ${AUTHS.map((a) => `<div class="auth"><div class="auth-head"><b>${esc(a.name)}</b> <code>${esc(a.authn)}</code><span>${esc(a.who)}</span></div>
      <ol class="chain" style="--n: ${a.chain.length}">${a.chain.map(([t, d, k]) => `<li class="${k}"><b>${esc(t)}</b><span>${esc(d)}</span><i>${KIND[k]}</i></li>`).join('')}</ol></div>`).join('')}
  </section>`;
}

function renderMap(list) {
  const rowH = 52, top = 34, H = top * 2 + rowH * 8 + 30, W = 1240;
  const y = (row) => top + 15 + row * rowH;
  const leftX = 20, leftW = 245, midX = 460, midW = 320, rightX = 975, rightW = 245, nodeH = 34;
  const curve = (x1, y1, x2, y2) => { const m = (x1 + x2) / 2; return `M${x1},${y1} C${m},${y1} ${m},${y2} ${x2},${y2}`; };
  const node = (x, cy, w, label, cls, h = nodeH) => `<g class="n ${cls}"><rect x="${x}" y="${cy - h / 2}" width="${w}" height="${h}" rx="6"></rect>
    <text x="${x + w / 2}" y="${cy + 5}" text-anchor="middle">${esc(label)}</text></g>`;
  const rowOf = Object.fromEntries(list.map((w, i) => [w.id, i]));
  const onIds = new Set(list.filter((w) => w.mode === 'idira').map((w) => w.id));
  const usedLeft = new Set(), usedRight = new Set();
  let lines = '', labels = '';
  list.forEach((w, i) => {
    const cy = y(i);
    if (w.mode === 'today') {
      USES[w.id].forEach((sid, n) => {
        usedLeft.add(sid);
        const s = STORES.find((x) => x.id === sid);
        lines += `<path class="l today ${n ? 'dash' : ''}" d="${curve(midX, cy, leftX + leftW, y(s.row))}"></path>`;
      });
    } else if (w.mode === 'idira') {
      w.products.forEach((p) => usedRight.add(p));
      const sm = RIGHT.find((x) => x.id === 'sm');
      lines += `<path class="l idira" d="${curve(midX + midW, cy, rightX, y(sm.row) + (i - 4) * 9)}"></path>`;
      labels += `<text class="proof" x="${midX + midW + 10}" y="${cy - 7}">${esc(PROOF[w.id])}</text>`;
    }
  });
  const link = (from, to, on, cls = '') => {
    const a = RIGHT.find((x) => x.id === from), b = RIGHT.find((x) => x.id === to), x = rightX + rightW;
    const m = x + 16;
    return `<path class="l link ${on ? 'idira' : 'off'} ${cls}" d="M${x},${y(a.row)} C${m},${y(a.row)} ${m},${y(b.row)} ${x},${y(b.row)}"></path>`;
  };
  const tele = onIds.has('telehealth');
  const pcToSm = onIds.has('hl7-bridge') || onIds.has('pharmacy-sync');
  const teleY = y(rowOf.telehealth);
  if (tele) {
    usedRight.add('kept');
    lines += `<path class="l idira dash" d="${curve(midX + midW, teleY, rightX, y(7.1))}"></path>`;
  }
  const nodes = STORES.map((s) => node(leftX, y(s.row), leftW, s.name, usedLeft.has(s.id) ? 'store on' : 'store')).join('')
    + list.map((w, i) => node(midX, y(i), midW, w.name, `work ${w.mode || 'unknown'} ${w.live && ['failing', 'unreachable'].includes(w.live.health) ? 'failing' : ''}`)).join('')
    + RIGHT.map((r) => node(rightX, y(r.row), rightW, r.name, `idira-node ${usedRight.has(r.id) ? 'on' : ''} ${r.notBuilt ? 'notbuilt' : ''}`, r.tall ? 96 : nodeH)).join('');
  return `<section class="panel map"><h2>Where each workload gets its credential <span class="live">amber: a stored secret · blue: Idira</span></h2>
    <div class="scroll"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(onIds.size)} of ${esc(list.length)} workloads get their credential from Idira; the rest from stored secrets">
      <text class="col" x="${leftX}" y="18">Stored secrets</text><text class="col" x="${midX}" y="18">MedCare's workloads</text><text class="col" x="${rightX}" y="18">Idira</text>
      ${lines}${link('pc', 'sm', pcToSm)}${link('pc', 'sh', tele)}${link('sh', 'kept', tele)}${link('swa', 'sm', usedRight.has('swa'))}
      ${nodes}${labels}</svg></div></section>`;
}

function renderEstate(el, rows) {
  const list = estateState(rows), live = !!rows;
  const on = list.filter((w) => w.mode === 'idira').length;
  const today = list.filter((w) => w.mode === 'today').length;
  const keys = list.filter((w) => w.awsKey && w.mode === 'today').length;
  const expiring = list.filter((w) => w.expires && w.mode === 'idira').length;
  const lit = (p) => list.filter((w) => w.mode === 'idira' && w.products.includes(p.id)).length;
  const failed = (rows || []).reduce((n, r) => n + (r.failed || 0), 0);
  const ok = (rows || []).reduce((n, r) => n + (r.ok || 0), 0);
  el.innerHTML = `
    <section class="progress panel">
      <div class="progress-head"><h2>${esc(on)} of ${esc(list.length)} workloads moved to Idira</h2>
        <span class="live">${live ? 'live' : 'illustration'}</span></div>
      <div class="bar" role="img" aria-label="${esc(on)} of ${esc(list.length)} workloads on Idira">
        ${list.map((w) => `<i class="${w.mode === 'idira' ? 'idira' : w.mode === 'today' ? 'today' : ''}" title="${esc(w.name)}"></i>`).join('')}</div>
      <div class="stats">
        <div class="stat ${today ? 'bad' : 'ok'}"><div class="v">${esc(today)}</div><div class="k">start from a stored secret</div></div>
        <div class="stat ${keys ? 'bad' : 'ok'}"><div class="v">${esc(keys)}</div><div class="k">long-lived AWS keys in use</div></div>
        <div class="stat ${expiring ? 'ok' : ''}"><div class="v">${esc(expiring)}</div><div class="k">use AWS credentials that expire in 15 minutes</div></div>
        ${live ? `<div class="stat ${failed ? 'bad' : ''}"><div class="v">${esc(failed)}<small> of ${esc(ok + failed)}</small></div><div class="k">units of work failed</div></div>` : ''}
      </div>
    </section>
    ${renderMap(list)}
    ${on ? renderAuths() : ''}
    <section class="lanes">${TEAMS.map((t) => `<div class="lane"><h2>${esc(t)}</h2>
      ${list.filter((w) => w.team === t).map((w) => card(w, live)).join('')}</div>`).join('')}</section>
    <section class="panel"><h2>Idira <span class="live">${on ? 'what each workload now relies on' : 'nothing at MedCare relies on it yet'}</span></h2>
      <div class="products">${PRODUCTS.map((p) => { const n = lit(p); return `<div class="product ${n ? 'on' : ''}">
        <b>${esc(p.name)}</b><span>${esc(p.does)}</span>
        <em>${p.notBuilt ? 'not built yet' : n ? `${esc(n)} workload${n === 1 ? '' : 's'}` : 'not in use'}</em></div>`; }).join('')}</div>
      ${on ? '<p class="note">A workload on Idira no longer uses its old credential, but that credential still exists until its beat removes it. The "data centre" is an EC2 host standing in for one, not on-premises.</p>'
        : '<p class="note">The "data centre" is an EC2 host standing in for one, not on-premises. Everything here is synthetic.</p>'}
    </section>`;
}
