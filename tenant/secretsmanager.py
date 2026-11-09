"""Secrets Manager: the data centre's Friday identities and secrets, by API.

    python3 tenant/secretsmanager.py show      print the policies apply loads; changes nothing
    python3 tenant/secretsmanager.py apply     authenticator, hosts, the clearinghouse key, grants
    python3 tenant/secretsmanager.py verify    read everything back (no secret values)
    python3 tenant/secretsmanager.py set-key   set the clearinghouse key from Parameter Store
                                               (after the partner issues a new one)
    python3 tenant/secretsmanager.py readers [minutes] [variable]
                                               who read a secret, from the audit (default 60
                                               minutes, the clearinghouse key)
    python3 tenant/secretsmanager.py destroy   remove what apply created (asks first)

Idempotent: policy loads are additive, and a grant that exists is left alone.

  authenticator  authn-iam/medcare-week     AWS vouches: a workload sends a signed
                                            GetCallerIdentity, Secrets Manager
                                            replays it to STS and learns the role
  hosts          data/medcare-week/<account>/medcare-week-{claims,hl7,pharmacy,imaging,reminders}
                                            the id IS the role: <account>/<role name>,
                                            so it is not a name this module chooses.
                                            No API key (authn/api-key: false)
  variable       data/medcare-week/billing/clearinghouse-api-key
                                            loaded from Parameter Store
                                            (/medcare-week/monday/clearinghouse-api-key,
                                            recorded by the host), never printed
  issuer         medcare-week-aws (type aws, max TTL 1 hour): mints AWS credentials
                 by assuming medcare-week-research-writer, with the IAM key held in
                 data/medcare-week/issuer/{access-key-id,secret-access-key}
                 (loaded from Parameter Store /medcare-week/friday/issuer-key; no
                 workload may read them)
  dynamic        data/dynamic/medcare-week/research-writer: 15-minute credentials,
                 readable by the imaging host only
  grants         claims: may authenticate (the authenticator's apps group), may read
                 the key (data/medcare-week/billing/consumers). imaging: may
                 authenticate; may mint research-writer (by permit, in its policy).
                 reminders (the Lambda's execution role): may authenticate, may read
                 data/medcare-week/clinical/fhir-client-secret
  portal (k3s)   SPIFFE spiffe://medcare.health/cloud/ns/portal/sa/patient-portal,
                 by authn-jwt/swa-medcare-health: its host under SWA's workloads
                 branch is declared here with the authn-jwt/<authenticator>/sub
                 annotation (without it, a bare 401). May authenticate, may read
                 data/medcare-week/portal/{address,username,password}, may mint
                 data/dynamic/medcare-week/portal-writer
  CI (GitHub)    authn-jwt/github-medcare-week trusts GitHub Actions' OIDC tokens
                 (public JWKS, audience medcare-week); identity = the workflow
                 name, under data/medcare-week/ci; the repository claim is
                 ENFORCED (GITHUB_REPOSITORY). Host data/medcare-week/ci/portal-deploy
                 may authenticate and mint data/dynamic/medcare-week/ci-deployer

The IAM roles are the env stack's (infra/terraform/env/identity.tf): one per
data-centre workload, assumable only by the host, with no permissions.
"""

import json
import subprocess
import sys
import urllib.parse

from swa import AUTHENTICATOR as SWA_AUTHENTICATOR, WORKLOADS_BRANCH as SWA_WORKLOADS

from common import SECRETS_MANAGER as API, SETTINGS, required, V2, V2BETA, ApiError, request, say, secrets_manager_headers

ACCOUNT_ID = required("EXPECTED_ACCOUNT")
PROJECT = SETTINGS.get("PROJECT", "medcare-week")
AUTHENTICATOR = PROJECT
BRANCH = f"data/{PROJECT}"
# One host per IAM role: the four data-centre roles (identity.tf) and the
# reminders Lambda's execution role (reminders.tf).
WORKLOADS = ["claims", "hl7", "pharmacy", "imaging", "reminders"]
APPS = f"conjur/authn-iam/{AUTHENTICATOR}/apps"

