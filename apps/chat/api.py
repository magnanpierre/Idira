"""MedCare's agent demo: one agent, two flows. The chat page's backend.

NON-IDIRA REFERENCE COMPONENT. Demo scaffolding for this repository, not an Idira
product. Every allow or refuse in the on-behalf-of flow is the Identity Broker's
decision; this service only carries the person's token to the agent.

  key    the agent sends one static API key to the MCP server. The person selected
         on the page is a label: it reaches the model's log, and nothing checks it.
  obo    the agent sends the signed-in person's broker token to the Identity Broker.
         Each person signs in through the broker in their own browser profile. The token
         is bound to that window by a random session id, so nobody else can use it, and
         the page cannot act as anyone but the person who signed in there.

It is separate from the status page, which stays read-only: this one takes
questions and sign-ins. It runs on the Linux host as the ordinary user medcare-chat
(systemd unit medcare-chat, from infra/host/chat-up.sh), reached only through
CloudFront -> Caddy (/chat-api/*). The key flow needs no sign-in, as an audience may use it: one question at a time, and
ANONYMOUS_ASKS_PER_HOUR in all. The on-behalf-of flow needs that window's broker session,
and nothing else will do. An Identity ID token for the medcare_week app, as on the status
page, is still accepted, and can use the key flow only.

Broker tokens are kept in memory, per session, and never reach the browser or a log.
The broker's client comes from Parameter Store (/medcare-week/broker/client), which
the operator sets after registering the MCP server. Until then the page says the
on-behalf-of flow is not connected.
"""

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

REGION = os.environ.get("AWS_REGION", "us-east-1")
ISSUER = os.environ.get("IDENTITY_ISSUER", "")
CLIENT_ID = os.environ.get("IDENTITY_CLIENT_ID", "")
SITE_ORIGIN = os.environ.get("SITE_ORIGIN", "")
SELF_URL = os.environ.get("SELF_URL", "").rstrip("/")     # https://<api distribution>/chat-api
BROKER_URL = os.environ.get("BROKER_URL", "")
SERVICES_FILE = os.environ.get("SERVICES_FILE", "/opt/medcare-week/status/services.json")
KEY_FILE = os.environ.get("MCP_KEY_FILE", "/opt/medcare-week/chat/mcp-api-key")
REMINDERS_FILE = os.environ.get("REMINDERS_ADDRESS_FILE", "/opt/medcare-week/chat/reminders-agent-address")
BROKER_PARAMETER = "/medcare-week/broker/client"
PEOPLE = {
    "novak": {"label": "A. Novak", "role": "scheduling desk", "user": os.environ.get("DEMO_SCHEDULER", "")},
    "smith": {"label": "Dr. Smith", "role": "physician", "user": os.environ.get("DEMO_PHYSICIAN", "")},
}
MAX_QUESTION = 500
ASK_TIMEOUT = 170
JOB_LIMIT = 50
ANONYMOUS_ASKS_PER_HOUR = 30   # each one runs the model, at the operator's cost

