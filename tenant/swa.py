"""Secure Workload Access: the SPIFFE hierarchy in the tenant, by API.

    python3 tenant/swa.py apply              trust domain, server group, node group
    python3 tenant/swa.py register-server FILE   register the self-hosted SWA server
    python3 tenant/swa.py policies [open]    set the node group's registration policies to the
                                             named workloads below (or "open": none, every
                                             attested workload gets an identity)
    python3 tenant/swa.py verify             read everything back
    python3 tenant/swa.py destroy            remove what apply created (asks first)

Idempotent: apply creates only what is missing and never changes what exists.

  trust domain   medcare.health   PERMANENT: it can never be renamed, and every
                                  SPIFFE ID embeds it. Deleting it is
                                  irreversible and orphans every SVID issued.
  server group   k3s-cloud        node attestation: Kubernetes projected service
                                  account tokens (k8s_psat), cluster key
                                  medcare-k3s
  node group     cloud            workload type kubernetes

Signing stays RSA (RS512, RSA_4096): Secrets Manager's JWT authenticator
accepts RSA only. JWT-SVIDs live 5 minutes. X.509-SVIDs live 10 minutes, the
shortest allowed, so the room sees a renewal.

Endpoints and fields follow the SWA product documentation.
"""

import json
import os
import sys
import urllib.parse

from common import ROOT, SECRETS_MANAGER, V2BETA, ApiError, request, say, secrets_manager_headers

TRUST_DOMAIN = "medcare.health"
SERVER_GROUP = "k3s-cloud"
NODE_GROUP = "cloud"
CLUSTER_KEY = "medcare-k3s"           # must equal the agent's nodeAttestor.k8s_psat.cluster
SERVER_NAME = "medcare-week-swa-server"
AGENT_SERVICE_ACCOUNT = "swa-system:swa-agent"

BASE = f"{SECRETS_MANAGER}/swa/trust-domains"
TD = f"{BASE}/{urllib.parse.quote(TRUST_DOMAIN, safe='')}"
SG = f"{TD}/server-groups/{SERVER_GROUP}"
NG = f"{SG}/node-groups/{NODE_GROUP}"

TRUST_DOMAIN_BODY = {
    "name": TRUST_DOMAIN,
    "jwt": {"signature_algorithm": "RS512", "signing_key_type": "RSA_4096",
            "signing_key_ttl": 86400, "token_ttl": 300},
    "x509": {"workload_ttl": 600},
}

SERVER_GROUP_BODY = {
    "name": SERVER_GROUP,
    "description": "MedCare week: k3s on the demo's Linux host",
    "node_attestation": {"k8s_psat": {"clusters": {CLUSTER_KEY: {
        "service_account_allow_list": [AGENT_SERVICE_ACCOUNT],
        # The agent's node-attestation audience. Not the audience workloads ask
        # their JWT-SVIDs for, which is "conjur".
        "audience": ["swa-server"],
        # swa_nodegroup is added by the control plane; the others become
        # selectors usable in registration policies.
        "allowed_pod_label_keys": ["swa_nodegroup", "app"],
    }}}},
}

NODE_GROUP_BODY = {
    "name": NODE_GROUP,
    "description": "MedCare week: workloads on the k3s node",
    "workload_type": "kubernetes",
}


def get(url, headers):
    """The resource, or None if it does not exist."""
    try:
        return request("GET", url, headers=headers, expect=(200,))[1]
    except ApiError as e:
        if e.status == 404:
            return None
        raise


def ensure(label, url, parent_url, body, headers):
    existing = get(url, headers)
    if existing is not None:
        say(f"  exists   {label}")
        return existing
    _, created = request("POST", parent_url, body, headers, expect=(200, 201))
    say(f"  created  {label}")
    return created