CLEARINGHOUSE_PARAMETER = f"/{PROJECT}/monday/clearinghouse-api-key"
CLEARINGHOUSE_KEY = f"{BRANCH}/billing/clearinghouse-api-key"
BILLING_CONSUMERS = f"{BRANCH}/billing/consumers"
ISSUER_PARAMETER = f"/{PROJECT}/friday/issuer-key"
ISSUER_ID = f"{PROJECT}-aws"
ISSUER_KEY_ID = f"{BRANCH}/issuer/access-key-id"
ISSUER_SECRET = f"{BRANCH}/issuer/secret-access-key"
RESEARCH_WRITER_ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role/{PROJECT}-research-writer"
DYNAMIC_BRANCH = f"data/dynamic/{PROJECT}"
RESEARCH_WRITER = f"{DYNAMIC_BRANCH}/research-writer"

FHIR_PARAMETER = f"/{PROJECT}/monday/fhir-client-secret"
FHIR_SECRET = f"{BRANCH}/clinical/fhir-client-secret"
CLINICAL_CONSUMERS = f"{BRANCH}/clinical/consumers"

PORTAL_PARAMETER = f"/{PROJECT}/monday/portal-db"
PORTAL_DB = f"{BRANCH}/portal"
PORTAL_CONSUMERS = f"{BRANCH}/portal/consumers"
PORTAL_SPIFFE = "spiffe://medcare.health/cloud/ns/portal/sa/patient-portal"
PORTAL_HOST = f"{SWA_WORKLOADS}/{PORTAL_SPIFFE}"
SWA_APPS = f"conjur/authn-jwt/{SWA_AUTHENTICATOR}/apps"
PORTAL_WRITER_ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role/{PROJECT}-portal-writer"

# The other SWA workloads: no stored credential, each with only its own grants.
TELEHEALTH_SPIFFE = "spiffe://medcare.health/cloud/ns/telehealth/sa/telehealth"
AGENT_SPIFFE = "spiffe://medcare.health/cloud/ns/agents/sa/prior-auth-agent"
MCP_SPIFFE = "spiffe://medcare.health/cloud/ns/agents/sa/mcp-server"
TELEHEALTH_HOST = f"{SWA_WORKLOADS}/{TELEHEALTH_SPIFFE}"
AGENT_HOST = f"{SWA_WORKLOADS}/{AGENT_SPIFFE}"
MCP_HOST = f"{SWA_WORKLOADS}/{MCP_SPIFFE}"
# The reminders agent: its own identity, and the same Bedrock credential as the other agent.
REMINDERS_SPIFFE = "spiffe://medcare.health/cloud/ns/agents/sa/reminders-agent"
REMINDERS_HOST = f"{SWA_WORKLOADS}/{REMINDERS_SPIFFE}"
TELEHEALTH_READER_ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role/{PROJECT}-telehealth-reader"
AGENT_BEDROCK_ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role/{PROJECT}-agent-bedrock"

# The synced PAM safes (Conjur Sync): one consumers group per safe, one safe
# per workload, so a workload can read only its own accounts.
HL7_CONSUMERS = "data/vault/MedCare-EHR-HL7/delegation/consumers"
PHARMACY_CONSUMERS = "data/vault/MedCare-EHR-Pharmacy/delegation/consumers"

GRANTS = {"claims": [APPS, BILLING_CONSUMERS], "imaging": [APPS], "reminders": [APPS, CLINICAL_CONSUMERS],
          "hl7": [APPS, HL7_CONSUMERS], "pharmacy": [APPS, PHARMACY_CONSUMERS]}
# SWA workloads, by full host id: grants name the full SPIFFE ID, never the trust domain.
SWA_GRANTS = {PORTAL_HOST: [SWA_APPS, PORTAL_CONSUMERS], TELEHEALTH_HOST: [SWA_APPS], AGENT_HOST: [SWA_APPS],
              MCP_HOST: [SWA_APPS, CLINICAL_CONSUMERS], REMINDERS_HOST: [SWA_APPS]}

