"""The evidence behind the status page's three questions: what Idira's own services say.

    python3 tenant/questions.py [file]    write it as JSON (make questions publishes it)

Run from the operator's machine, with the service user in .env: the demo host holds no Idira
admin credential, and this does not add one. So it is a snapshot, and the page says when.

Read only, and metadata only: names, counts, dates and identities. No call here can return a
secret's value. Secrets Hub's inventory, scans and policies; the tenant's audit for who read
what. Only MedCare's identities are counted, because the tenant is shared with other demos.
"""

import collections
import json
import os
import subprocess
import sys
import time
import urllib.parse

import privilegecloud as pc
from common import SECRETS_MANAGER, SETTINGS, SUBDOMAIN, platform_token, request, secrets_manager_headers

HUB = f"https://{SUBDOMAIN}.secretshub.cyberark.cloud/api"
AUDIT = f"https://{SUBDOMAIN}-us-east-1.audit.cyberark.cloud/api/audits"
GATEWAY = f"https://{SUBDOMAIN}.aigw.cyberark.cloud/api"
PROJECT = SETTINGS.get("PROJECT", "medcare-week")
AWS_ENV = {**os.environ, "AWS_PROFILE": SETTINGS.get("AWS_PROFILE", "demo"), "AWS_REGION": SETTINGS.get("AWS_REGION", "us-east-1"), "AWS_PAGER": ""}
MONDAY_KEYS = ["agent", "ci", "imaging", "portal", "telehealth"]
GRANT_GROUPS = [("The clearinghouse key", f"data/{PROJECT}/billing/consumers"), ("The FHIR gateway's secret", f"data/{PROJECT}/clinical/consumers"),
                ("The portal's database account", f"data/{PROJECT}/portal/consumers"), ("Safe MedCare-EHR-HL7", "data/vault/MedCare-EHR-HL7/delegation/consumers"),
                ("Safe MedCare-EHR-Pharmacy", "data/vault/MedCare-EHR-Pharmacy/delegation/consumers")]
BETA = "application/x.secretshub.beta+json"
WINDOW_MINUTES = 30
MAX_RECORDS = 12000
KINDS = {"AWS_ASM": "AWS Secrets Manager", "HASHICORP_VAULT": "HashiCorp Vault", "PAM_PCLOUD": "Privilege Cloud"}


def get(url, headers, accept="application/json"):
    return request("GET", url, headers={**headers, "Accept": accept}, expect=(200,))[1]


def how_it_proves(username):
    """Which authenticator a reader used, from its identity's name."""
    if "spiffe://" in username:
        return "SPIFFE, from Secure Workload Access"
    if "/github" in username or "portal-deploy" in username:
        return "GitHub's token for the run"
    return "its AWS role"


def is_medcare(secret):
    """The tenant holds other demos' secrets too. These are the ones this demo owns."""
    name = secret.get("name", "")
    return secret.get("storeName") == "medcare" or "MedCare-EHR" in name or name.startswith("medcare-week/") or "-ehr_" in name


def aws_tags(secret_id):
    out = subprocess.run(["aws", "secretsmanager", "describe-secret", "--secret-id", secret_id, "--query", "Tags", "--output", "json"],
                         capture_output=True, text=True, env=AWS_ENV, timeout=30)
    return {t["Key"]: t["Value"] for t in json.loads(out.stdout or "[]")} if out.returncode == 0 else {}


def safes_and_accounts(h):
    """Who created each MedCare safe, and which safe holds each account: Privilege Cloud's own record."""
    body = get(f"{pc.API}/Safes?limit=100&extendedDetails=true", h)
    creators = {s["safeName"]: (s.get("creator") or {}).get("name") for s in body.get("value", []) if "MedCare-EHR" in s["safeName"]}
    accounts = {}
    for safe in creators:
        found = get(f"{pc.API}/Accounts?filter=" + urllib.parse.quote(f"safeName eq {safe}"), h)
        accounts.update({a["name"]: safe for a in found.get("value", [])})
    return creators, accounts


def owner_of(secret, creators, accounts):
    """Each store's real record. Vault's is added on the host: questions-in.sh."""
    if secret.get("storeName") == "Privilege Cloud":
        return creators.get(accounts.get(secret["name"]))
    if secret.get("vendorType") == "AWS":
        tags = aws_tags(secret["name"])
        return tags.get("Owner") or creators.get(tags.get("CyberArk Safe"))
    return None


