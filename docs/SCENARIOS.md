# The scenarios: one week at MedCare

The story the demo tells, scenario by scenario. [The README](../README.md)
explains how to set up and run the environment; this explains what the room
sees and why.

Every scenario plays twice: first **without Idira**, live, with the failure
really happening in the environment, and then **with Idira**, using the real
tenant.

---

## What the demo shows

| Product | Its job in the story | Featured in |
|---|---|---|
| **Secrets Hub** | Finds the secrets already in AWS Secrets Manager and HashiCorp Vault. Keeps cloud stores in step with the source of truth, so cloud apps change nothing | 1, 3, 7 |
| **Secrets Manager** | The runtime path. Workloads authenticate as themselves and fetch secrets, or get short-lived credentials minted for them. Usages show who read what | 2, 3, 4, 5, 6, 7 |
| **Secure Workload Access** | Gives a workload a SPIFFE identity from facts nobody can forge, so it needs no secret to start | 4, 6 |
| **AI agents** | An agent acts for a person, only within that person's rights, and never holds a credential | 6, 7 |

### Where each credential lives

Not everything belongs in a PAM safe. The demo uses one rule and says it on
screen:

| Kind of credential | Where it lives | Why | Demo examples |
|---|---|---|---|
| **An account MedCare owns in its own system**, which can be rotated by changing it at the target | **PAM safe**, rotated by Privilege Cloud's Secrets Rotation Service, delivered by Secrets Manager (synced safe) and Secrets Hub | The account has an owner and a rotation policy. A team is accountable for it | EHR database accounts |
| **A credential someone else issued to MedCare**, which MedCare cannot rotate itself | **Secrets Manager** static secret | Only the issuer can change it. It needs an owner, access control and an audit trail, not a rotation engine | Clearinghouse API key, FHIR API client secret |
| **A credential that can be minted on demand** | **Secrets Manager issuer** (dynamic secret) | It does not need to exist until the moment it is used, and expires after minutes | AWS credentials for the portal, CI and imaging export |
| **A credential that only proves who the workload is** | **Nothing to store.** SWA gives the workload a SPIFFE identity | The workload's identity is the credential | Kubernetes pods, the agent's MCP server |

Going down the table, there is less and less secret to look after. The demo
follows the same order.

---

## Why healthcare

- **Every integration is a machine.** EHR, lab, pharmacy, imaging, billing,
  payers and the patient portal only work because they talk to each other.
  Each connection is a non-human identity (NHI).
- **A failed credential stops patient care.** A rotation that breaks the
  pharmacy interface means medication orders go by phone. So hospitals put
  off rotation, and their passwords get old.
- **The regulator asks about machines too.** The HIPAA Security Rule's
  technical safeguards (45 CFR §164.312) require unique identification,
  authentication of a "person or entity", and audit controls. A shared
  service account fails all three.
- **AI agents are arriving here first.** Prior-authorisation and
  documentation agents are being bought now, and each needs access to PHI.

---

## The customer

**MedCare Health System** (fictional): three hospitals, 40 clinics, about
9,000 staff. Clinical systems run on-prem, digital services run on AWS, and
the cloud migration has been "in progress" for three years.

| Person | Role | Their week |
|---|---|---|
| **Dana Okafor** | CISO | The board asks: *could what happened down the road happen here?* |
| **Sam Reyes** | Platform engineering lead | Wants to stop being paged every time a password changes |
| **Priya Natarajan** | Senior integration engineer | Built most of the interfaces. Leaves on Friday |
| **Jordan Liu** | Compliance and privacy officer | Has an external HIPAA auditor booked for Friday |
| **Dr. Smith** (`dr.smith`) | Physician | Uses the new prior-auth agent |
| **A. Novak** (`a.novak`) | Scheduler | Uses the same agent, for appointments only |

### The estate

None of these is a person, and every one of them can reach PHI. The last
column is where each credential ends up by Friday, following the rule above.