# GitHub Actions. `workflow` (the workflow's name:) is the identity: free of
# the / and : that token-app-property chokes on, unlike `sub`. `repository`
# is enforced, so a same-named workflow in any other repository is refused;
# every host using this authenticator must carry it as an annotation.
GITHUB_AUTHENTICATOR = f"github-{PROJECT}"
GITHUB_REPOSITORY = required("GITHUB_REPOSITORY")
CI_BRANCH = f"{BRANCH}/ci"
CI_HOST = f"{CI_BRANCH}/portal-deploy"
GITHUB_APPS = f"conjur/authn-jwt/{GITHUB_AUTHENTICATOR}/apps"
CI_DEPLOYER_ROLE = f"arn:aws:iam::{ACCOUNT_ID}:role/{PROJECT}-ci-deployer"
GITHUB_VALUES = {
    "jwks-uri": "https://token.actions.githubusercontent.com/.well-known/jwks",
    "issuer": "https://token.actions.githubusercontent.com",
    "audience": PROJECT,
    "token-app-property": "workflow",
    "identity-path": CI_BRANCH,
    "enforced-claims": "repository",
}
CI_GRANTS = {CI_HOST: [GITHUB_APPS]}

enc = lambda p: urllib.parse.quote(p, safe="")


def host_id(workload):
    """The host a workload authenticates as: <branch>/<account>/<role name>."""
    return f"{BRANCH}/{ACCOUNT_ID}/{PROJECT}-{workload}"


AUTHENTICATOR_POLICY = f"""- !policy
  id: {AUTHENTICATOR}
  annotations:
    description: MedCare week data-centre workloads, identified by their AWS IAM role
  body:
  - !webservice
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

HOSTS_POLICY = f"""- !policy
  id: "{ACCOUNT_ID}"
  body:
""" + "".join(f"""  - !host
    id: {PROJECT}-{w}
    annotations:
      authn/api-key: false
      description: The {w} workload (IAM role {PROJECT}-{w}, authn-iam/{AUTHENTICATOR})
""" for w in WORKLOADS)

BILLING_POLICY = """- !policy
  id: billing
  body:
  - !variable
    id: clearinghouse-api-key
    annotations:
      description: The payer clearinghouse API key (synthetic)
  - !group consumers
  - !permit
    role: !group consumers
    privilege: [ read, execute ]
    resource: !variable clearinghouse-api-key
"""

ISSUER_POLICY = """- !policy
  id: issuer
  annotations:
    description: The AWS issuer's IAM key. Read by the issuer only; no workload is granted it
  body:
  - !variable access-key-id
  - !variable secret-access-key
"""

CLINICAL_POLICY = """- !policy
  id: clinical
  body:
  - !variable
    id: fhir-client-secret
    annotations:
      description: The FHIR gateway's client secret (synthetic data behind it)
  - !group consumers
  - !permit
    role: !group consumers
    privilege: [ read, execute ]
    resource: !variable fhir-client-secret
"""

PORTAL_POLICY = """- !policy
  id: portal
  annotations:
    description: The patient portal's database credential (svc_portal)
  body:
  - !variable address
  - !variable username
  - !variable password
  - !group consumers
  - !permit
    role: !group consumers
    privilege: [ read, execute ]
    resource: [ !variable address, !variable username, !variable password ]
"""

# The workload SWA attests appears in this branch with no annotation; it
# authenticates only once it carries authn-jwt/<authenticator>/sub. Declared
# here (PATCH) so it is ready before its first request.
PORTAL_HOST_POLICY = f"""- !host
  id: "{PORTAL_SPIFFE}"
  annotations:
    authn-jwt/{SWA_AUTHENTICATOR}/sub: "{PORTAL_SPIFFE}"
"""

OTHER_SWA_HOSTS_POLICY = "".join(f"""- !host
  id: "{spiffe}"
  annotations:
    authn-jwt/{SWA_AUTHENTICATOR}/sub: "{spiffe}"
""" for spiffe in (TELEHEALTH_SPIFFE, AGENT_SPIFFE, MCP_SPIFFE, REMINDERS_SPIFFE))

GITHUB_AUTHENTICATOR_POLICY = f"""- !policy
  id: {GITHUB_AUTHENTICATOR}
  annotations:
    description: GitHub Actions OIDC tokens for MedCare's CI ({GITHUB_REPOSITORY} only)
  body:
  - !webservice
  - !variable jwks-uri
  - !variable issuer
  - !variable audience
  - !variable token-app-property
  - !variable identity-path
  - !variable enforced-claims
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

CI_POLICY = f"""- !policy
  id: ci
  annotations:
    description: MedCare's CI pipelines, identified by GitHub Actions' OIDC token
  body:
  - !host
    id: portal-deploy
    annotations:
      authn/api-key: false
      description: The portal-deploy workflow in {GITHUB_REPOSITORY}
      authn-jwt/{GITHUB_AUTHENTICATOR}/repository: {GITHUB_REPOSITORY}
"""