app = FastAPI(title="MedCare agent demo", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(CORSMiddleware, allow_origins=[SITE_ORIGIN] if SITE_ORIGIN else [],
                   allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type", "X-Agent-Session"])


def http_json(url, timeout=10, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode()
    return json.loads(raw) if raw else None


# --- sign-in to the page: Idira Identity, as on the status page ------------------

_oidc = {}


def oidc():
    if not _oidc:
        d = http_json(f"{ISSUER}.well-known/openid-configuration")
        _oidc.update(d, jwks=jwt.PyJWKClient(d["jwks_uri"], cache_keys=True))
    return _oidc


def viewer(authorization: str = Header(default="")):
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


# --- the broker's sign-in, one person at a time ----------------------------------
# Authorization code with PKCE, and the client secret: all the broker offers, so there is no token that is
# not on behalf of somebody. Whoever the browser is signed in as is who the token
# names, so a token for anyone else is refused rather than filed under this name.

_sessions = {}         # session id -> {"person", "user", "token", "expires"}
_broker_states = {}    # state -> {"person", "verifier", "at"}
_lock = threading.Lock()


def broker_client():
    try:
        import boto3
        value = boto3.client("ssm", region_name=REGION).get_parameter(
            Name=BROKER_PARAMETER, WithDecryption=True)["Parameter"]["Value"]
        client = json.loads(value)
        return client if client.get("client_id") else None
    except Exception:  # noqa: BLE001 -- not registered yet; the page says so
        return None


def broker_metadata():
    return http_json(f"{BROKER_URL.rstrip('/')}/.well-known/oauth-authorization-server", timeout=15)


ANONYMOUS = "nobody"
_anonymous_asks = []


def caller(authorization: str = Header(default=""), x_agent_session: str = Header(default="")):
    """Who is calling: this window's broker sign-in, the page's own sign-in, or nobody at
    all. A session or token that was sent and is no good is a 401, so the page can say so."""
    with _lock:
        held = _sessions.get(x_agent_session) if x_agent_session else None
    if held and held["expires"] > time.time() + 30:
        return {"id": f"session:{x_agent_session}", "person": held["person"], "user": held["user"], "token": held["token"]}
    if not authorization and not x_agent_session:
        return {"id": ANONYMOUS, "person": None, "user": None, "token": None}
    name = viewer(authorization)
    return {"id": name, "person": None, "user": name, "token": None}


@app.get("/oauth/start")
def oauth_start(person: str):
    """Opened in the browser by the page. The state ties the callback to this start."""
    client = broker_client()
    if person not in PEOPLE or not client:
        raise HTTPException(404, "unknown person, or the broker is not connected yet")
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with _lock:
        for old in [s for s, v in _broker_states.items() if v["at"] < time.time() - 600]:
            del _broker_states[old]
        _broker_states[state] = {"person": person, "verifier": verifier, "at": time.time()}
    query = urllib.parse.urlencode({"client_id": client["client_id"], "redirect_uri": f"{SELF_URL}/oauth/callback",
                                    "response_type": "code", "scope": "openid full", "state": state,
                                    "code_challenge": challenge, "code_challenge_method": "S256",
                                    # Asks for a fresh login, so one browser can change person. Standard
                                    # OIDC; the broker passes it on to Identity.
                                    "prompt": "login"})
    return RedirectResponse(f"{broker_metadata()['authorization_endpoint']}?{query}")


def claims_of(token):
    """For display and the name check only: the broker verifies the token itself."""
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


PROBES = {"list_patients": {"limit": 1}, "get_medications": {"patient_id": "1581"},
          "send_patient_message": {"to": "check@medcare.example", "message": "a policy check; nothing is sent"}}


def first_connection(token):
    """Use a new token against the broker at once: initialize, then tools/list. Tools
    are discovered on the first connection, and this needs no
    question from the page. Returns how many tools came back, or why none did.

    The broker lists every tool to everyone and decides when one is CALLED, so the count
    proves nothing about policy. So it also tries safe calls, and reports each decision.
    None changes anything: send_patient_message is a stand-in that sends nothing.
    """
    def call(method, params=None, session=None, rid=None):
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if rid:
            body["id"] = rid
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "Authorization": f"Bearer {token}"}
        if session:
            headers["Mcp-Session-Id"] = session
        req = urllib.request.Request(BROKER_URL, json.dumps(body).encode(), headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            raw, sid = r.read().decode(), r.headers.get("Mcp-Session-Id")
        for line in raw.splitlines():
            if line.startswith("data:"):
                raw = line[5:].strip()
                break
        return (json.loads(raw) if raw.strip() else {}), sid
    try:
        _, session = call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                         "clientInfo": {"name": "medcare-agent", "version": "1.0"}}, rid=1)
        call("notifications/initialized", session=session)
        listed, _ = call("tools/list", session=session, rid=2)
        if listed.get("error"):
            return None, str(listed["error"].get("message"))[:160]
        names = [t["name"] for t in (listed.get("result") or {}).get("tools") or []]
        decisions = {}
        for rid, (tool, arguments) in enumerate(PROBES.items(), 3):
            name = next((n for n in names if n.split("__")[0] == tool), None)
            if not name:
                decisions[tool] = "not offered"
                continue
            answer, _ = call("tools/call", {"name": name, "arguments": arguments}, session=session, rid=rid)
            result = answer.get("result") or {}
            text = str((result.get("content") or [{}])[0].get("text") or answer.get("error") or "")
            refused = result.get("isError") or answer.get("error")
            decisions[tool] = ("refused" if "polic" in text.lower() or "not allowed" in text.lower() or "denied" in text.lower()
                               else "failed") if refused else "allowed"
        return (len(names), decisions), None
    except urllib.error.HTTPError as e:
        return None, f"the broker answered HTTP {e.code}"
    except Exception as e:  # noqa: BLE001 -- the page shows it
        return None, f"{type(e).__name__}"[:160]


@app.get("/oauth/callback")
def oauth_callback(code: str = "", state: str = "", error: str = ""):
    with _lock:
        saved = _broker_states.pop(state, None)
    back = f"{SITE_ORIGIN}/console/agent"
    fail = lambda why: RedirectResponse(f"{back}?signin_error={urllib.parse.quote(why)}")  # noqa: E731
    if error or not code or not saved:
        return fail(error or "that sign-in was unknown or expired; try again")
    client = broker_client()
    meta = broker_metadata()
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "client_id": client["client_id"],
                                   "redirect_uri": f"{SELF_URL}/oauth/callback", "code_verifier": saved["verifier"]}).encode()
    basic = base64.b64encode(f"{client['client_id']}:{client.get('client_secret', '')}".encode()).decode()
    try:
        answer = http_json(meta["token_endpoint"], timeout=20, data=body,
                           headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": f"Basic {basic}"})
    except urllib.error.HTTPError as e:
        return fail(f"the broker's token endpoint answered {e.code}")
    token = (answer or {}).get("access_token")
    if not token:
        return fail("the broker returned no token")
    person = saved["person"]
    actual = claims_of(token).get("unique_name") or claims_of(token).get("sub") or "?"
    if actual.lower() != PEOPLE[person]["user"].lower():
        return fail(f"this browser is signed in as {actual}, not {PEOPLE[person]['user']}. "
                    "Each person needs a separate browser profile.")
    session = secrets.token_urlsafe(32)
    with _lock:
        for old in [k for k, v in _sessions.items() if v["expires"] < time.time()]:
            del _sessions[old]
        _sessions[session] = {"person": person, "user": actual, "token": token,
                              "expires": time.time() + int(answer.get("expires_in", 900))}
    found, why = first_connection(token)
    tools, decisions = found if found else ("", {})
    logging.getLogger("uvicorn.error").info("broker first connection for %s (%s): tools=%s decisions=%s problem=%s", person, actual, tools, decisions, why)
    # In the fragment, which is never sent to a server or kept in its logs.
    return RedirectResponse(f"{back}#session={session}")


# --- asking the agent ------------------------------------------------------------

_jobs = {}


def agent_url():
    with open(SERVICES_FILE, encoding="utf-8") as f:
        address = json.load(f)["addresses"]["prior-auth-agent"]
    return f"http://{address}:8080/ask"


def mcp_key():
    with open(KEY_FILE, encoding="utf-8") as f:
        return f.read().strip()


def reminders_url(path):
    try:
        with open(REMINDERS_FILE, encoding="utf-8") as f:
            return f"http://{f.read().strip()}:8080{path}"
    except OSError:
        raise HTTPException(503, "the reminders agent is not running: make reminders-agent") from None


def count_anonymous_ask(who):
    """Each one runs the model, at the operator's cost."""
    if who["id"] == ANONYMOUS:
        with _lock:
            _anonymous_asks[:] = [t for t in _anonymous_asks if t > time.time() - 3600]
            if len(_anonymous_asks) >= ANONYMOUS_ASKS_PER_HOUR:
                raise HTTPException(429, "this demo has had its questions for the hour; try again later")
            _anonymous_asks.append(time.time())


def run_job(job_id, url, payload):
    try:
        req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=ASK_TIMEOUT) as r:
            result = json.loads(r.read())
    except urllib.error.HTTPError as e:
        result = {"error": e.read().decode(errors="replace")[:300]}
    except Exception as e:  # noqa: BLE001 -- the page shows it
        result = {"error": f"{type(e).__name__}: {e}"[:300]}
    with _lock:
        _jobs[job_id].update(done=True, result=result)


