"""Secure AI agents: the agent that runs without a person, by API.

    python3 tenant/secureai.py apply      register it (the console's form has no SPIFFE field)
    python3 tenant/secureai.py policy     its autonomous policy (idempotent)
    python3 tenant/secureai.py owners     name the same owners on it and its policy as the other MedCare agent has
    python3 tenant/secureai.py verify     read it back
    python3 tenant/secureai.py destroy    remove it (asks first)
    python3 tenant/secureai.py retire-first   remove the first registration, medcare-reminders-agent (asks first)

Idempotent: apply creates it only if it is missing, and never changes what exists. This
touches no other agent: medcare-clinical-assistant, and other demos' agents, stay as they are.

The agent proves who it is with its SPIFFE identity. The response to the POST also holds a
client secret for an OAuth2 descriptor that an autonomous agent does not use. It is shown once,
and is neither printed nor kept here.

Apply and destroy change the tenant's agents, so run them by hand.
"""

import sys

from common import SUBDOMAIN, ApiError, platform_token, request, say

API = f"https://{SUBDOMAIN}.aigw.cyberark.cloud/api/agents"
ACCEPT = "application/x.agents.beta+json"
NAME = "medcare-reminders"
SPIFFE_ID = "spiffe://medcare.health/cloud/ns/agents/sa/reminders-agent"
# Registered first, on the other agent's identity. The API changes only an agent's name,
# description, owners and tags, so a new identity is a new registration.
FIRST_NAME = "medcare-reminders-agent"
SPIFFE_DESCRIPTOR = {"type": "jwt-svid", "subType": "built-in-jwks", "data": {"sub": SPIFFE_ID}}

POLICIES = f"https://{SUBDOMAIN}.aigw.cyberark.cloud/api/policies"
POLICIES_ACCEPT = "application/x.policies.beta+json"
POLICY_NAME = "MedCare reminders job"
# The server's id and the form of a tool's id, as the console wrote them on 2026-11-05.
MCP_SERVER_ID = "a1e1771c-02c5-490d-b8a1-597e169ec292"
MCP_SERVER_NAME = "medcare-clinical-mcp"
POLICY_TOOLS = ["list_appointments", "send_patient_message"]


def headers():
    return {"Authorization": f"Bearer {platform_token()}", "Accept": ACCEPT}


def find(h, name=NAME):
    _, body = request("GET", API, headers=h, expect=(200,))
    return next((a for a in body["agents"] if a["name"] == name), None)


def describe(agent):
    say(f"  {agent['name']}: id {agent['id']}, type {agent['type']}, state {agent['status']['state']}")
    for d in agent.get("authnDescriptors") or []:
        say(f"    authn {d.get('type')} / {d.get('subType')} {(d.get('data') or {}).get('sub') or ''}")


def apply():
    h = headers()
    existing = find(h)
    if existing:
        say("  exists")
        return describe(existing)
    # CUSTOM agents must have a redirect URL. This one never does a sign-in, so it is on a
    # reserved domain that can never route anywhere.
    request("POST", API, {"name": NAME, "type": "CUSTOM", "agentSubtype": NAME,
                          "redirectCallbackUrls": ["https://medcare-reminders.example/unused"],
                          "description": "MedCare's nightly reminders job: runs with no person, by its SPIFFE identity. Synthetic data.",
                          "authnDescriptors": [SPIFFE_DESCRIPTOR]}, h, expect=(200, 201))
    say("  created")
    describe(find(h))


def policy():
    h = headers()
    agent = find(h)
    if not agent:
        sys.exit(f"  {NAME}: absent; register it first")
    p = {**h, "Accept": POLICIES_ACCEPT}
    _, body = request("GET", POLICIES, headers=p, expect=(200,))
    existing = next((x for x in body["policies"] if x["name"] == POLICY_NAME), None)
    if existing:
        say("  exists")
    else:
        tools = [f"mcp:{MCP_SERVER_ID}:{tool}__{MCP_SERVER_NAME}" for tool in POLICY_TOOLS]
        request("POST", POLICIES, {"name": POLICY_NAME, "accessType": "AUTONOMOUS", "state": "ENABLED",
                                   "description": "The reminders agent may read the schedule and send a message, and nothing else.",
                                   "agent": [{"conditions": [{"op": "in", "key": "id", "value": [agent["id"]]}]}],
                                   "resources": [{"conditions": [{"op": "in", "key": "id", "value": tools}]}]}, p, expect=(200, 201))
        say("  created")
        _, body = request("GET", POLICIES, headers=p, expect=(200,))
        existing = next(x for x in body["policies"] if x["name"] == POLICY_NAME)
    ids = existing["agent"][0]["conditions"][0]["value"]
    say(f"  {existing['name']}: {existing['accessType']}, {existing['state']}, for this agent: {agent['id'] in ids}")
    say(f"    tools {[r.split(':')[-1].split('__')[0] for r in existing['resources'][0]['conditions'][0]['value']]}")


def owners():
    h = headers()
    agent = find(h)
    named = (find(h, "medcare-clinical-assistant") or {}).get("owners")
    if not agent or not named:
        sys.exit("  needs this agent, and medcare-clinical-assistant with an owner")
    request("PUT", f"{API}/{agent['id']}", {"owners": named}, h, expect=(200, 204))
    say(f"  agent {NAME}: {[o['name'] for o in named]}")
    p = {**h, "Accept": POLICIES_ACCEPT}
    _, body = request("GET", POLICIES, headers=p, expect=(200,))
    policy = next(x for x in body["policies"] if x["name"] == POLICY_NAME)
    request("PUT", f"{POLICIES}/{policy['id']}", {"owners": named}, p, expect=(200, 204))
    say(f"  policy {POLICY_NAME}: {[o['name'] for o in named]}")


def verify():
    agent = find(headers())
    if not agent:
        sys.exit(f"  {NAME}: absent")
    describe(agent)
    if not any(d.get("type") == "jwt-svid" and (d.get("data") or {}).get("sub") == SPIFFE_ID for d in agent["authnDescriptors"]):
        sys.exit("  it has no SPIFFE descriptor for that ID")


def destroy(name=NAME):
    h = headers()
    agent = find(h, name)
    if not agent:
        return say("  absent")
    if input(f"Delete {name}? Type its name: ") != name:
        sys.exit("not deleted")
    try:
        request("DELETE", f"{API}/{agent['id']}", headers=h, expect=(200, 202, 204))
    except ApiError as e:
        if e.status != 404:
            raise
    say("  deleted")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "verify"
    if cmd == "apply":
        apply()
    elif cmd == "policy":
        policy()
    elif cmd == "owners":
        owners()
    elif cmd == "verify":
        verify()
    elif cmd == "destroy":
        destroy()
    elif cmd == "retire-first":
        destroy(FIRST_NAME)
    else:
        sys.exit(__doc__)