# Dynamic secrets must live under data/dynamic, in a branch that exists first.
DYNAMIC_BRANCH_POLICY = f"""- !policy
  id: {PROJECT}
  annotations:
    description: MedCare week dynamic secrets
"""

# Annotations use hyphens (dynamic/role-arn): an underscore is accepted and
# silently ignored, and the secret then mints nothing (idira-demo-nhi).
DYNAMIC_POLICY = f"""- !variable
  id: research-writer
  annotations:
    description: 15-minute AWS credentials to write to the research bucket
    dynamic/issuer: {ISSUER_ID}
    dynamic/method: assume-role
    dynamic/role-arn: {RESEARCH_WRITER_ROLE}
    dynamic/region: us-east-1
    dynamic/ttl: 900
- !permit
  role: !host /{BRANCH}/{ACCOUNT_ID}/{PROJECT}-imaging
  privilege: [ read, execute ]
  resource: !variable research-writer
"""

ISSUER_BODY = {"id": ISSUER_ID, "max_ttl": 3600, "type": "aws", "data": {
    "access_key_id_secret_ref": {"id": ISSUER_KEY_ID},
    "secret_access_key_secret_ref": {"id": ISSUER_SECRET}}}

LOADS = [("conjur/authn-iam", AUTHENTICATOR_POLICY), ("conjur/authn-jwt", GITHUB_AUTHENTICATOR_POLICY), (BRANCH, HOSTS_POLICY), (BRANCH, BILLING_POLICY),
         (BRANCH, ISSUER_POLICY), (BRANCH, CLINICAL_POLICY), (BRANCH, PORTAL_POLICY),
         ("data/dynamic", DYNAMIC_BRANCH_POLICY)]
PORTAL_DYNAMIC_POLICY = f"""- !variable
  id: portal-writer
  annotations:
    description: 15-minute AWS credentials for the portal's documents bucket
    dynamic/issuer: {ISSUER_ID}
    dynamic/method: assume-role
    dynamic/role-arn: {PORTAL_WRITER_ROLE}
    dynamic/region: us-east-1
    dynamic/ttl: 900
- !permit
  role: !host "/{PORTAL_HOST}"
  privilege: [ read, execute ]
  resource: !variable portal-writer
"""

CI_DYNAMIC_POLICY = f"""- !variable
  id: ci-deployer
  annotations:
    description: 15-minute AWS credentials for the CI pipeline's deploys
    dynamic/issuer: {ISSUER_ID}
    dynamic/method: assume-role
    dynamic/role-arn: {CI_DEPLOYER_ROLE}
    dynamic/region: us-east-1
    dynamic/ttl: 900
- !permit
  role: !host /{CI_HOST}
  privilege: [ read, execute ]
  resource: !variable ci-deployer
"""

OTHER_SWA_DYNAMIC_POLICY = f"""- !variable
  id: telehealth-reader
  annotations:
    description: 15-minute AWS credentials to read telehealth's accounts, synced by Secrets Hub
    dynamic/issuer: {ISSUER_ID}
    dynamic/method: assume-role
    dynamic/role-arn: {TELEHEALTH_READER_ROLE}
    dynamic/region: us-east-1
    dynamic/ttl: 900
- !permit
  role: !host "/{TELEHEALTH_HOST}"
  privilege: [ read, execute ]
  resource: !variable telehealth-reader
- !variable
  id: agent-bedrock
  annotations:
    description: 15-minute AWS credentials to invoke the prior-auth agent's model on Bedrock
    dynamic/issuer: {ISSUER_ID}
    dynamic/method: assume-role
    dynamic/role-arn: {AGENT_BEDROCK_ROLE}
    dynamic/region: us-east-1
    dynamic/ttl: 900
- !permit
  role: !host "/{AGENT_HOST}"
  privilege: [ read, execute ]
  resource: !variable agent-bedrock
"""

REMINDERS_DYNAMIC_POLICY = f"""- !permit
  role: !host "/{REMINDERS_HOST}"
  privilege: [ read, execute ]
  resource: !variable agent-bedrock
"""

