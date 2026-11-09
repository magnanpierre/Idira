# C5: the reminders agent, which acts alone

For whoever is deploying the demo, in a terminal and Idira's console. An AI agent with no person signed in: it has
its own pod and SPIFFE ID, holds no secret, and an autonomous policy decides each tool call.

| Value | |
|---|---|
| Agent | `medcare-reminders` |
| SPIFFE ID | `spiffe://medcare.health/cloud/ns/agents/sa/reminders-agent` |
| Policy | `MedCare reminders job`, autonomous: `list_appointments`, `send_patient_message` |
| New rules in SWA | The SWA server pulls its configuration every 15 minutes, so a new identity can wait that long |
| Schedule | Every 45 minutes, while the host and `/mcp` are up. Nothing runs after the 20:00 Chicago stop |

## Set up

**Run `make reminders-agent-tenant`, then `make reminders-agent`.** The first adds the registration rule in SWA, the grant to the model's
credential, the registration, and the policy. The console's form cannot register it: it has no SPIFFE field.

The agent connects once before it shows `ACTIVE`, and a new SWA rule can take 15 minutes to apply. Idira deletes
an agent only when it is suspended, or has never connected.

## Run it, and prove it

```bash
make reminders-agent-run        # wake it now
make reminders-agent-evidence   # job history, tools that reached the server, secrets in the pod spec
```

Then open Idira's audit: the record should show `medcare-reminders` and **No user**.
Nothing is sent: `send_patient_message` is a stand-in.