| # | Workload | Kind | Talks to | Monday: credential and where it lives | Friday: how it proves who it is |
|---|---|---|---|---|---|
| 1 | **HL7 bridge** (on-prem) | Service on a server | EHR database | `svc_hl7` password in a config file, unchanged since 2019 | Its own account in a **PAM safe**, fetched from **Secrets Manager** as the server's own identity |
| 2 | **Pharmacy sync** (on-prem) | Service on a server | EHR database | The same `svc_hl7`, copied "temporarily" | Its own account in a **PAM safe**, fetched from **Secrets Manager** |
| 3 | **Claims job** (nightly, on-prem) | Scheduled batch job | Payer clearinghouse | Partner API key in **HashiCorp Vault**, plus a copy in the script | **Secrets Manager** static secret |
| 4 | **Patient portal API** | Kubernetes microservice | EHR database, S3 | DB password in a Kubernetes Secret, plus an AWS access key | **SWA** (SPIFFE) identity: no secret at all; AWS from an **issuer** |
| 5 | **Telehealth service** | Cloud-native app | EHR database | DB password in **AWS Secrets Manager**, read with a static IAM key | Its own account in a **PAM safe**, delivered to AWS Secrets Manager by **Secrets Hub** |
| 6 | **Appointment reminders** | Serverless function | FHIR clinical API | API secret in the function's environment variables | Its **AWS execution role** proves who it is to **Secrets Manager** |
| 7 | **CI/CD pipeline** | Third-party CI (GitHub Actions) | AWS, Kubernetes | AWS "admin" key as a repository secret, visible to 40 engineers | **GitHub's own OIDC token** proves the pipeline to **Secrets Manager**; AWS credentials live 15 minutes |
| 8 | **Imaging export** | Data pipeline | Research bucket on S3 | IAM access key, also on Priya's laptop | **Secrets Manager issuer**, 15-minute AWS credentials |
| 9 | **Prior-auth AI agent** *(new)* | AI agent and tool server | FHIR clinical API | "Just give it a service account" | **AI agent** acting for a person. Its MCP server has an **SWA** identity and reads the API secret from **Secrets Manager** |

MedCare's real count is in the thousands. The demo uses nine because nine
fit on a screen, and because each is a different kind of workload that
proves who it is a different way: a server, a scheduled job, a Kubernetes
service, a cloud-native app, a serverless function, someone else's CI, a
data pipeline and an AI agent.

---

## The three pillars

| Pillar | Question it answers | Scenarios |
|---|---|---|
| **Discover** | What machine identities do we have, where are their credentials, and who owns them? | 1 |
| **Control** | Can we stop a credential being stolen, copied, or breaking things when it changes, and stop needing one at all? | 2, 3, 4 |
| **Govern** | Who is accountable, who may act through a machine, and can we prove it afterwards? | 5, 6, 7 |

---

## How the scenarios work

**The story is continuous, and each scenario stands alone.** Each scenario
picks up where the previous one left off. Each one also has a **checkpoint**:
a known state of the environment that can be restored on its own, so a
session can open on Thursday without first playing Monday to Wednesday.

Every scenario has the same five parts:

1. **Previously.** One sentence that sets the scene when the scenario runs on its own.
2. **The event.** What happens to MedCare that day.
3. **Without Idira (live).** The failure really happens on screen: a real
   request fails, a stolen credential really works, a log really cannot
   answer the question.
4. **With Idira.** The same event, with the change made in the real tenant.
5. **Proof.** What the room sees that cannot be faked, and what the scenario
   leaves behind for the next one.

| # | Pillar | Day | Scenario | Featured product | PAM safe? | Approx. time |
|---|---|---|---|---|---|---|
| 1 | Discover | Mon | How many are there? | Secrets Hub | Created here | 7 min |
| 2 | Control | Tue | The key got out | Secrets Manager | No | 6 min |
| 3 | Control | Wed | Rotate it without breaking the pharmacy **(the moment)** | Secrets Hub + Secrets Manager | **Yes** | 8 min |
| 4 | Control | Thu | Why does it need a password at all? | SWA + Secrets Manager | No | 10 min |
| 5 | Govern | Fri AM | Priya's last day | Secrets Manager | Yes (membership) | 4 min |
| 6 | Govern | Fri PM | The agent goes live | AI agents + SWA | No | 8 min |
| 7 | Govern | Fri PM | The auditor arrives | All four | Yes (audit) | 5 min |