# PATCH, not POST: POST will not update annotations on a variable that exists.
PATCHES = [(BRANCH, CI_POLICY), (DYNAMIC_BRANCH, CI_DYNAMIC_POLICY), (DYNAMIC_BRANCH, DYNAMIC_POLICY), (SWA_WORKLOADS, PORTAL_HOST_POLICY),
           (DYNAMIC_BRANCH, PORTAL_DYNAMIC_POLICY), (SWA_WORKLOADS, OTHER_SWA_HOSTS_POLICY),
           (DYNAMIC_BRANCH, OTHER_SWA_DYNAMIC_POLICY), (DYNAMIC_BRANCH, REMINDERS_DYNAMIC_POLICY)]


def load(branch, yaml, h, method="POST"):
    request(method, f"{API}/policies/conjur/policy/{enc(branch)}", yaml,
            {**h, "Content-Type": "text/yaml", "Accept": "application/json"}, expect=(200, 201))


def add_member(group, member, h):
    try:
        request("POST", f"{API}/groups/{enc(group)}/members", {"id": member, "kind": "host"},
                {**h, "Accept": V2}, expect=(200, 201, 204))
        say(f"  granted  {member} -> {group}")
    except ApiError as e:
        if e.status != 409:
            raise
        say(f"  already  {member} -> {group}")


def parameter(name):
    """A SecureString from Parameter Store, read with the operator's AWS
    profile. Kept in memory only."""
    out = subprocess.run(
        ["aws", "ssm", "get-parameter", "--name", name, "--with-decryption",
         "--query", "Parameter.Value", "--output", "text",
         "--profile", SETTINGS.get("AWS_PROFILE", "demo"), "--region", SETTINGS.get("AWS_REGION", "us-east-1")],
        capture_output=True, text=True)
    if out.returncode != 0:
        sys.exit(f"cannot read {name}: {out.stderr.strip()}")
    return out.stdout.strip()


def clearinghouse_key():
    value = parameter(CLEARINGHOUSE_PARAMETER)
    if not value or value.startswith("placeholder"):
        sys.exit(f"{CLEARINGHOUSE_PARAMETER} holds no key yet: run make datacentre")
    return value


def enable(h):
    # The path segment is the type value: aws_iam on current tenants, aws on
    # older ones (verified in idira-demo-nhi).
    for seg in ("aws_iam", "aws"):
        try:
            request("PATCH", f"{API}/authenticators/{seg}/{AUTHENTICATOR}", {"enabled": True},
                    {**h, "Accept": V2BETA}, expect=(200, 204))
            return seg
        except ApiError as e:
            if e.status != 404 or seg == "aws":
                raise


def show():
    for branch, yaml in LOADS:
        say(f"--- load into {branch}\n{yaml}")
    for branch, yaml in PATCHES:
        say(f"--- update (PATCH) {branch}\n{yaml}")
    say(f"--- issuer: POST /issuers/conjur {json.dumps(ISSUER_BODY)}")
    say(f"--- values: {ISSUER_KEY_ID}, {ISSUER_SECRET} <- Parameter Store {ISSUER_PARAMETER} (not printed)")
    say(f"--- value: {FHIR_SECRET} <- Parameter Store {FHIR_PARAMETER} (not printed)")
    say(f"--- values: {PORTAL_DB}/{{address,username,password}} <- Parameter Store {PORTAL_PARAMETER} (not printed)")
    for member, groups in {**SWA_GRANTS, **CI_GRANTS}.items():
        for g in groups:
            say(f"  grant {member} -> {g}")
    say(f"--- authn-jwt/{GITHUB_AUTHENTICATOR} variables: {json.dumps(GITHUB_VALUES)}")
    say("--- grants (members API, kind host)")
    for w, groups in GRANTS.items():
        for g in groups:
            say(f"  {host_id(w)} -> {g}")
    say(f"--- value: {CLEARINGHOUSE_KEY} <- Parameter Store {CLEARINGHOUSE_PARAMETER} (not printed)")


