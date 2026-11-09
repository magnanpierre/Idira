# Architecture

What runs, how each piece proves who it is, and the limits you should know
before relying on it. For setup, see the [README](../README.md). For the story
told on screen, see [SCENARIOS.md](SCENARIOS.md).

## What runs

```
Linux host (t3a.large, Elastic IP), Windows connector beside it
├── k3s                                    "MedCare cloud"
│   ├── swa-system   SWA server, SWA agent
│   ├── portal       patient portal
│   ├── telehealth   telehealth
│   ├── clinical     HAPI FHIR, its database, FHIR gateway
│   └── agents       MCP server, on-behalf-of agent, reminders agent
└── Docker                                 "MedCare data centre"
    ├── Vault (development mode), Caddy (Let's Encrypt)
    ├── EHR PostgreSQL
    ├── HL7 bridge, pharmacy sync, claims job, imaging export
    └── Gitea (the "public" repository), clearinghouse stand-in

Windows connector ── Secrets Rotation Service, private network ──> EHR PostgreSQL

Serverless: control page (S3, CloudFront, API Gateway, Lambda), attacker and
laptop stand-ins (Lambda, us-west-2), reminders Lambda, nightly stop.
```

The "data centre" is an EC2 host standing in for one, and its workloads use the
host's AWS role to prove who they are. A real data centre would use its own
machine identity. The attacker, laptop, clearinghouse and Gitea are demo
stand-ins and are labelled as such.

## The nine workloads

| Workload | Kind | "Today" credential | With Idira |
|---|---|---|---|
| hl7-bridge | Service on a server | Shared password in a file | AWS role (`authn-iam`); its own account pair from a safe |
| pharmacy-sync | Service on a server | A copy of the same file | AWS role; its own account pair |
| claims-job | Scheduled batch job | Partner key in Vault and pasted in a script | AWS role; a Secrets Manager secret |
| imaging-export | Data pipeline | IAM key, also on a "laptop" | AWS role; 15-minute AWS credentials from the issuer |
| patient-portal | Kubernetes service | Kubernetes Secret and IAM key | SPIFFE identity (SWA); AWS credentials from the issuer |
| telehealth | App on AWS Secrets Manager | Database password read with an IAM key | SPIFFE identity; still reads AWS Secrets Manager, which Secrets Hub keeps in step |
| appointment-reminders | Lambda | Client secret in its environment | The function's execution role |
| ci-pipeline | GitHub Actions | IAM key as a repository secret | GitHub's OIDC token; 15-minute AWS credentials |
| AI agent and MCP server | Kubernetes | One broad client secret | Identity Broker, per person and per tool; the MCP server has a SPIFFE identity |

## Today and with Idira

Each workload reads one setting, `CREDENTIAL_SOURCE`, and has two code paths:
`static` and `idira`. Moving to Idira changes where a workload looks, not what
it does. `scripts/prove-boundary.py` checks that the `static` path contains no
Idira identifiers.

Today's files, IAM keys and repository secrets stay in place when a workload
moves to Idira, until a step removes them. `make keys-off` disables the IAM
keys, and `make ci-secrets-delete` removes the repository's copy.

## Rotation

- Each workload has a pair of accounts, and its own code fails over to the
  other half on an authentication failure. Idira's dual-account feature is not
  configured.
- There is one safe per workload, because a synced safe has a single consumers
  group that reads every account in it.
- Workloads use short-lived connections. On an authentication failure they
  fetch the secret again and retry.
- A rotation reached Secrets Manager about 55 seconds later and AWS Secrets
  Manager about 30 to 60 seconds later. With a single account, those gaps show
  up as failed work, which `DUAL=off` demonstrates.

## The AI agents

- **On behalf of a person:** the agent holds that person's broker token and
  calls tools through the Identity Broker. The broker lists every tool to
  everyone and decides when one is called, so a tool count says nothing about
  policy.
- **Autonomous:** the reminders agent sends a JWT-SVID as its Bearer token, and
  an autonomous policy decides each call. Idira's audit shows **No user**.
- The broker removes the person before calling the MCP server. Idira's broker
  audit is the record that joins person and agent; no single correlation ID
  runs end to end.
- Policy contains what an agent can do. Nothing here detects a prompt injection.

## What Secrets Hub sees

Secrets Hub finds what is in secret stores: AWS Secrets Manager, Vault and
Privilege Cloud. It does not find secrets in files, environment variables or
scripts. Its inventory also has no owner field, so the status page reads owners
from each store's own metadata.

## Limits

- **Single host.** One Linux host and one Windows host, sized for a demo.
- **`/mcp` is open while in use.** The broker calls it anonymously, so it answers
  anyone who learns the URL. Synthetic data only.
- **Vault is in development mode** and in memory. A boot unit restores its
  contents after each start.
- **Sign-ins end when the hosts stop.** Broker tokens are held in memory.
- **Audit volume.** HL7 and pharmacy read Secrets Manager constantly, about 800
  reads each per 15 minutes, which fills the audit view.
- **Regions.** The attacker and laptop stand-ins use us-west-2. The rotation and
  audit addresses assume a tenant in us-east-1.
- **Compliance.** Nothing here makes an organisation HIPAA compliant.