The full week runs about 50 minutes. **A 20-minute cut is 1 → 3 → 4 → 6**,
which shows all four products and the strongest moment.

---

## Scenario 1 · Monday · How many are there?

**Pillar: Discover · Product: Secrets Hub**

**Previously.** Nothing. This is where the story begins.

**The event.** The board read about a ransomware attack on another health
system that began with a stolen credential. Dana has to list every credential
that can reach patient data, and name its owner.

**Without Idira (live).** The screen shows what Sam's team builds by hand: a
raw scan of AWS IAM, AWS Secrets Manager, HashiCorp Vault, Kubernetes Secrets
and config files on the on-prem host. It puts the totals up: how many
credentials, how old, how many copies, how many with no owner. `svc_hl7` is
in three places. Two IAM keys belong to people who have left. Nobody recorded
who owns any of it. **No Idira appears on this screen.** The room has to
recognise its own estate first.

**With Idira.**
- **Secrets Hub** connects to **AWS Secrets Manager** and **HashiCorp Vault**
  and discovers the secrets in both, in one inventory: where each lives, how
  old it is, and whether anything manages it.
- Discovery is not instant. Scheduled scans run hours apart, so the scan is
  triggered before the session (the control page's **Prepare** button). On
  screen, the inventory is shown with the CloudTrail events that prove when
  Secrets Hub read the account.
- Each discovered secret is given a home using the rule in
  [Where each credential lives](#where-each-credential-lives). The EHR
  database accounts go into a **PAM safe** (`MedCare-EHR-Week`). The
  clearinghouse key moves into **Secrets Manager**.
- The difference is stated plainly on screen: discovery finds **secret
  stores**. Secrets pasted into config files, scripts and laptops are
  invisible to every vault. Scenarios 2 to 4 get rid of them.

**Proof.** The same estate counted twice, by hand and by Secrets Hub, and the
gap between them. **Leaves behind:** an inventory, the EHR safe, and the
clearinghouse key in Secrets Manager.

---

## Scenario 2 · Tuesday · The key got out

**Pillar: Control · Product: Secrets Manager · PAM safe: no**

**Previously.** On Monday MedCare found its credentials. Several still live
as copies outside any vault.

**The event.** A researcher emails: the claims-job script, with the
**clearinghouse API key** (#5) inside it, has been in a public repository
for eleven days.

**Without Idira (live).**
- An "attacker" process outside MedCare's network uses the leaked key
  against the clearinghouse. **It works.**
- The clearinghouse log shows the attacker's calls and MedCare's job under
  the same key. Nothing tells them apart.
- MedCare gets a new key from the clearinghouse and updates Vault. The copy
  in the script is missed, so **the next claims run fails**.

The "public repository" is a repository inside the demo environment. No real
key is ever published.

**With Idira.**
- The key is a **Secrets Manager static secret**. It is not in a PAM safe,
  because only the clearinghouse can change it, so there is nothing for a
  rotation engine to do.
- The claims job no longer contains the key. It is a **Secrets Manager
  workload** with its own identity, and fetches the key when it runs.
- Secrets Manager records which workloads read the key and when, so the blast
  radius comes from the record, not from memory. *Whether an API exposes that
  record is not yet proven (design spike S4). If not, the console opens
  Secrets Manager's own audit view instead.*
- The new key is set **once**, in Secrets Manager. The attacker's copy stops
  working. The job's next run uses the new value. Nothing is redeployed.

**Proof.** The attacker's request succeeds before the change and is refused
after it, while the job succeeds both times. **Leaves behind:** the claims
job as a Secrets Manager workload.

---

## Scenario 3 · Wednesday · Rotate it without breaking the pharmacy

**Pillar: Control · Products: Secrets Hub + Secrets Manager · PAM safe: yes.
This is the moment of the demo.**

**Previously.** After Tuesday, the CISO ordered every PHI database password
rotated. `svc_hl7` is first.

**The event.** Change the EHR database credentials. Three workloads depend
on them: the HL7 bridge (#1) and pharmacy sync (#2) on-prem, and the
telehealth service (#3) in the cloud.

**Without Idira (live).**
- Traffic runs through all three, and a live panel counts successes and
  failures.
- `svc_hl7` is changed in the database and in the HL7 bridge's config. The
  pharmacy sync still holds the old copy.
- **The pharmacy panel turns red** and stays red until someone finds the
  second copy. In the hospital this is the three-hour outage that leads to
  "no more production rotations without a change board".

**With Idira.**
- This is where a **PAM safe** belongs: MedCare owns these accounts, and
  they can be rotated at the database. `svc_hl7` is split into **one account
  per workload**, each in the `MedCare-EHR-Week` safe. **Privilege
  Cloud's Secrets Rotation Service** rotates them, and no person sees a value.
- **One source, two delivery paths:**
  - On-prem workloads fetch from **Secrets Manager**, where the safe appears
    as a **synced safe**.
  - The telehealth service already reads **AWS Secrets Manager**. **Secrets
    Hub** delivers the rotated value there, and telehealth changes nothing.

**Proof.** Rotate while traffic runs. Three panels change together: the
database, the AWS Secrets Manager copy and the applications, **with zero
failed requests**. **Leaves behind:** per-workload accounts on a rotation
schedule.

---

## Scenario 4 · Thursday · Why does it need a password at all?

**Pillar: Control · Products: SWA + Secrets Manager · PAM safe: no**

**Previously.** The secrets are now owned, rotated and fetched at runtime.
But they are still secrets.

**The event.** Sam asks the obvious question. The patient portal (#4) runs
on Kubernetes. Before it can fetch anything, it is handed a first credential.
That is *secret zero*. And the CI pipeline (#7) still holds an AWS admin key.

**Without Idira (live).**
- A pod in a different namespace reads the portal's Kubernetes Secret.
- The stolen credential is used **from outside the cluster**, and it works.
- The CI admin key is used from the "attacker" process, and it works too.

**With Idira.**
- MedCare runs its own **SWA server** (in the demo, on the k3s cluster),
  registered to the Idira tenant. The tenant holds the hierarchy as code:
  **trust domain** `medcare.health` → **server group** (how nodes prove
  themselves) → **node group** (the SPIFFE ID template and who is eligible).
- Two attestations, in order:
  1. **Node attestation.** The **SWA agent** on each node proves the node to
     the SWA server. On Kubernetes this is a projected service account token
     (`k8s_psat`) that the server checks with the cluster's API server.
  2. **Workload attestation.** When a process asks for an identity, the agent
     inspects it (namespace, service account, pod labels) and matches a
     registration policy.
- The pod receives a **SPIFFE identity** built from facts nobody can forge:
  `spiffe://medcare.health/cloud/ns/portal/sa/patient-portal-api`
- The identity comes in two forms, and the demo shows both:
  - a **JWT-SVID**, which the pod presents to **Secrets Manager** through
    **`authn-jwt`** to fetch its database credential. It never needed a
    bootstrap secret.
  - an **X.509-SVID**, which the portal and telehealth service use for
    **mTLS** with each other. Each side checks the other's SPIFFE ID, not a
    shared password.
- SVIDs are short-lived and the agent **renews them automatically**. The
  trust domain sets the lifetimes: a JWT-SVID lasts **5 minutes** by default
  and an X.509-SVID **1 hour** (10 minutes at the shortest). The demo sets the
  X.509-SVID to 10 minutes so the room sees a renewal. The screen shows the
  expiry counting down and the new SVID arriving.
- **Attested is not authorised.** When SWA attests a workload, it appears in
  Secrets Manager under `data/swa/trust-domains/medcare.health/workloads/`
  with **no access at all**. Access is granted separately, by policy. The demo
  shows the new identity being refused until that grant is made.
- A **Secrets Manager issuer** mints **dynamic AWS credentials** that live
  15 minutes, for the portal's S3 access, for CI and for the imaging export
  (#6). The static keys are deleted.

**Proof.** The derivation on screen, step by step: selectors, then SPIFFE ID,
then policy match, then token, then secret. Then four refusals: the stolen
token once its 5 minutes are up, a pod in the wrong namespace, an mTLS call from a
workload with the wrong SPIFFE ID, and the old CI key. Removing a workload
from the registration policy is a policy edit, and its next request fails.
**Leaves behind:** no static credentials in Kubernetes or CI.

---

## Scenario 5 · Friday morning · Priya's last day

**Pillar: Govern · Product: Secrets Manager · PAM safe: membership only**

**Previously.** Every credential now has an owner, a rotation schedule or an
expiry, and where possible no static value at all.

**The event.** Priya, who built most of the interfaces, leaves today.

**Without Idira (live).**
- Priya's own user account is disabled. Offboarding is "done".
- From Priya's laptop, the `svc_hl7` password and the imaging export's IAM
  key **still work**, because they were never Priya's account. They were
  credentials Priya knew.
- MedCare's choice: rotate everything Priya touched (see Wednesday) or accept
  the risk. MedCare accepts the risk.

**With Idira.**
- Priya administered the integrations but never held a workload credential.
  Workloads authenticate as themselves, and AWS credentials are minted per
  request.
- Priya's access was group membership: the **Secrets Manager** operators
  group and the EHR **PAM safe**. Offboarding is removing Priya from both.
  Both removals happen live, by API.
- The safe's activity log in Privilege Cloud shows Priya **never retrieved**
  a password, so nothing needs rotating. That is a fact from the record, not
  an assumption.

**Proof.** Remove a person. Every workload keeps running, and everything
that person could reach is refused. **Leaves behind:** an estate with no
credential known to any person.

---

## Scenario 6 · Friday afternoon · The agent goes live

**Pillar: Govern · Products: AI agents + SWA · PAM safe: no**

**Previously.** Every machine has its own identity, and no person holds a
machine's credential.

**The event.** The prior-auth agent (#8) goes into pilot. It answers
clinicians from MedCare's clinical API: a **HAPI FHIR** server (`Patient`,
`Encounter`, `Observation`, `MedicationRequest`, `Appointment`) loaded with
**Synthea** synthetic patients. HAPI FHIR has no authentication of its own,
so a small gateway in front of it requires a client secret. That secret is
the credential the agent must never hold.

**Without Idira (live).**
- The agent runs on one service account with read and write access to the
  whole API, because scoping it is "phase 2".
- `a.novak`, a scheduler, asks the agent for a patient's medications and
  **gets them**.
- The API log shows the service account only. Nobody can tell from it which
  person asked.

**With Idira.**
- When the agent acts for a person, it carries that person's token from the
  **Identity Broker**, and the broker's **per-tool policy** decides what is
  allowed. `dr.smith` may read clinical records and may not book
  appointments. `a.novak` is the reverse. The refusal comes from Idira
  **before the MCP server runs**.
- The agent never holds the clinical API credential. The **MCP server** it
  calls runs on Kubernetes with its own **SWA** identity, and uses it to
  fetch the API client secret from **Secrets Manager**. Thursday's pattern,
  applied to an agent.
- To SWA, the agent and MCP server are ordinary Kubernetes workloads. SWA's
  own "agentic workload" features (agentless SVIDs through the
  `swa_identity_sdk`) are documented for Google's Gemini Enterprise and
  Agent Identity only, so this demo, which runs on AWS, does not use them.

- The broker does not pass the person on to the MCP server: it calls the
  server anonymously. So the person is recorded by the broker, and the machine
  by the MCP server and Secrets Manager. The screen says so rather than
  implying one system saw both.

**Proof.** Two people ask the agent the same question and get different
answers, because the product's policy decided. Nothing in the demo code
predicts the outcome. **Leaves behind:** agent calls attributed to a person
(in the broker's record) and a machine (in the MCP and Secrets Manager
records).

---

## Scenario 7 · Friday afternoon · The auditor arrives

**Pillar: Govern · All four products · PAM safe: audit**

**Previously.** The whole week: inventory, a leak, a rotation, workload
identity, a leaver and an agent.

**The event.** Jordan's auditor asks: *"Show me every non-human entity that
accessed PHI last quarter, what it accessed, and who authorised it."*

**Without Idira (live).** The answer is four exports from four places: the
database log, CloudTrail, Vault's audit log and the API log. There is no
common identifier between them. `svc_hl7` appears as one entity when it was
really two systems. The agent's calls show a service account and no person.
The panel shows which parts of the question cannot be answered.

**With Idira.**
- **Secrets Manager:** every workload, which secrets it read, when.
- **Secrets Hub:** where each value was synced, and when.
- **SWA:** which SPIFFE identity each workload had when it authenticated.
- **PAM safe activity:** who rotated or retrieved each EHR account.
- **Agent trail:** the person signs in, the agent calls a tool, the MCP
  server fetches its secret, data is read. There is **no single correlation
  ID** across all of it, because the broker forwards no trace context. The
  trail is joined by session and time, and the broker's own record is the
  authoritative link between the person and the agent.
- Each panel says which Idira console holds the authoritative record. The
  demo shows the application's half of the trail. It does not reproduce
  Idira's audit.

**Proof.** The auditor's question answered line by line, then **Monday
against Friday**, measured from the environment.

---

## The week, side by side

| # | Day | Event | Without Idira (live) | With Idira | Product |
|---|---|---|---|---|---|
| 1 | Mon | "How many?" | Hand-built count, no owners | One inventory across AWS SM and HashiCorp Vault | Secrets Hub |
| 2 | Tue | Key leaked | Attacker succeeds, claims job breaks | One change, attacker refused, job runs | Secrets Manager (static secret, workload, Usages) |
| 3 | Wed | Rotate | Pharmacy goes red | Zero failed requests | PAM safe + Privilege Cloud's Secrets Rotation Service → Secrets Manager synced safe and Secrets Hub |
| 4 | Thu | Secret zero | Stolen K8s secret and CI key work | No secret to steal | SWA, Secrets Manager (`authn-jwt`, issuer) |
| 5 | Fri AM | Leaver | Laptop credentials still work | Remove from groups, nothing to rotate | Secrets Manager, safe membership |
| 6 | Fri PM | Agent | Scheduler reads medications | Policy decides per person, per tool | AI agents (Identity Broker, MCP), SWA |
| 7 | Fri PM | Auditor | Four logs, no common ID | One connected trail | All four |

### Monday against Friday

Measured from the demo environment at the end of Scenario 7, not typed into
a slide. The "Monday" figures are the expected starting state.

| Measure | Monday | Friday |
|---|---|---|
| Long-lived credentials outside Idira | 8+, several copied | **0** |
| Credentials known to a person | most | **0** |
| Shared accounts | `svc_hl7` across two workloads | **0** |
| Oldest credential | 2019 | EHR accounts rotated on schedule; AWS and pod tokens live minutes |
| "Who used this key?" | days, incomplete | from Secrets Manager's record (an API for it is design spike S4) |
| Failed requests caused by rotation | the pharmacy outage | 0 |
| Agent actions attributed to a person | 0% | 100% |

**What still exists by Friday.** Two kinds of long-lived credential remain,
both inside Idira: the clearinghouse key, because only the clearinghouse can
change it, and the issuer's AWS key, because something has to call AWS STS to
mint short-lived credentials. That AWS key can do exactly one thing: assume
one role. The demo says so on screen. Going from many unmanaged credentials
to a few governed ones *is* the argument.

---

