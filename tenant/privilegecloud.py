"""Privilege Cloud: the demo's safe and its members, by API.

    python3 tenant/privilegecloud.py apply     create the four safes, add their members
    python3 tenant/privilegecloud.py verify    read them back
    python3 tenant/privilegecloud.py destroy   delete the safes' accounts, then the safes
    python3 tenant/privilegecloud.py retire-legacy   delete the first, shared MedCare-EHR-Week

    python3 tenant/privilegecloud.py onboard ROLE...   onboard EHR accounts (ehr_admin first)
    python3 tenant/privilegecloud.py reconcile ROLE    the vault sets ROLE's password, as ehr_admin
    python3 tenant/privilegecloud.py change ROLE       the vault changes ROLE's password, as ROLE
    python3 tenant/privilegecloud.py status [ROLE...]  each account's last rotation result

The safe holds the accounts MedCare owns and rotates: the EHR database
accounts, in dual-account pairs. Accounts are added once the database exists.

Members, with the permissions the earlier demos found each one needs:
  SecretsHub    syncs the safe to AWS Secrets Manager. Without "access without
                confirmation" it reports "Safe not found".
  Conjur Sync   makes the safe appear in Secrets Manager as data/vault/<safe>.

The service user that creates the safe becomes a member automatically, which
is what lets this module delete it later. An administrators role alone cannot
change a safe it is not a member of.

Retention is 0 days, so a deleted safe goes immediately instead of waiting out
a retention period.
"""

import json
import secrets
import subprocess
import sys
import time
import urllib.parse

from common import ApiError, SETTINGS, required, SUBDOMAIN, platform_token, request, say

API = f"https://{SUBDOMAIN}.privilegecloud.cyberark.cloud/PasswordVault/API"

# One safe per workload: a synced safe has ONE consumers group in Secrets
# Manager, readable as a whole, so safe membership is the access control.
# ehr_admin, which can reset every other account, is synced nowhere.
SECRETS_HUB = {"listAccounts": True, "retrieveAccounts": True, "viewSafeMembers": True,
               "accessWithoutConfirmation": True}
CONJUR_SYNC = {"useAccounts": True, "retrieveAccounts": True, "listAccounts": True,
               "accessWithoutConfirmation": True}
# The operator (a person): adds accounts in the UI (an account's network can
# only be set there) and runs rotations; never reads a password.
OPERATOR = required("PRIVILEGE_CLOUD_OPERATOR")
OPERATOR_PERMISSIONS = {
    "listAccounts": True, "addAccounts": True, "updateAccountContent": True, "updateAccountProperties": True,
    "deleteAccounts": True, "initiateCPMAccountManagementOperations": True, "specifyNextAccountContent": True,
    "viewAuditLog": True, "viewSafeMembers": True,
    "useAccounts": False, "retrieveAccounts": False, "manageSafe": False, "manageSafeMembers": False}

SAFES = {
    "MedCare-EHR-Admin": {"description": "MedCare week: the EHR database's reconcile account. Synced nowhere",
                          "accounts": ["ehr_admin"], "members": {}},
    "MedCare-EHR-HL7": {"description": "MedCare week: the HL7 bridge's EHR accounts (dual pair)",
                        "accounts": ["ehr_hl7_a", "ehr_hl7_b"], "members": {"Conjur Sync": CONJUR_SYNC}},
    "MedCare-EHR-Pharmacy": {"description": "MedCare week: the pharmacy sync's EHR accounts (dual pair)",
                             "accounts": ["ehr_pharm_a", "ehr_pharm_b"], "members": {"Conjur Sync": CONJUR_SYNC}},
    "MedCare-EHR-Telehealth": {"description": "MedCare week: telehealth's EHR accounts, synced to AWS Secrets Manager",
                               "accounts": ["ehr_tele_a", "ehr_tele_b"], "members": {"SecretsHub": SECRETS_HUB}},
}
SAFE_OF = {acct: safe for safe, c in SAFES.items() for acct in c["accounts"]}
LEGACY_SAFE = "MedCare-EHR-Week"  # the first, shared safe: removed by `retire-legacy`
SAFE = LEGACY_SAFE


# --- EHR accounts -----------------------------------------------------------
# Rotated by the Secrets Rotation Service on this demo's connector (the tenant
# is configured for SRS, not CPM), with the tenant's PostgreSQL platform
# (PMODBC, the 32-bit PostgreSQL Unicode ODBC driver on the connector).
#
# ehr_admin is onboarded with its real password (the host recorded it in
# /medcare-week/monday/ehr-admin). Every other account is onboarded with a
# throwaway value and then RECONCILED: the vault logs in as ehr_admin and sets
# a password only it knows. Nobody ever holds one.