def apply():
    h = secrets_manager_headers()
    say(f"SWA hierarchy in {SECRETS_MANAGER}")
    ensure(f"trust domain {TRUST_DOMAIN}", TD, BASE, TRUST_DOMAIN_BODY, h)
    ensure(f"server group {SERVER_GROUP}", SG, f"{TD}/server-groups", SERVER_GROUP_BODY, h)
    ensure(f"node group {NODE_GROUP}", NG, f"{SG}/node-groups", NODE_GROUP_BODY, h)
    apply_authenticator(h)


# --- Secrets Manager trusts the trust domain ----------------------------
# Workloads exchange a JWT-SVID (audience "conjur") for a Secrets Manager
# token here. The identity is the token's sub, the SPIFFE ID, looked up under
# the workloads branch SWA maintains: an attested workload appears there as
# host data/swa/trust-domains/<td>/workloads/<spiffe-id>, with no access
# until something grants it.
#
# Created the verified way: an authn-jwt policy, its variables, then enable.

AUTHENTICATOR = "swa-medcare-health"
WORKLOADS_BRANCH = f"data/swa/trust-domains/{TRUST_DOMAIN}/workloads"
AUTHENTICATOR_POLICY = f"""- !policy
  id: {AUTHENTICATOR}
  body:
  - !webservice
  - !variable jwks-uri
  - !variable issuer
  - !variable audience
  - !variable token-app-property
  - !variable identity-path
  - !group apps
  - !permit
    role: !group apps
    privilege: [ read, authenticate ]
    resource: !webservice
  - !webservice status
  - !group operators
  - !permit
    role: !group operators
    privilege: [ read ]
    resource: !webservice status
"""


def apply_authenticator(h):
    enc = lambda p: urllib.parse.quote(p, safe="")
    request("POST", f"{SECRETS_MANAGER}/policies/conjur/policy/{enc('conjur/authn-jwt')}",
            AUTHENTICATOR_POLICY, {**h, "Content-Type": "text/yaml", "Accept": "application/json"},
            expect=(200, 201))
    issuer = f"{SECRETS_MANAGER}/swa/trust-domains/{TRUST_DOMAIN}"
    values = {
        "jwks-uri": f"{issuer}/.well-known/jwks",
        "issuer": issuer,
        "audience": "conjur",
        "token-app-property": "sub",
        "identity-path": WORKLOADS_BRANCH,
    }
    for name, value in values.items():
        var = f"conjur/authn-jwt/{AUTHENTICATOR}/{name}"
        request("POST", f"{SECRETS_MANAGER}/secrets/conjur/variable/{enc(var)}", value,
                {**h, "Content-Type": "text/plain"}, expect=(200, 201))
    request("PATCH", f"{SECRETS_MANAGER}/authenticators/jwt/{AUTHENTICATOR}", {"enabled": True},
            {**h, "Accept": V2BETA}, expect=(200, 204))
    say(f"  ready    authenticator authn-jwt/{AUTHENTICATOR} (identity = sub under {WORKLOADS_BRANCH})")


def register_server(oidc_file):
    """Register the SWA server so it can fetch its configuration.

    The server authenticates with its Kubernetes service-account token. The
    tenant cannot reach k3s's key endpoint, so registration carries k3s's
    public keys (public_keys), not a jwks_uri. A k3s reinstall (Unpack after
    Pack) brings new keys, so the server must be registered again.

    oidc_file: JSON {"issuer": ..., "jwks": {"keys": [...]}} taken from
    k3s with `kubectl get --raw` (see scripts/k3s-oidc.sh).
    """
    oidc = json.load(open(oidc_file))
    h = secrets_manager_headers()
    existing = [c for c in (get(f"{SG}/components", h) or {}).get("components", [])
                if c.get("name") == SERVER_NAME]
    if existing:
        # Re-registering would add a second server. After a k3s reinstall
        # (new keys), delete the old registration first.
        say(f"  exists   server {SERVER_NAME}; not registering again")
        save_authn_id(existing[0].get("authn_id"))
        return
    body = {"name": SERVER_NAME, "authentication": {"type": "JWT", "data": {
        "sub": "system:serviceaccount:swa-system:swa-server",
        "issuer": oidc["issuer"],
        "audience": "conjur",
        "public_keys": {"type": "jwks", "value": oidc["jwks"]},
    }}}
    _, created = request("POST", f"{SG}/components", body, h, expect=(200, 201))
    say(f"  created  server {SERVER_NAME}")
    save_authn_id((created or {}).get("authn_id"))


