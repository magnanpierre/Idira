"""Secrets Hub: the AWS Secrets Manager store and the sync policy, by API.

    python3 tenant/secretshub.py apply     create what is missing
    python3 tenant/secretshub.py verify    read the stores and policies back
    python3 tenant/secretshub.py destroy   disable and delete the policy, then the store

  store   medcare-week AWS us-east-1   AWS Secrets Manager in the demo account,
                                       reached through the tenant's existing
                                       Secrets Hub trust role (by NAME, not ARN)
  policy  MedCare EHR Telehealth to AWS   the MedCare-EHR-Telehealth safe -> that store:
                                       telehealth's accounts only. Secrets Hub names
                                       each target secret after the safe, and the
                                       trust role may write only that prefix
                                       (infra/terraform/env/secretshub.tf). Policy
                                       names allow no hyphens.

The source is the tenant's built-in Privilege Cloud store (type PAM_PCLOUD);
this module finds it and never creates or deletes it.

Destroy disables and deletes the policy before the store: a live policy writes
the secrets back as fast as they are deleted.

The HashiCorp Vault store is added once Vault and its DNS name exist.
"""

import sys

from common import ApiError, SETTINGS, SUBDOMAIN, required, platform_token, request, say
SAFE = "MedCare-EHR-Telehealth"

API = f"https://{SUBDOMAIN}.secretshub.cyberark.cloud/api"
# The console names an AWS store "<account alias> - <region name>" and renames
# it to that on any edit, so the code uses the same name.
AWS_STORE = "medcare-week - US East (N. Virginia)"
POLICY = "MedCare EHR Telehealth to AWS"
RETIRED_POLICIES = ["MedCare EHR Week to AWS"]  # its safe was split per workload
TRUST_ROLE = required("SECRETSHUB_TRUST_ROLE")


def headers():
    return {"Authorization": f"Bearer {platform_token()}", "Accept": "application/json"}


def stores(h):
    return request("GET", f"{API}/secret-stores", headers=h)[1].get("secretStores", [])


def policies(h):
    return request("GET", f"{API}/policies", headers=h)[1].get("policies", [])


def by_name(items, name):
    return next((i for i in items if i.get("name") == name), None)


def apply():
    h = headers()
    all_stores = stores(h)
    pam = next((s for s in all_stores if s.get("type") == "PAM_PCLOUD"), None)
    if not pam:
        sys.exit("the tenant has no Privilege Cloud source store (type PAM_PCLOUD)")
    say(f"  found    source store {pam['name']} ({pam['id']})")

    aws = by_name(all_stores, AWS_STORE)
    if aws:
        say(f"  exists   store {AWS_STORE}")
    else:
        _, aws = request("POST", f"{API}/secret-stores", {
            "type": "AWS_ASM",
            "name": AWS_STORE,
            "description": "MedCare week demo: AWS Secrets Manager in the demo account",
            "data": {
                "accountId": SETTINGS["EXPECTED_ACCOUNT"],
                "accountAlias": SETTINGS.get("PROJECT", "medcare-week"),
                "regionId": SETTINGS.get("AWS_REGION", "us-east-1"),
                "roleName": TRUST_ROLE,
                # The trust role trusts CyberArk's global DelegatorRole with an
                # external ID. The API's default (TENANT_ROLE) never connects:
                # "There's an issue with the CyberArk Secrets Hub Tenant Role".
                "authenticationMethod": "GLOBAL_ROLE_EXTERNAL_ID",
            },
        }, h, expect=(200, 201))
        say(f"  created  store {AWS_STORE} ({aws.get('id')})")

    for old in RETIRED_POLICIES:
        policy = by_name(policies(h), old)
        if policy:
            request("PUT", f"{API}/policies/{policy['id']}/state", {"action": "disable"}, h, expect=(200, 204))
            request("DELETE", f"{API}/policies/{policy['id']}", headers=h, expect=(200, 204))
            say(f"  retired  policy {old}")

    if by_name(policies(h), POLICY):
        say(f"  exists   policy {POLICY}")
    else:
        _, created = request("POST", f"{API}/policies", {
            "name": POLICY,
            "description": "MedCare week demo: the telehealth EHR accounts to AWS Secrets Manager",
            "source": {"id": pam["id"]},
            "target": {"id": aws["id"]},
            "filter": {"type": "PAM_SAFE", "data": {"safeName": SAFE}},
        }, h, expect=(200, 201))
        say(f"  created  policy {POLICY} ({created.get('id')})")
    verify(h)


def verify(h=None):
    h = h or headers()
    say("--- stores")
    for s in stores(h):
        say(f"    {s.get('type'):<12} {s.get('name'):<40} {s.get('state')}")
    say("--- policies")
    for p in policies(h):
        say(f"    {p.get('name'):<32} {p.get('state')}  filter={p.get('filter')}"[:200])


def destroy():
    h = headers()
    policy = by_name(policies(h), POLICY)
    if policy:
        request("PUT", f"{API}/policies/{policy['id']}/state", {"action": "disable"}, h,
                expect=(200, 204))
        request("DELETE", f"{API}/policies/{policy['id']}", headers=h, expect=(200, 204))
        say(f"  deleted  policy {POLICY}")
    store = by_name(stores(h), AWS_STORE)
    if store:
        request("DELETE", f"{API}/secret-stores/{store['id']}", headers=h, expect=(200, 204))
        say(f"  deleted  store {AWS_STORE}")


if __name__ == "__main__":
    {"apply": apply, "verify": verify, "destroy": destroy}.get(
        sys.argv[1] if len(sys.argv) > 1 else "verify", lambda: sys.exit(__doc__))()