@app.get("/api/config")
def config(who: dict = Depends(caller)):
    return {"viewer": who["user"], "person": who["person"], "broker_connected": bool(broker_client())}


@app.post("/api/signout")
def signout(who: dict = Depends(caller)):
    """This window's broker sign-in ends here, and its token goes with it."""
    if who["id"].startswith("session:"):
        with _lock:
            _sessions.pop(who["id"].split(":", 1)[1], None)
    return {"signed_out": True}


@app.post("/api/ask")
async def ask(request: Request, who: dict = Depends(caller)):
    body = await request.json()
    question, flow, person = str(body.get("question", "")).strip(), body.get("flow"), body.get("person")
    if not question or len(question) > MAX_QUESTION or flow not in ("key", "obo") or person not in PEOPLE:
        raise HTTPException(400, f"needs a question (up to {MAX_QUESTION} characters), a flow and a person")
    with _lock:
        if any(j["who"] == who["id"] and not j["done"] for j in _jobs.values()):
            raise HTTPException(429, "your last question is still running")
    if flow == "key":
        count_anonymous_ask(who)
        # The name is a label, whoever is asking: nothing checks it.
        label = f"{PEOPLE[person]['label']} ({PEOPLE[person]['role']})"
        payload = {"question": question, "asked_by": label, "flow": "key", "mcp_key": mcp_key()}
    else:
        # Only the person this window signed in as. What the request says is ignored.
        if not who["token"]:
            raise HTTPException(409, "sign in through the broker in this window first")
        payload = {"question": question, "asked_by": who["user"], "flow": "obo", "token": who["token"], "broker_url": BROKER_URL}
    job_id = uuid.uuid4().hex
    with _lock:
        while len(_jobs) >= JOB_LIMIT:
            del _jobs[next(iter(_jobs))]
        _jobs[job_id] = {"who": who["id"], "done": False, "result": None}
    threading.Thread(target=run_job, args=(job_id, agent_url(), payload), daemon=True).start()
    return {"id": job_id}


