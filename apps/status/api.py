"""MedCare demo status: the one page of our own in the room. Read-only.

NON-IDIRA REFERENCE COMPONENT. Demo scaffolding for this repository, not an
Idira product. It reads this demo's workloads, two status files and two AWS
facts, and calls no Idira API except sign-in. Every decision the room sees is
made by the tenant and shown in Idira's own screens.

The PAGE is static, in the control site's S3 bucket behind CloudFront
(https://<site>/console/). This BACKEND runs ON the Linux host as the ordinary
user medcare-status (systemd unit medcare-status, from infra/host/status-up.sh),
reached only through CloudFront -> Caddy (/console-api/*, with CloudFront's
origin token). Every /api call must carry an Idira Identity ID token for the
medcare_week app, checked against the app's signing keys.

GET only, apart from POST /auth/token, the sign-in code exchange. It runs no
commands and never queries a database: root writes what it cannot reach.
test_status.py checks both, from this source.

  /opt/medcare-week/status/services.json       k3s addresses, written at deploy
  /opt/medcare-week/status/fingerprints.json   hashes only, written every 10 s
  s3://<portal bucket>/deploys/latest.json     what the last deploy wrote
  the reminders function's tags                never its configuration

The timeline: a background thread reads the same sources every 5 s, and keeps what
changed in memory. It starts empty each time the backend restarts.
"""

import collections
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware

import view

STATUS_DIR = os.environ.get("STATUS_DIR", "/opt/medcare-week/status")
REGION = os.environ.get("AWS_REGION", "us-east-1")
ISSUER = os.environ.get("IDENTITY_ISSUER", "")            # .../medcare_week/, trailing slash
CLIENT_ID = os.environ.get("IDENTITY_CLIENT_ID", "")
SITE_ORIGIN = os.environ.get("SITE_ORIGIN", "")            # https://<control site>
REDIRECT_URI = f"{SITE_ORIGIN}/console/"
OIDC_SECRET_PARAMETER = "/medcare-week/identity/oidc-client-secret"
AWS_CACHE_SECONDS = 15   # the page polls every 2 s; these change rarely
WATCH_SECONDS = 5