def apply():
    key = clearinghouse_key()
    issuer_key = json.loads(parameter(ISSUER_PARAMETER))
    h = secrets_manager_headers()
    say(f"Secrets Manager, data centre identities, in {API}")
    for branch, yaml in LOADS:
        load(branch, yaml, h)
    say(f"  loaded   authn-iam/{AUTHENTICATOR}, hosts under {BRANCH}/{ACCOUNT_ID}, {BRANCH}/billing, "
        f"{BRANCH}/issuer, {DYNAMIC_BRANCH}")
    for var, field in ((ISSUER_KEY_ID, "aws_access_key_id"), (ISSUER_SECRET, "aws_secret_access_key")):
        request("POST", f"{API}/secrets/conjur/variable/{enc(var)}", issuer_key[field],
                {**h, "Content-Type": "text/plain"}, expect=(200, 201))
    say(f"  set      {BRANCH}/issuer/* (from {ISSUER_PARAMETER})")
    request("POST", f"{API}/secrets/conjur/variable/{enc(FHIR_SECRET)}", parameter(FHIR_PARAMETER),
            {**h, "Content-Type": "text/plain"}, expect=(200, 201))
    say(f"  set      {FHIR_SECRET} (from {FHIR_PARAMETER})")
    recorded = parameter(PORTAL_PARAMETER)
    portal_db = None if recorded.startswith("placeholder") else json.loads(recorded)
    if portal_db:
        for field in ("address", "username", "password"):
            request("POST", f"{API}/secrets/conjur/variable/{enc(PORTAL_DB + '/' + field)}", portal_db[field],
                    {**h, "Content-Type": "text/plain"}, expect=(200, 201))
        say(f"  set      {PORTAL_DB}/* (from {PORTAL_PARAMETER})")
    else:
        say(f"  skipped  {PORTAL_DB}/*: {PORTAL_PARAMETER} not recorded yet (make cloud-workloads)")
    try:
        request("POST", f"{API}/issuers/conjur", ISSUER_BODY, {**h, "Accept": V2}, expect=(200, 201))
        say(f"  created  issuer {ISSUER_ID}")
    except ApiError as e:
        if e.status != 409:
            raise
        say(f"  exists   issuer {ISSUER_ID}")
    for branch, yaml in PATCHES:
        load(branch, yaml, h, method="PATCH")
    say(f"  loaded   {RESEARCH_WRITER} (dynamic, assume-role, 900 s)")
    seg = enable(h)
    say(f"  enabled  authenticators/{seg}/{AUTHENTICATOR}")
    request("POST", f"{API}/secrets/conjur/variable/{enc(CLEARINGHOUSE_KEY)}", key,
            {**h, "Content-Type": "text/plain"}, expect=(200, 201))
    say(f"  set      {CLEARINGHOUSE_KEY} (from {CLEARINGHOUSE_PARAMETER})")
    for w, groups in GRANTS.items():
        for g in groups:
            add_member(g, host_id(w), h)
    for name, value in GITHUB_VALUES.items():
        var = f"conjur/authn-jwt/{GITHUB_AUTHENTICATOR}/{name}"
        request("POST", f"{API}/secrets/conjur/variable/{enc(var)}", value,
                {**h, "Content-Type": "text/plain"}, expect=(200, 201))
    request("PATCH", f"{API}/authenticators/jwt/{GITHUB_AUTHENTICATOR}", {"enabled": True},
            {**h, "Accept": V2BETA}, expect=(200, 204))
    say(f"  enabled  authn-jwt/{GITHUB_AUTHENTICATOR} (identity = workflow under {CI_BRANCH}, repository enforced)")
    for member, groups in {**SWA_GRANTS, **CI_GRANTS}.items():
        for g in groups:
            add_member(g, member, h)


def reminders():
    """Only the reminders agent's identity and grant. `apply` would also set the demo's secrets
    back to what Parameter Store holds, which can undo a scene."""
    h = secrets_manager_headers()
    load(SWA_WORKLOADS, f"""- !host
  id: "{REMINDERS_SPIFFE}"
  annotations:
    authn-jwt/{SWA_AUTHENTICATOR}/sub: "{REMINDERS_SPIFFE}"
""", h, method="PATCH")
    load(DYNAMIC_BRANCH, REMINDERS_DYNAMIC_POLICY, h, method="PATCH")
    add_member(SWA_APPS, REMINDERS_HOST, h)
    say(f"  loaded   {REMINDERS_SPIFFE}: may read agent-bedrock")


def set_key():
    """The one place a new clearinghouse key goes on Friday."""
    import hashlib
    key = clearinghouse_key()
    h = secrets_manager_headers()
    request("POST", f"{API}/secrets/conjur/variable/{enc(CLEARINGHOUSE_KEY)}", key,
            {**h, "Content-Type": "text/plain"}, expect=(200, 201))
    say(f"  set      {CLEARINGHOUSE_KEY} = key {hashlib.sha256(key.encode()).hexdigest()[:8]}")


