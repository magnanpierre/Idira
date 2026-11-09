# MedCare: non-human identity with Idira

A live, end-to-end demonstration of how Idira secures the identities that
machines use: applications, scripts, pipelines, Kubernetes workloads and AI
agents. It runs in your own AWS account against your own Idira tenant, and
tells one story: an ordinary week at a fictional hospital system, played
twice, first without Idira and then with it.

> **Before you deploy.** The demo runs today on one AWS account and one Idira
> tenant. These setup steps have not yet been followed from a clean account,
> so allow time to work through gaps. Some steps have no API and are done in
> Idira's console; [section 5](#5-one-time-setup) marks them.

---

## Contents

1. [What the demo shows](#1-what-the-demo-shows)
2. [How it works](#2-how-it-works)
3. [What gets created, and why](#3-what-gets-created-and-why)
4. [Before you start](#4-before-you-start)
5. [One-time setup](#5-one-time-setup)
6. [Running a session](#6-running-a-session)
7. [Turning it off and what it costs](#7-turning-it-off-and-what-it-costs)
8. [Tearing it down](#8-tearing-it-down)
9. [Security notes](#9-security-notes)
10. [Troubleshooting](#10-troubleshooting)
11. [Repository layout](#11-repository-layout)

---

## 1. What the demo shows

MedCare Health System is a fictional hospital group whose integrations all
depend on machine credentials: an HL7 interface engine, a pharmacy feed, a
nightly claims job, a patient portal, telehealth, a serverless appointment
reminder, a CI/CD pipeline on GitHub Actions, an imaging export and a new
prior-authorisation AI agent. Each is a different kind of workload, and each
proves who it is a different way: SPIFFE identity for Kubernetes, the cloud
role of a server or a serverless function, a CI provider's own OIDC token,
the Identity Broker for an AI agent acting for a person, and Secrets Hub
for an application that stays on its cloud's own secret store. Over one week, MedCare goes
through events every organisation recognises.

| # | Day | Scenario | Pillar | Idira product on screen |
|---|---|---|---|---|
| 1 | Mon | How many are there? | Discover | Secrets Hub |
| 2 | Tue | The key got out | Control | Secrets Manager |
| 3 | Wed | Rotate it without breaking the pharmacy | Control | Privilege Cloud, Secrets Manager, Secrets Hub |
| 4 | Thu | Why does it need a password at all? | Control | Secure Workload Access (SPIFFE), Secrets Manager |
| 5 | Fri AM | An engineer leaves | Govern | Secrets Manager, Privilege Cloud |
| 6 | Fri PM | The AI agent goes live | Govern | AI agents (Identity Broker), Secure Workload Access |
| 7 | Fri PM | The auditor arrives | Govern | All of the above |

Each scenario plays twice. **Without Idira**, the failure really happens in
the environment: a leaked key is used, a rotation takes an application down,
an agent reads data it should not. **With Idira**, the same event is handled
by the product, live, in your tenant.

The full week runs about 50 minutes. A 20-minute version uses scenarios
1, 3, 4 and 6, which still covers every product. Every scenario can also be
presented on its own.

**The full story, scenario by scenario:** [docs/SCENARIOS.md](docs/SCENARIOS.md).

### The estate

Nine workloads, each a different kind, so that each shows a different way a
machine proves who it is.

| Workload | What it does | Runs on | Before: its credential | With Idira: how it proves itself | What it gets |
|---|---|---|---|---|---|
| **HL7 bridge** | Moves lab results into the EHR | Docker, the "data centre" | `svc_hl7` password in a config file | Its own AWS role | Its own account pair, `ehr_hl7_a/b` |
| **Pharmacy sync** | Syncs medication orders | Docker | A copy of the same `svc_hl7` file | Its own AWS role | Its own account pair, `ehr_pharm_a/b` |
| **Claims job** | Nightly claims upload to the clearinghouse | Docker | Partner key in Vault, and pasted in a script | Its own AWS role | The key, from Secrets Manager |
| **Imaging export** | Sends studies to a research bucket | Docker | IAM key, with a copy on a laptop | Its own AWS role | 15-minute AWS credentials |
| **Patient portal** | Patient-facing app | Kubernetes | Kubernetes Secret and an IAM key | SPIFFE identity (SWA) | Database login and 15-minute AWS credentials |
| **Telehealth** | Video visits | Kubernetes | Database password in AWS Secrets Manager, read with an IAM key | SPIFFE identity (SWA) | 15-minute AWS credentials. It still reads AWS Secrets Manager, kept in step by Secrets Hub |
| **Appointment reminders** | Serverless reminders | AWS Lambda | Client secret in an environment variable | The function's execution role | The FHIR client secret, at runtime |
| **CI pipeline** | Deploys the portal | GitHub Actions | IAM key as a repository secret | GitHub's token for that one run | 15-minute AWS credentials |
| **AI agent and MCP server** | Answers clinical and scheduling questions | Kubernetes | One broad key | A person's token through the Identity Broker; the MCP server has a SPIFFE identity | Per-person, per-tool access |

The "data centre" is an EC2 host standing in for one. Its four workloads share
that host, so any container on it could assume any of their roles; on a real
estate each would have its own machine.

Supporting pieces, not counted in the nine: the EHR database, HAPI FHIR behind
its gateway, HashiCorp Vault, a Git server standing in for a public host, a
clearinghouse stand-in, and Lambda stand-ins for an attacker and a laptop. A
separate reminders agent runs on its own as the autonomous AI example.

### What it proves, in one table

| Measure | Monday (without) | Friday (with) |
|---|---|---|
| Long-lived credentials outside a vault | 8 or more, several copied | 0 |
| Credentials known to a person | most | 0 |
| Shared service accounts | 1, used by two systems | 0 |
| Failed requests caused by a password rotation | an outage | 0 |
| AI agent actions tied to the person who asked | none | all |

The "Friday" column is the state of the workloads' credential paths on Idira.
Today's keys and files stay in place until a step removes them; see
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## 2. How it works

```mermaid
graph LR
    subgraph AWS["Your AWS account"]
        subgraph LINUX["Linux host"]
            K3S["Kubernetes (k3s)<br/>portal · telehealth · FHIR API<br/>MCP server · AI agent<br/>SWA server + agent"]
            DC["'Data centre' containers<br/>HL7 bridge · pharmacy · claims job<br/>PostgreSQL · HashiCorp Vault"]
        end
        WIN["Windows host<br/>Privilege Cloud connector"]
        CTRL["Control page<br/>Start · Stop · Reset"]
        ASM["AWS Secrets Manager"]
    end
    subgraph TENANT["Your Idira tenant"]
        SM["Secrets Manager"]
        SH["Secrets Hub"]
        PC["Privilege Cloud"]
        SWA["Secure Workload Access"]
        IB["Identity Broker"]
    end
    WIN -- "rotates" --> DC
    PC --- WIN
    SH -- "discovers, syncs" --> ASM
    SH -- "discovers" --> DC
    DC -- "fetch at runtime" --> SM
    K3S -- "SPIFFE identity" --> SM
    IB -- "per-person, per-tool policy" --> K3S
```

**Two modes, one switch.** Every application in the demo has exactly two
ways of getting its credential: the *Monday* way (a file, an environment
variable, a Kubernetes Secret) and the *Friday* way (fetched at runtime from
Idira, or no credential at all). Changing scenario changes which path runs.
Nobody rewrites an application to adopt Idira; it changes where the
application looks.

**Everything is real.** There is no simulated Idira. Every product decision
on screen (a policy allowing or refusing, a rotation, a sync) is made by your
tenant, and is shown in Idira's own screens.

**The demo runs in AWS; deployments run from your machine.** Every host,
application and control runs in your AWS account, and the hosts' shell and
desktop open in the browser through AWS Systems Manager. Creating, updating
and removing the environment is done with `make` from the machine that holds
this repository; nothing of the demo runs there.

---

## 3. What gets created, and why

### In your AWS account

| Resource | Why it exists | Status |
|---|---|---|
| **VPC** with one public subnet and an internet gateway | Isolates the demo. No NAT gateway, to avoid its fixed monthly cost | Deployed |
| **Linux host** (EC2 `t3a.large`, 8 GB) with an Elastic IP | Runs everything except the Privilege Cloud connector. A fixed address keeps the HashiCorp Vault name valid, which Secrets Hub and the TLS certificate depend on | Deployed |
| **k3s** on the Linux host | Real Kubernetes, which Secure Workload Access needs, without the cost of a managed cluster that cannot be switched off | Deployed |
| **Windows host** (EC2 `t3.large`, 8 GB) | The Privilege Cloud connector, which runs Privilege Cloud's Secrets Rotation Service. Windows because the Linux agent has no PostgreSQL plugin | Deployed |
| **AWS Secrets Manager** secrets | The cloud secret store that Secrets Hub discovers and keeps in step | Deployed |
| **CloudFront** distributions | HTTPS for the status page and the control page | Deployed |
| **Control page**: S3, API Gateway, Lambda | Start and Stop buttons, available even while the hosts are off. Sign-in through your Idira Identity tenant | Deployed |
| **Two small Lambda functions** in a second region | Play an outside attacker and a departed engineer's laptop, so the "without" failures are real | Deployed |
| **A Lambda workload** (appointment reminders) | MedCare's serverless workload: proves who it is with its execution role | Deployed |
| **Monday's AWS access keys**: IAM users, one per workload that needs AWS | The "without" state, real on purpose: Thursday shows a stolen key working from anywhere. Each is scoped to one demo bucket or secret, and Pack removes them | Deployed |
| **EventBridge schedule and CloudWatch alarms** | Stop the hosts every night. An idle alarm also exists, but cannot fire while the workloads run | Deployed |
| **S3 bucket** | Infrastructure state, synthetic patient data and the SWA installation files | Deployed |
| **IAM roles** | One per component, each limited to what that component needs | Deployed |

It reuses one thing that already exists in most tenants' AWS accounts: the
**Secrets Hub trust role** created by Idira's own onboarding template. The demo
attaches its own policy to it and never modifies or deletes the role.

### In your Idira tenant

Most of this is created by API, by idempotent scripts in `tenant/`, and removed
by the same scripts on teardown. Section 5 marks what is done in the console.

| Product | Objects | Why | Status |
|---|---|---|---|
| **Secrets Manager** | A policy branch with one workload per application; static secrets; an AWS issuer for short-lived credentials; a JWT authenticator that trusts SWA | Applications fetch secrets as themselves; AWS credentials are minted on demand and expire after minutes | Deployed |
| **Secure Workload Access** | A trust domain (`medcare.health`), a server group, a node group, and the registration of your self-hosted SWA server | Gives each Kubernetes workload a SPIFFE identity, so it needs no secret to start | Deployed |
| **Secrets Hub** | A store for AWS Secrets Manager, a store for HashiCorp Vault, a sync policy | Finds the secrets already in your estate, and keeps the cloud copy in step with the vault | Deployed. The Vault store is added in the console |
| **Privilege Cloud** | One safe per workload (`MedCare-EHR-HL7`, `-Pharmacy`, `-Telehealth`, `-Admin`), with a pair of database accounts for each workload | Accounts MedCare owns are rotated by Privilege Cloud's Secrets Rotation Service. Each workload's own code fails over between its pair, so a rotation causes no downtime. The product's dual-account feature is not configured | Deployed |
| **Identity** | Three demo people: a physician, a scheduler and an integration engineer | The people on whose behalf the AI agent acts, and the leaver in scenario 5 | Deployed, created by hand |
| **Identity Broker** | An MCP server registration, an agent, and per-tool access policies | Decides what the agent may do for each person | Deployed. The MCP server and on-behalf-of agent are registered in the console |

The demo **reuses** a PostgreSQL platform you provide in Privilege
Cloud and the built-in Privilege Cloud source store in Secrets Hub. It
creates neither.

### Never touched

Anything in your AWS account or tenant that the demo did not create. Every
resource it creates carries the tag `Project = medcare-week` in AWS, or the
`medcare-week` name in the tenant, and teardown removes only those.

---

## 4. Before you start

| You need | Notes |
|---|---|
| An **AWS account** | With permission to create the resources above. Region `us-east-1` by default. An organisation policy (SCP) that blocks `iam:CreateUser` or `iam:CreateAccessKey` must allow users named `medcare-week-*`, and Lambda function URLs are not used |
| An **Idira tenant** with Secrets Manager (including the Secure Workload Access entitlement), Secrets Hub, Privilege Cloud and Secure AI (Identity Broker) | All on the same tenant |
| Your tenant's **three identifiers** | The **subdomain** (from your portal URL), the **Identity tenant ID** (from the Identity Administration URL, for example `abc1234`) and the **user suffix** (from the Add User form, for example `cyberark.cloud.12345`). None can be worked out from the others |
| A **DNS name you control** | For HashiCorp Vault's TLS certificate, for example `vault.example.com`. A second name is needed for the API entry point. Secrets Hub accepts Vault only over HTTPS with a publicly trusted certificate |
| A **`PostgreSQL` target platform** in Privilege Cloud | The demo looks it up by name and does not create it. Duplicate one from MySQL Server, set a PostgreSQL ODBC connection command, remove `alter` from the command blacklist, and allow only alphanumeric passwords |
| A **tenant in us-east-1** | The rotation and audit addresses assume it |
| The **SWA installation files** | The SWA server and agent container images and Helm charts, from the Palo Alto Networks Marketplace under Idira solutions |
| **Amazon Bedrock model access** | A current Claude Sonnet model in `us-east-1`, for the AI agent |
| A **GitHub repository** holding this code | For the CI/CD workload, with Actions enabled. Its name goes in `GITHUB_REPOSITORY` |
| The **Secrets Hub trust role** | Created in your AWS account by Idira's Secrets Hub onboarding template. Its name goes in `SECRETSHUB_TRUST_ROLE` |
| A **machine to deploy from** | With the AWS CLI v2 (signed in to the target account), Terraform 1.10 or later, `make`, `jq`, Python 3 and the GitHub CLI (`gh`, signed in with the `workflow` scope). Deployments run here; the demo itself does not |

---

## 5. One-time setup

Allow an afternoon the first time, much of it waiting. Steps marked *you* are
done by hand; the rest are commands. Run commands from the repository root.

Every `make` target refuses any AWS account but the one in `config.env`.
Terraform shows what it will change and asks before changing it.

**Local settings**

1. ***You:* create the service user.** In Identity Administration, add a
   user, for example `svc-medcare-week@<your-suffix>`:
   - tick **Is service user**, **Is OAuth confidential client** and
     **Password never expires**;
   - untick **Require password change at next login** and **Send email
     invite**;
   - give it a long random password: with OAuth confidential client, the
     password *is* the API secret;
   - add it to the roles `Conjur_Cloud_Admins`, the **Secrets Hub**
     administrator role, the **Privilege Cloud** administrators role, and
     **Secure AI Admin**.
2. ***You:* create the demo's people** in Identity: a physician, a scheduler
   and an integration engineer. Their names go in `config.env`.
3. ***You:* store the service user's credentials** in a file named `.env` in
   the repository root, which is never committed:
   ```
   IDIRA_CLIENT_ID=svc-medcare-week@<your-suffix>
   IDIRA_CLIENT_SECRET=<password>
   ```
4. ***You:* create your settings.** Run `cp config.env.example config.env` and
   replace every example value. The comments explain each one.
   `IDENTITY_CLIENT_ID` can stay empty until step 7.

**AWS**

5. **`make bootstrap`**, once. It creates the private, versioned S3 bucket
   that holds the infrastructure state, then the control page and the nightly
   stop.
6. ***You:* upload the SWA installation files** to that bucket, under
   `artifacts/swa/`.
7. ***You:* create the OIDC web app** the control page signs in with, in
   Identity, put its client ID and issuer in `config.env`, and run
   `make control`.
8. **`make unpack`** creates the AWS environment. **`make outputs`** prints
   its addresses.
9. ***You:* create two DNS A records**, `VAULT_NAME` and `API_NAME`, pointing
   at the host's Elastic IP.

**The host**

```bash
make datacentre clinical edge vault-discovery
```

**The tenant.** Each script also has `verify`, which reads its objects back.

```bash
make .venv/bin/python
.venv/bin/python tenant/secretsmanager.py apply
.venv/bin/python tenant/privilegecloud.py apply
.venv/bin/python tenant/secretshub.py apply
make swa-tenant swa-register swa-install swa-verify
```

**Rotation.** Installing the connector needs an interactive sign-in:

10. ***You:*** follow
    [runbook/S6-connector-install.md](runbook/S6-connector-install.md).

**The workloads and pages**

```bash
make workloads cloud-workloads agents status-page chat
gh variable set PORTAL_BUCKET --body <project>-portal-<account-id>
make ci-secrets-restore
```

**In Idira's console**

11. ***You:* add the Vault store** in Secrets Hub: HashiCorp Vault, address
    `https://<VAULT_NAME>`, mount `medcare`, with private access off.
12. ***You:* connect the AI agent** by following
    [runbook/C5-broker.md](runbook/C5-broker.md), then the reminders agent with
    [runbook/C5-autonomous.md](runbook/C5-autonomous.md).

**Check it**

```bash
make host-status      # everything running on the host
make idira            # all nine workloads on Idira
make questions        # what the status page's three questions answer
```

Once the reminders Lambda is on Idira, use `make plan REMINDERS=idira` and
`make unpack REMINDERS=idira`. Without it, Terraform puts the Lambda's secret
back in its environment.

---

## 6. Running a session

**Before the audience arrives:**

1. Sign in to the control page and press **Start**, or run `make start`. Both
   hosts take about 5 minutes. `make host-status` shows what is running.
2. Choose the starting point: `make today` for the "without" state, or
   `make idira` for the "with" state.
3. Run `make c5-seed` to move the agent's schedule to the next Thursday, and
   `make mcp-open` if the session includes the agent.
4. About **10 minutes before**, start a scan of the Vault store in the Secrets
   Hub console, then run `make questions`. Saving the store without changing
   anything does not start one. The status
   page's three questions come from that snapshot.
5. For the agent, sign in as the physician and as the scheduler in **two
   separate browser profiles**. Private windows share a sign-in, and the
   wrong person's token makes every call fail. Stopping the hosts clears these
   sign-ins.

**During the session:**

- Open the pages under the control page's address: `/console/home` is the
  landing page, `/console/today` a static picture of the estate before Idira, `/console/` the live status page after you sign in, `/console/agent` the agent
  console and `/console/rotation` the rotation view. Each is labelled as a demo
  component. The Idira half is shown in Idira's own consoles.
- Each step is a `make` target; `make help` lists them.
- Each scenario's **reset** target (`make s2-reset`, `make s3-reset`,
  `make rotation-reset`, `make c5-clear`) restores its starting point.

**Afterwards:** press **Stop** or run `make stop`, and `make mcp-close`. If you
forget, the hosts stop themselves at 20:00 (America/Chicago by default).

### Restarting after a stop

Setup runs once. After that, stopping and starting loses nothing but sign-ins,
and every workload stays on the path it was on.

```bash
make account          # signed in to the right AWS account?
make start            # returns at once; the hosts take about 5 minutes
make host-status      # repeat until everything shows as running
make mcp-check        # 200 if /mcp is open, 404 if closed
```

Vault is in memory, and a boot unit restores its contents at each start. Then:

1. Start a scan of the Vault store in the Secrets Hub console, wait for it, and
   run `make questions`. Its data is a snapshot, so it does not refresh itself.
2. Run `make c5-seed` if the session is after the last seeded Thursday.
3. Sign the demo's people in to the agent page again.

The reminders agent wakes by itself every 45 minutes while the hosts are up.
Run `make idira` or `make today` only to change the starting point.

After `make pack` and `make unpack`, the hosts are new: repeat
[One-time setup](#5-one-time-setup) from **The host** onward, with
`make swa-register` included, and expect to re-create the rotation accounts.

**What a reset never changes:** passwords owned by Privilege Cloud, the
Secrets Hub stores and policy, the SWA trust domain and server, and the
Identity Broker registration.

---

## 7. Turning it off and what it costs

Approximate `us-east-1` on-demand prices.

| State | Cost | What is billed |
|---|---|---|
| **Running**, both hosts | about **$0.20 an hour** | the two hosts and their public addresses |
| **Running**, without the Windows connector | about **$0.09 an hour** | the Linux host |
| **Stopped** (between sessions) | about **$8 a month** | the two disks ($4.40) and the Elastic IP ($3.65) |
| **Packed away** (weeks without a session) | about **$0.05 a month** | the S3 bucket only |

| Typical use | Cost |
|---|---|
| A 2-hour session, including warm-up | about $0.45 |
| An 8-hour working day | about $1.60 |
| Left running for a month by mistake | about $145 (prevented by the nightly stop) |

**Designed out:** a NAT gateway (about $33 a month), VPC endpoints (about $7
a month each), customer-managed KMS keys ($1 a month each) and a managed
Kubernetes control plane (about $73 a month, and it cannot be stopped).

| Action | Where | Does | Time |
|---|---|---|---|
| **Start** | Control page, or `make start` | Starts both hosts (optionally without the connector) | about 5 min |
| **Stop** | Control page, or `make stop` | Stops both hosts. Nothing is deleted | about 1 min |
| **Pack** | `make pack` | Deletes the AWS environment, keeping the S3 bucket and the control page | about 15 min |
| **Unpack** | `make unpack` | Rebuilds the environment | about 20 min, plus the connector install |

---

## 8. Tearing it down

| Action | Removes | Keeps |
|---|---|---|
| **Stop** (`make stop`) | nothing | everything |
| **Pack** (`make pack`) | every AWS resource except the S3 bucket and the control page | the tenant objects, so Unpack reconnects to them |
| **Destroy** (not built; run each `tenant/` script's `destroy`) | every AWS resource and every tenant object the demo created | nothing it created. Asks for confirmation |

Some removals are not immediate, by AWS and Idira design:
- deleted KMS keys wait 7 days;
- a Privilege Cloud safe may wait out its retention period after its
  accounts are deleted;
- **Destroy** disables the Secrets Hub sync policy before deleting the
  secrets it wrote; otherwise the policy writes them back.

Destroy never deletes the Secrets Hub trust role, the tenant's PostgreSQL
platform, or the built-in Privilege Cloud store in Secrets Hub, because the
demo did not create them and other users of the tenant may depend on them.

---

## 9. Security notes

- **Synthetic data only.** Patients are generated by Synthea. No real person
  or real health record is ever involved. Secret values are generated at
  deploy time and never committed.
- **The service user is a tenant administrator.** Its password is its API
  secret. Use a long random value, keep `.env` out of version control (the
  repository's `.gitignore` already excludes it), and disable the user
  between demo seasons.
- **Leaks stay inside.** The "public repository" in scenario 2 is a Git server
  inside the demo environment. No credential is ever published to a real
  public service.
- **The MCP server is reachable from the internet**, because the Identity
  Broker calls it from the cloud, anonymously. It stays closed until you run
  `make mcp-open`, answers anyone who learns its URL while open, and serves
  synthetic data only. Close it with `make mcp-close` when no session needs
  it. Do not reuse this pattern for real data.
- **HashiCorp Vault** runs in development mode and is exposed only on 443,
  only to Secrets Hub's addresses, through a reverse proxy with a publicly
  trusted certificate.
- **No SSH.** Shell access is through AWS Systems Manager, in the browser.

---

## 10. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Token request returns `invalid client creds or client not allowed` | The service user's status is **Invited**, or **Is OAuth confidential client** is not ticked | Sign in once as the user to activate it, or recreate it with **Send email invite** unticked. Check the checkbox and save |
| Token request fails with NXDOMAIN | The Identity tenant ID is wrong; it is not the subdomain | Use the ID from the Identity Administration URL, in lowercase |
| Secrets Hub returns 403 "member of the Secrets Hub role" | The service user is not in the Secrets Hub administrator role | Add it, then retry |
| Privilege Cloud returns 403 "unauthorized" on a safe | The administrators role can list safes but cannot change a safe it is not a member of | Safes the demo creates include the service user automatically. For any other safe, add the user as a member first |
| Secrets Manager returns 404 for a secret | The workload has no permission. Secrets Manager returns 404, not 403, to avoid revealing that the secret exists | Check the workload's grant |
| Secrets Hub inventory is missing new secrets | Scheduled scans run hours apart | Start a scan of the store in the console, then run `make questions`. Saving without a change does not start one. A scan that ran while the hosts were off fails, and `make questions` ignores it |
| `make` says config.env is missing | The settings file has not been created | `cp config.env.example config.env`, then fill it in |
| Secrets Hub cannot enumerate Vault | Vault's `LIST` method is blocked by an HTTP proxy or CDN in front of it | Use the bundled reverse proxy; do not put CloudFront in front of Vault |
| A Secrets Hub AWS store never connects | The store is using the API's default `TENANT_ROLE` | `tenant/secretshub.py` sets `GLOBAL_ROLE_EXTERNAL_ID`. In the console choose **Global role with External ID** |
| Secrets Hub's Vault connection test says "Please try again in a few minutes" | Private access is on | Turn private access off for this store |
| Secrets Manager exchange returns a bare 401 for a SWA workload | The workload has no `authn-jwt/<authenticator>/sub` annotation, or no grant | `tenant/` adds both. Being attested does not mean being authorised |
| A new SWA rule has no effect | The SWA server pulls configuration every 15 minutes | Wait for the next pull |
| A rotation job is never picked up, with no log on the connector | The account has no network, so the job goes to a pool with no connector | Create the account in the console with the right network; see the connector runbook |
| Rotation fails after a password containing `=` | The connector's login may not accept `=` in the connection string | `make rotation-repair`, and forbid `=` on the platform |
| A password is refused with `EPVWF061E` | The platform requires 2+ upper, 2+ lower and 1+ digit | Set one that complies |
| An IAM change works only some of the time | IAM propagation; it took about 7 minutes here | Make IAM changes well before a session |
| After `make pack` and `make unpack`, SWA fails | k3s has new service-account keys | `make swa-register` |
| The portal shows one failure after a start | It asked for an identity before the SWA agent was ready | Expected. It recovers by itself |
| Every tool appears for every person | The broker lists all tools and decides when one is called | Test with a real call, not a tool count |
| The AI agent refuses every call for one person | That browser profile holds another person's sign-in | Use a separate browser profile per person |

---

## 11. Repository layout

```
README.md              this file
docs/SCENARIOS.md      the original seven scenarios, in detail
docs/ARCHITECTURE.md   what runs, how each workload proves who it is, and the limits
Makefile               every deployment and operation: make help
config.env.example     deployment settings to copy to config.env (nothing secret; credentials go in .env)
scripts/bootstrap.sh   the one-time bootstrap
scripts/prove-boundary.py  checks that the today path contains no Idira
infra/terraform/       AWS infrastructure: env (removed by Pack) and control (kept)
infra/k8s/             Kubernetes manifests
datacentre/            the "data centre" containers
apps/                  the status page, the control page and every demo workload
tenant/                tenant configuration by API: apply, verify, destroy
runbook/               console steps, only for anything with no API
```