app = FastAPI(title="MedCare demo status", docs_url=None, redoc_url=None, openapi_url=None)
# The page is served from the control site; only it may call this API.
app.add_middleware(CORSMiddleware, allow_origins=[SITE_ORIGIN] if SITE_ORIGIN else [],
                   allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type"])


def http_json(url, timeout=3, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode()
    return json.loads(raw) if raw else None


def read_status_file(name):
    try:
        with open(os.path.join(STATUS_DIR, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# --- sign-in: Idira Identity, the medcare_week OIDC app ----------------------

_oidc = {}


def oidc():
    if not _oidc:
        d = http_json(f"{ISSUER}.well-known/openid-configuration", timeout=10)
        _oidc.update(d, jwks=jwt.PyJWKClient(d["jwks_uri"], cache_keys=True))
    return _oidc


def viewer(authorization: str = Header(default="")):
    """Every /api call: a valid ID token for this app, or 401."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "sign in first")
    token = authorization[7:]
    try:
        key = oidc()["jwks"].get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=["RS256", "RS384", "RS512"],
                            audience=CLIENT_ID, issuer=ISSUER, options={"require": ["exp", "iss", "aud"]})
    except Exception as e:  # noqa: BLE001 -- any failure is a 401, with the reason
        raise HTTPException(401, f"token refused: {type(e).__name__}") from e
    return claims.get("unique_name") or claims.get("preferred_username") or claims.get("email") or claims.get("sub")


def _client_secret():
    import boto3
    return boto3.client("ssm", region_name=REGION).get_parameter(
        Name=OIDC_SECRET_PARAMETER, WithDecryption=True)["Parameter"]["Value"]


@app.get("/auth/config")
def auth_config():
    d = oidc()
    return {"authorization_endpoint": d["authorization_endpoint"], "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI}


@app.post("/auth/token")
async def auth_token(request: Request):
    """The authorization-code exchange, server-side: the tenant requires a
    client secret, which never reaches the browser. PKCE as well."""
    body = await request.json()
    form = urllib.parse.urlencode({"grant_type": "authorization_code", "client_id": CLIENT_ID,
                                   "client_secret": _client_secret(), "redirect_uri": REDIRECT_URI,
                                   "code": body.get("code", ""), "code_verifier": body.get("code_verifier", "")}).encode()
    try:
        t = http_json(oidc()["token_endpoint"], timeout=15, data=form,
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    except urllib.error.HTTPError as e:
        raise HTTPException(e.code, e.read().decode(errors="replace")[:300]) from e
    return {"id_token": t.get("id_token"), "expires_in": t.get("expires_in")}


# --- reading the estate --------------------------------------------------------

def snapshot(url):
    try:
        return http_json(url)
    except Exception:  # noqa: BLE001 -- unreachable is itself the answer
        return None


ROTATION_ACCOUNT = "ehr_tele_a"
_aws = {"at": 0.0, "tags": None, "deploy": None}


def aws_facts(services):
    """The reminders function's tags and the last deploy's record. Each is the
    only thing of its kind the host role grants this page."""
    if time.time() - _aws["at"] < AWS_CACHE_SECONDS:
        return _aws
    import boto3
    tags, deploy = None, None
    try:
        tags = boto3.client("lambda", region_name=REGION).list_tags(Resource=services["reminders_arn"])["Tags"]
    except Exception as e:  # noqa: BLE001
        print(f"reminders tags: {type(e).__name__}", flush=True)
    try:
        body = boto3.client("s3", region_name=REGION).get_object(
            Bucket=services["portal_bucket"], Key="deploys/latest.json")["Body"].read()
        deploy = json.loads(body)
    except Exception as e:  # noqa: BLE001
        print(f"last deploy: {type(e).__name__}", flush=True)
    _aws.update(at=time.time(), tags=tags, deploy=deploy)
    return _aws


def workload_rows(services):
    rows = []
    addresses = services.get("addresses") or {}
    aws = aws_facts(services)
    for spec in view.WORKLOADS:
        if spec.get("source") == "tag":
            rows.append(view.reminders_row(spec, aws["tags"]))
        elif spec.get("source") == "ci":
            rows.append(view.ci_row(spec, aws["deploy"]))
        elif spec.get("port"):
            rows.append(view.http_row(spec, [snapshot(f"http://127.0.0.1:{spec['port']}/status")]))
        else:
            pairs = spec.get("services") or [(spec["service"], spec["service_port"])]
            rows.append(view.http_row(spec, [
                snapshot(f"http://{addresses[name]}:{port}/status") if addresses.get(name) else None
                for name, port in pairs]))
    return rows


# --- the timeline: what changed, from what the page already reads --------------

EVENTS = collections.deque(maxlen=200)
_events_lock = threading.Lock()


def watch():
    before = None
    while True:
        try:
            services = read_status_file("services.json") or {}
            rows = workload_rows(services)
            now = view.snapshot_of(rows, read_status_file("fingerprints.json"),
                                   snapshot("http://127.0.0.1:9180/calls"), _aws["deploy"])
            if before:
                found = view.events_between(before, now)
                with _events_lock:
                    EVENTS.extend(found)
                for e in found:
                    print(f"event [{e['tone']}] {e['text']}", flush=True)
            before = now
        except Exception as e:  # noqa: BLE001 -- the page must outlive a bad read
            print(f"watch: {type(e).__name__}", flush=True)
        time.sleep(WATCH_SECONDS)


def recent_events():
    with _events_lock:
        return list(EVENTS)[-12:][::-1]


@app.on_event("startup")
def start_watching():
    threading.Thread(target=watch, daemon=True).start()


@app.get("/api/rotation")
def rotation(who: str = Depends(viewer)):
    """The rotation scene: what the application says, and what the database holds. Read only."""
    address = ((read_status_file("services.json") or {}).get("addresses") or {}).get("telehealth")
    app_status = snapshot(f"http://{address}:9100/status") if address else None
    fingerprints = read_status_file("fingerprints.json") or {}
    return {"at": time.time(), "viewer": who, "account": ROTATION_ACCOUNT, "telehealth": view.rotation_view(app_status, ROTATION_ACCOUNT),
            "fingerprint": (fingerprints.get("roles") or {}).get(ROTATION_ACCOUNT)}


@app.get("/api/status")
def status(who: str = Depends(viewer)):
    services = read_status_file("services.json") or {}
    rows = workload_rows(services)
    evidence = read_status_file("evidence.json")
    return {"at": time.time(), "viewer": who, "summary": view.summary(rows), "workloads": rows,
            "questions": view.questions_view(rows, evidence), "evidence": view.evidence_view(evidence), "events": recent_events(),
            "fingerprints": view.fingerprints_view(read_status_file("fingerprints.json")),
            "clearinghouse": view.clearinghouse_view(snapshot("http://127.0.0.1:9180/calls")),
            "calls": ["GET http://127.0.0.1:9101-9104/status   (the data centre's workloads, on the host)",
                      "GET http://<k3s service>:<port>/status   (portal, telehealth, agent, MCP server)",
                      "AWS Lambda ListTags medcare-week-reminders   (the tag credential_source)",
                      "AWS S3 GetObject deploys/latest.json   (what the last deploy wrote)",
                      "read /opt/medcare-week/status/fingerprints.json   (a root timer writes it every 10 s)",
                      "GET http://127.0.0.1:9180/calls   (the clearinghouse's log: demo stand-in, fingerprints only)"]}