@app.post("/api/autonomous")
async def autonomous(request: Request, who: dict = Depends(caller)):
    """Wakes the reminders agent, which acts as itself: no name or token from here reaches it."""
    action = (await request.json()).get("action")
    if action not in ("run", "check"):
        raise HTTPException(400, "needs an action: run or check")
    with _lock:
        if any(j["who"] == who["id"] and not j["done"] for j in _jobs.values()):
            raise HTTPException(429, "your last question is still running")
    url = reminders_url(f"/{action}")
    if action == "run":
        count_anonymous_ask(who)
    job_id = uuid.uuid4().hex
    with _lock:
        while len(_jobs) >= JOB_LIMIT:
            del _jobs[next(iter(_jobs))]
        _jobs[job_id] = {"who": who["id"], "done": False, "result": None}
    threading.Thread(target=run_job, args=(job_id, url, {"started_by": "page"}), daemon=True).start()
    return {"id": job_id}


@app.get("/api/autonomous/runs")
def autonomous_runs(who: dict = Depends(caller)):
    try:
        return http_json(reminders_url("/runs"), timeout=5)
    except (urllib.error.URLError, TimeoutError) as e:
        raise HTTPException(503, f"the reminders agent did not answer: {type(e).__name__}") from e


@app.get("/api/ask/{job_id}")
def ask_result(job_id: str, who: dict = Depends(caller)):
    with _lock:
        job = _jobs.get(job_id)
    if not job or job["who"] != who["id"]:
        raise HTTPException(404, "no such question")
    return {"done": job["done"], "result": job["result"]}