PLATFORM = "PostgreSQL"
DATABASE = "ehr"
EHR_ADMIN_PARAMETER = f"/{SETTINGS.get('PROJECT', 'medcare-week')}/monday/ehr-admin"
RECONCILE = "ehr_admin"


def parameter(name):
    out = subprocess.run(["aws", "ssm", "get-parameter", "--name", name, "--with-decryption",
                          "--query", "Parameter.Value", "--output", "text",
                          "--profile", SETTINGS.get("AWS_PROFILE", "demo"),
                          "--region", SETTINGS.get("AWS_REGION", "us-east-1")],
                         capture_output=True, text=True)
    if out.returncode != 0 or out.stdout.startswith("placeholder"):
        sys.exit(f"{name} is not recorded yet: run make scenario3-prepare")
    return json.loads(out.stdout)


def find_account(h, role, safe=None):
    """The account for a database role, in its own safe (or the one given)."""
    safe = safe or SAFE_OF.get(role, LEGACY_SAFE)
    _, found = request("GET", f"{API}/Accounts?filter=" + urllib.parse.quote(f"safeName eq {safe}")
                       + "&search=" + urllib.parse.quote(role), headers=h)
    for a in found.get("value", []):
        if a.get("userName") == role:
            return a
    return None


def onboard(roles):
    h = headers()
    admin = parameter(EHR_ADMIN_PARAMETER)
    for role in roles:
        if find_account(h, role):
            say(f"  exists   account {role}")
            continue
        body = {
            "name": role, "address": admin["address"], "userName": role,
            "platformId": PLATFORM, "safeName": SAFE_OF[role], "secretType": "password",
            # ehr_admin: its real password. Others: a value that matches
            # nothing, replaced by the first reconcile.
            "secret": admin["password"] if role == RECONCILE else secrets.token_hex(24),
            "platformAccountProperties": {"Port": "5432", "Database": DATABASE},
            "secretManagement": {"automaticManagementEnabled": True},
        }
        _, created = request("POST", f"{API}/Accounts", body, h, expect=(200, 201))
        say(f"  onboarded {role} (id {created['id']})")
        if role != RECONCILE:
            link_reconcile(h, created["id"])


def link_reconcile(h, account_id):
    # extraPasswordIndex 3 = the reconcile account. Linked by the account's
    # NAME, which the UI makes up (Database-PostgreSQL-<address>-<user>), so
    # it is looked up rather than assumed.
    admin = find_account(h, RECONCILE) or sys.exit(f"no {RECONCILE} account in {SAFE_OF[RECONCILE]}")
    request("POST", f"{API}/Accounts/{account_id}/LinkAccount",
            {"safe": SAFE_OF[RECONCILE], "extraPasswordIndex": 3, "name": admin["name"], "folder": "Root"},
            h, expect=(200, 201, 204))
    say(f"    linked reconcile account {admin['name']}")


ROTATION = f"https://us-east-1.rotation.privilegecloud.cyberark.cloud/api/rotation"
JOB_TYPES = {"Reconcile": "RECONCILE_SECRET", "Change": "CHANGE_SECRET", "Verify": "VERIFY_SECRET"}


def action(role, verb):
    """Ask for a rotation action and wait for THAT job in the Secrets Rotation
    Service: the vault's own status keeps the previous result until then."""
    h = headers()
    a = find_account(h, role) or sys.exit(f"no account {role} in {SAFE_OF.get(role)}")
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    body = {"ChangeEntireGroup": False} if verb == "Change" else None
    request("POST", f"{API}/Accounts/{a['id']}/{verb}", body, h, expect=(200, 204))
    say(f"  {verb.lower()} requested for {role}; waiting for the Secrets Rotation Service")
    job = {}
    for _ in range(40):
        time.sleep(10)
        _, s = request("GET", f"{ROTATION}/accounts/{a['id']}", headers={**h, "Accept": "application/json"}, expect=(200,))
        job = s["schedule"].get("lastJob") or {}
        if not s["schedule"].get("activeJob") and job.get("type") == JOB_TYPES[verb] and job.get("createdAt", "") >= start:
            break
    say(f"  {role}: {job.get('type')} {job.get('status')} ({job.get('createdAt')})")
    return job.get("status")