def save_authn_id(authn_id):
    """The SWA server's Helm value controlPlane.auth.authnID. Not a secret: it
    names the server's authenticator. Kept in the git-ignored .demo-state/."""
    if not authn_id:
        sys.exit("the tenant returned no authn_id")
    path = os.path.join(ROOT, ".demo-state", "swa-authn-id")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(authn_id)
    say(f"  authn_id saved to {os.path.relpath(path, ROOT)}")


# --- Who may get an identity at all --------------------------------------
# Registration policies are CEL expressions over the attested selectors; a
# workload gets an SVID only if one matches. An empty list matches everyone.
# Named workloads, by namespace AND service account. Attested is still not
# authorised: each also needs its grants in Secrets Manager.
REGISTRATION_POLICIES = [
    "k8s.ns == 'portal' && k8s.sa == 'patient-portal'",
    "k8s.ns == 'telehealth' && k8s.sa == 'telehealth'",
    "k8s.ns == 'agents' && k8s.sa == 'mcp-server'",
    "k8s.ns == 'agents' && k8s.sa == 'prior-auth-agent'",
    "k8s.ns == 'agents' && k8s.sa == 'reminders-agent'",
    # The spike probe: a second, legitimate identity, used on stage as "a
    # valid SVID that is not the portal" (the mTLS refusal).
    "k8s.ns == 'spike' && k8s.sa == 'probe'",
]


def set_policies(policies):
    h = secrets_manager_headers()
    current = get(NG, h)
    config = dict(current.get("workload_configuration") or {})
    say(f"  before   {config.get('workload_registration_policies')}")
    config["workload_registration_policies"] = policies
    try:
        request("PATCH", NG, {"workload_configuration": config}, h, expect=(200, 204))
    except ApiError as e:
        if e.status not in (404, 405):
            raise
        body = {k: current[k] for k in ("name", "description", "workload_type") if k in current}
        request("PUT", NG, {**body, "workload_configuration": config}, h, expect=(200, 204))
    after = (get(NG, h).get("workload_configuration") or {}).get("workload_registration_policies")
    say(f"  after    {after}")


def verify(h=None):
    h = h or secrets_manager_headers()
    for label, url in [("trust domain", TD), ("server group", SG), ("node group", NG),
                       ("servers", f"{SG}/components")]:
        found = get(url, h)
        say(f"\n--- {label}: {'MISSING' if found is None else 'ok'}")
        if found is not None:
            say(json.dumps(found, indent=2)[:1500])


def destroy():
    answer = input(f"Delete node group {NODE_GROUP}, server group {SERVER_GROUP} and the "
                   f"PERMANENT trust domain {TRUST_DOMAIN}? Type the trust domain name: ")
    if answer != TRUST_DOMAIN:
        sys.exit("not confirmed; nothing deleted")
    h = secrets_manager_headers()
    for label, url in [("node group", NG), ("server group", SG), ("trust domain", TD)]:
        try:
            request("DELETE", url, headers=h, expect=(200, 202, 204))
            say(f"  deleted  {label}")
        except ApiError as e:
            if e.status != 404:
                raise
            say(f"  absent   {label}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "verify"
    if cmd == "apply":
        apply()
    elif cmd == "register-server" and len(sys.argv) == 3:
        register_server(sys.argv[2])
    elif cmd == "policies":
        set_policies([] if sys.argv[2:3] == ["open"] else REGISTRATION_POLICIES)
    elif cmd == "verify":
        verify()
    elif cmd == "destroy":
        destroy()
    else:
        sys.exit(__doc__)