def readers(minutes=60, variable=CLEARINGHOUSE_KEY):
    """The blast radius from the record: every identity that read the secret.
    The audit API needs fromDate/toDate in epoch milliseconds, and lags the
    event by a minute or more."""
    import collections
    import time
    from common import SUBDOMAIN, platform_token
    now = int(time.time() * 1000)
    url = (f"https://{SUBDOMAIN}-us-east-1.audit.cyberark.cloud/api/audits"
           f"?fromDate={now - int(minutes) * 60000}&toDate={now}")
    h = {"Authorization": f"Bearer {platform_token()}", "Accept": "application/json"}
    rows = []
    while url:
        _, page = request("GET", url, headers=h, expect=(200,))
        rows += (page or {}).get("data") or []
        url = ((page or {}).get("paging") or {}).get("next")
    reads = [r for r in rows if r.get("action") == "fetch-fetch" and variable in str(r.get("message"))]
    by = collections.defaultdict(list)
    for r in reads:
        by[(r.get("username"), r.get("identityType"), r.get("source"))].append(r["timestamp"])
    say(f"  reads of {variable}, last {minutes} minutes: {len(reads)}")
    for (who, kind, source), ts in sorted(by.items(), key=lambda kv: -len(kv[1])):
        last = time.strftime("%H:%M:%SZ", time.gmtime(max(ts) / 1000))
        say(f"    {len(ts):4d}  {who}  ({kind}, from {source}, last {last})")


def verify():
    h = secrets_manager_headers()
    _, authns = request("GET", f"{API}/authenticators", headers={**h, "Accept": V2BETA}, expect=(200,))
    items = authns if isinstance(authns, list) else (authns or {}).get("authenticators", [])
    mine = [a for a in items if a.get("name") == AUTHENTICATOR and a.get("type") in ("aws_iam", "aws")]
    say(f"  authenticator authn-iam/{AUTHENTICATOR}: "
        + (f"enabled={mine[0].get('enabled')}" if mine else "MISSING"))
    for w in WORKLOADS:
        try:
            request("GET", f"{API}/resources/conjur/host/{enc(host_id(w))}", headers=h, expect=(200,))
            say(f"  host     {host_id(w)}: ok")
        except ApiError as e:
            say(f"  host     {host_id(w)}: HTTP {e.status}")
    for group in (APPS, BILLING_CONSUMERS):
        try:
            # Members are on the role, not the resource.
            _, g = request("GET", f"{API}/roles/conjur/group/{enc(group)}?members", headers=h, expect=(200,))
            members = [m.get("member") for m in g or [] if m.get("member", "").startswith("conjur:host:")]
            say(f"  group    {group}: {members or 'no hosts'}")
        except ApiError as e:
            say(f"  group    {group}: HTTP {e.status}")
    try:
        _, var = request("GET", f"{API}/resources/conjur/variable/{enc(CLEARINGHOUSE_KEY)}",
                         headers=h, expect=(200,))
        say(f"  variable {CLEARINGHOUSE_KEY}: {len((var or {}).get('secrets', []))} version(s)")
    except ApiError as e:
        say(f"  variable {CLEARINGHOUSE_KEY}: HTTP {e.status}")


def destroy():
    answer = input(f"Remove authn-iam/{AUTHENTICATOR}, {BRANCH}/{ACCOUNT_ID} and {BRANCH}/billing? Type yes: ")
    if answer != "yes":
        sys.exit("not confirmed; nothing deleted")
    h = secrets_manager_headers()
    for parent, child in [(BRANCH, "billing"), (BRANCH, ACCOUNT_ID), ("conjur/authn-iam", AUTHENTICATOR)]:
        try:
            load(f"{parent}/{child}", "[]\n", h, method="PUT")
            load(parent, f'- !delete\n  record: !policy "{child}"\n', h, method="PATCH")
            say(f"  removed  {parent}/{child}")
        except ApiError as e:
            say(f"  remove {parent}/{child}: HTTP {e.status} {e.body[:200]}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "readers":
        readers(*sys.argv[2:4])
    else:
        {"show": show, "apply": apply, "reminders": reminders, "verify": verify, "set-key": set_key, "destroy": destroy}.get(
            cmd, lambda: sys.exit(__doc__))()