def status(roles):
    h = headers()
    accounts = {"value": []}
    for safe in SAFES:
        accounts["value"] += request("GET", f"{API}/Accounts?filter=" + urllib.parse.quote(f"safeName eq {safe}"), headers=h)[1].get("value", [])
    for a in accounts.get("value", []):
        if roles and a.get("userName") not in roles:
            continue
        sm = a.get("secretManagement", {})
        stamp = lambda t: time.strftime("%H:%M:%SZ", time.gmtime(t)) if t else "-"
        say(f"  {a.get('userName'):<12} {sm.get('status') or 'never rotated':<14} "
            f"changed {stamp(sm.get('lastModifiedTime'))}  reconciled {stamp(sm.get('lastReconciledTime'))}"
            + (f"  ({sm.get('manualManagementReason')})" if sm.get('manualManagementReason') else ""))


def headers():
    return {"Authorization": f"Bearer {platform_token()}", "Content-Type": "application/json"}


def safe_url(safe):
    return f"{API}/Safes/{urllib.parse.quote(safe, safe='')}"


def get_safe(h, safe):
    try:
        return request("GET", safe_url(safe), headers=h, expect=(200,))[1]
    except ApiError as e:
        if e.status == 404:
            return None
        raise


def apply():
    h = headers()
    for safe, config in SAFES.items():
        if get_safe(h, safe):
            say(f"  exists   safe {safe}")
        else:
            request("POST", f"{API}/Safes", {"safeName": safe, "description": config["description"],
                                             "numberOfDaysRetention": 0, "olacEnabled": False}, h, expect=(200, 201))
            say(f"  created  safe {safe}")
        _, current = request("GET", f"{safe_url(safe)}/Members?limit=100", headers=h)
        present = {m["memberName"] for m in current.get("value", [])}
        for name, permissions in {**config["members"], OPERATOR: OPERATOR_PERMISSIONS}.items():
            if name in present:
                say(f"    exists member {name}")
                continue
            request("POST", f"{safe_url(safe)}/Members",
                    {"memberName": name, "memberType": "User", "permissions": permissions}, h, expect=(200, 201))
            say(f"    added  member {name}")
    verify(h)


def verify(h=None):
    h = h or headers()
    for safe in list(SAFES) + [LEGACY_SAFE]:
        found = get_safe(h, safe)
        if not found:
            say(f"--- safe {safe}: {'absent (retired)' if safe == LEGACY_SAFE else 'MISSING'}")
            continue
        _, members = request("GET", f"{safe_url(safe)}/Members?limit=100", headers=h)
        _, accounts = request("GET", f"{API}/Accounts?filter=" + urllib.parse.quote(f"safeName eq {safe}"), headers=h)
        say(f"--- safe {safe}: members {sorted(m['memberName'] for m in members.get('value', []))}, "
            f"accounts {sorted(a['userName'] for a in accounts.get('value', []))}")


def retire_legacy():
    """Delete the first, shared safe and its accounts (all re-added per workload)."""
    h = headers()
    if not get_safe(h, LEGACY_SAFE):
        say(f"  absent   safe {LEGACY_SAFE}")
        return
    _, accounts = request("GET", f"{API}/Accounts?filter=" + urllib.parse.quote(f"safeName eq {LEGACY_SAFE}"), headers=h)
    for a in accounts.get("value", []):
        request("DELETE", f"{API}/Accounts/{a['id']}", headers=h, expect=(200, 204))
        say(f"  deleted  account {a['userName']} ({a['id']})")
    request("DELETE", safe_url(LEGACY_SAFE), headers=h, expect=(200, 204))
    say(f"  deleted  safe {LEGACY_SAFE}")


def destroy():
    h = headers()
    for safe in list(SAFES) + [LEGACY_SAFE]:
        if not get_safe(h, safe):
            continue
        _, accounts = request("GET", f"{API}/Accounts?filter=" + urllib.parse.quote(f"safeName eq {safe}"), headers=h)
        for a in accounts.get("value", []):
            request("DELETE", f"{API}/Accounts/{a['id']}", headers=h, expect=(200, 204))
            say(f"  deleted  account {a['userName']}")
        request("DELETE", safe_url(safe), headers=h, expect=(200, 204))
        say(f"  deleted  safe {safe}")


if __name__ == "__main__":
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else "verify"), sys.argv[2:]
    if cmd == "onboard" and args:
        onboard(args)
    elif cmd in ("reconcile", "change") and len(args) == 1:
        action(args[0], cmd.capitalize())
    elif cmd == "status":
        status(args)
    else:
        {"apply": apply, "verify": verify, "destroy": destroy, "retire-legacy": retire_legacy}.get(
            cmd, lambda: sys.exit(__doc__))()
