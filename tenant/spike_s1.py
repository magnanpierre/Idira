"""Spike S1 (tenant half): a test secret only the probe workload may read.

    python3 tenant/spike_s1.py grant     create the secret, grant the probe
    python3 tenant/spike_s1.py revoke    remove the probe's access (the denial test)
    python3 tenant/spike_s1.py destroy   remove the spike branch entirely

The probe is the workload SWA attested in namespace "spike", service account
"probe". The secret value is random and printed by `grant`, so the host-side
test can show the workload read exactly this value.
"""

import secrets
import sys
import urllib.parse

from common import SECRETS_MANAGER as API, ApiError, request, say, secrets_manager_headers
from swa import AUTHENTICATOR, WORKLOADS_BRANCH

PROBE = f"{WORKLOADS_BRANCH}/spiffe://medcare.health/cloud/ns/spike/sa/probe"
SECRET = "data/medcare-week/spike/probe-secret"
READERS = "data/medcare-week/spike/readers"
APPS = f"conjur/authn-jwt/{AUTHENTICATOR}/apps"

enc = lambda p: urllib.parse.quote(p, safe="")


def load(branch, yaml, h, method="POST"):
    request(method, f"{API}/policies/conjur/policy/{enc(branch)}", yaml,
            {**h, "Content-Type": "text/yaml", "Accept": "application/json"}, expect=(200, 201))


def add_member(group, member, h):
    try:
        request("POST", f"{API}/groups/{enc(group)}/members", {"id": member, "kind": "host"},
                {**h, "Accept": "application/x.secretsmgr.v2+json"}, expect=(200, 201, 204))
        say(f"  granted  {group}")
    except ApiError as e:
        if e.status != 409:
            raise
        say(f"  already  {group}")


def grant():
    h = secrets_manager_headers()
    load("data", "- !policy\n  id: medcare-week\n", h)
    load("data/medcare-week", """- !policy
  id: spike
  body:
  - !variable probe-secret
  - !group readers
  - !permit
    role: !group readers
    privilege: [ read, execute ]
    resource: !variable probe-secret
""", h)
    value = f"s1-ok-{secrets.token_hex(4)}"
    request("POST", f"{API}/secrets/conjur/variable/{enc(SECRET)}", value,
            {**h, "Content-Type": "text/plain"}, expect=(200, 201))
    say(f"  secret   {SECRET} = {value}")
    add_member(APPS, PROBE, h)
    add_member(READERS, PROBE, h)


def revoke():
    h = secrets_manager_headers()
    groups = sys.argv[2:] or [READERS, APPS]
    for group in groups:
        try:
            # The member goes in the path: query parameters are rejected (422)
            # and DELETE may not carry a body (400). Verified 2026-11-02.
            request("DELETE", f"{API}/groups/{enc(group)}/members/host/{enc(PROBE)}",
                    headers={**h, "Accept": "application/x.secretsmgr.v2+json"},
                    expect=(200, 204))
            say(f"  revoked  {group}")
        except ApiError as e:
            say(f"  revoke {group}: HTTP {e.status} {e.body[:200]}")


def destroy():
    h = secrets_manager_headers()
    load("data/medcare-week/spike", "[]\n", h, method="PUT")
    load("data/medcare-week", "- !delete\n  record: !policy spike\n", h, method="PATCH")
    say("  removed  data/medcare-week/spike")


if __name__ == "__main__":
    {"grant": grant, "revoke": revoke, "destroy": destroy}.get(
        sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