def discover(h, creators, accounts):
    stores = get(f"{HUB}/secret-stores", h)["secretStores"]
    every = get(f"{HUB}/secrets?limit=100", h)["secrets"]
    secrets = [s for s in every if is_medcare(s)]
    scans = get(f"{HUB}/scans", h, BETA)
    scans = scans.get("scans") or next((v for v in scans.values() if isinstance(v, list)), [])
    rows = []
    for store in stores:
        mine = [s for s in secrets if s.get("storeId") == store["id"]]
        scanned = [s for s in scans if (s.get("metadata") or {}).get("storeId") == store["id"]]
        rows.append({"name": store["name"], "kind": KINDS.get(store["type"], store["type"]), "state": store.get("state"),
                     "secrets": len(mine), "onboarded": sum(bool(s.get("onboarded")) for s in mine),
                     # A failed scan read nothing, so it does not count as a scan.
                     "last_scan": max((s.get("finishedAt") or "" for s in scanned if s.get("status") == "SUCCESS"), default="") or None,
                     "secrets_list": sorted(({"name": s["name"], "owner": owner_of(s, creators, accounts)} for s in mine), key=lambda x: x["name"])})
    return {"stores": rows, "total": len(secrets), "onboarded": sum(bool(s.get("onboarded")) for s in secrets),
            "other_secrets": len(every) - len(secrets)}


def records(h):
    now = int(time.time() * 1000)
    url, rows = f"{AUDIT}?fromDate={now - WINDOW_MINUTES * 60000}&toDate={now}", []
    while url and len(rows) < MAX_RECORDS:
        page = get(url, h) or {}
        rows += page.get("data") or []
        url = (page.get("paging") or {}).get("next")
    return rows, bool(url)


def old_keys():
    """The long-lived Monday keys, from IAM. Their status, never the keys."""
    rows = []
    for name in MONDAY_KEYS:
        user = f"{PROJECT}-monday-{name}"
        out = subprocess.run(["aws", "iam", "list-access-keys", "--user-name", user, "--query", "AccessKeyMetadata[].Status", "--output", "json"],
                             capture_output=True, text=True, env=AWS_ENV, timeout=30)
        states = json.loads(out.stdout or "[]") if out.returncode == 0 else ["unknown"]
        rows.append({"user": user, "state": ",".join(states) or "no key"})
    return rows


def control(rows):
    readers = collections.Counter(r["username"] for r in rows
                                  if r.get("action") == "fetch-fetch" and "medcare" in str(r.get("username")))
    return {"readers": [{"identity": name.split("/")[-1], "proves_with": how_it_proves(name), "reads": count}
                        for name, count in readers.most_common()], "reads": sum(readers.values()), "old_keys": old_keys()}


def grants():
    """Who may read what, from Secrets Manager's own groups."""
    h, rows = secrets_manager_headers(), []
    for label, group in GRANT_GROUPS:
        role = request("GET", f"{SECRETS_MANAGER}/roles/conjur/group/{urllib.parse.quote(group, safe='')}?members", headers=h, expect=(200,))[1]
        members = sorted(m["member"].split(":", 2)[-1].split("/")[-1] for m in role if m.get("member", "").split(":")[1:2] == ["host"])
        rows.append({"what": label, "who": members})
    return rows


def named(items):
    return [o.get("name") for o in items or [] if o.get("name")]


def accountable(h, creators):
    """Every MedCare object Idira can name an owner on, and who it names."""
    auth = {"Authorization": h["Authorization"]}
    agents = get(f"{GATEWAY}/agents", auth, "application/x.agents.beta+json")["agents"]
    policies = get(f"{GATEWAY}/policies", auth, "application/x.policies.beta+json")["policies"]
    rows = [{"kind": "Safe", "name": safe, "owners": [who] if who else []} for safe, who in sorted(creators.items())]
    rows += [{"kind": "AI agent", "name": a["name"], "owners": named(a.get("owners"))} for a in agents if a["name"].startswith("medcare-")]
    rows += [{"kind": "AI policy", "name": p["name"], "owners": named(p.get("owners")), "access": p.get("accessType")} for p in policies if p["name"].startswith("MedCare")]
    return rows


def govern(rows, h, creators):
    policies = get(f"{HUB}/policies", h)["policies"]
    mine = [r for r in rows if "medcare" in json.dumps(r, default=str).lower()]
    by_service = collections.Counter(str(r.get("serviceName")) for r in mine)
    return {"policies": [{"name": p["name"], "state": (p.get("state") or {}).get("current"), "created_by": p.get("createdBy"),
                          "safe": ((p.get("filter") or {}).get("data") or {}).get("safeName")} for p in policies],
            "audit_records": len(mine), "by_service": dict(by_service.most_common()),
            "syncs": sum(r.get("action") == "Sync secret" for r in mine),
            "failures": sum(r.get("auditType") == "Failure" for r in mine),
            "accountable": accountable(h, creators), "grants": grants()}


def collect():
    h = {"Authorization": f"Bearer {platform_token()}"}
    rows, cut_short = records(h)
    creators, accounts = safes_and_accounts({**h, "Content-Type": "application/json"})
    return {"at": time.time(), "window_minutes": WINDOW_MINUTES, "cut_short": cut_short,
            "discover": discover(h, creators, accounts), "control": control(rows), "govern": govern(rows, h, creators)}


if __name__ == "__main__":
    evidence = json.dumps(collect(), indent=1, default=str)
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w", encoding="utf-8") as f:
            f.write(evidence)
    else:
        print(evidence)
