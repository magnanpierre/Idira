"""Shared plumbing for the tenant modules: settings, sign-in, HTTP.

Every tenant module signs in the same way:
  1. the service user's client credentials -> an Identity platform token
     (POST https://<identity>/oauth2/platformtoken)
  2. for Secrets Manager, that token -> a Secrets Manager token
     (POST /authn-oidc/cyberark/conjur/authenticate, base64)

Settings come from config.env (non-secret) and .env (the service user's
credentials, never committed). Standard library only, so the modules run
with a plain python3.
"""

import base64
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read_env_file(path):
    values = {}
    if not os.path.exists(path):
        return values
    for line in open(path, encoding="utf-8").read().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


SETTINGS = {**_read_env_file(os.path.join(ROOT, "config.env")),
            **_read_env_file(os.path.join(ROOT, ".env"))}

def required(name):
    value = SETTINGS.get(name)
    if not value:
        sys.exit(f"{name} must be set in config.env")
    return value


IDENTITY_TENANT = required("IDENTITY_TENANT_ID")
SUBDOMAIN = required("TENANT_SUBDOMAIN")
IDENTITY = f"https://{IDENTITY_TENANT}.id.cyberark.cloud"
SECRETS_MANAGER = f"https://{SUBDOMAIN}.secretsmgr.cyberark.cloud/api"

V2 = "application/x.secretsmgr.v2+json"
V2BETA = "application/x.secretsmgr.v2beta+json"


def _ssl_context():
    # Some Python builds (python.org's macOS installer) ship without CA
    # certificates; certifi fills the gap when it is installed.
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


_CTX = _ssl_context()


class ApiError(Exception):
    def __init__(self, method, url, status, body):
        super().__init__(f"{method} {url} -> HTTP {status}: {body[:400]}")
        self.status, self.body = status, body


def request(method, url, body=None, headers=None, expect=(200, 201, 204)):
    """One HTTP call. Returns (status, parsed JSON or text). Raises ApiError
    for a status not in `expect`."""
    headers = dict(headers or {})
    data = None
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode()
            headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            data = body.encode()
        else:
            data = body
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60, context=_CTX) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    text = raw.decode(errors="replace")
    if status not in expect:
        raise ApiError(method, url, status, text)
    try:
        return status, json.loads(text) if text else None
    except json.JSONDecodeError:
        return status, text


def platform_token():
    client_id = SETTINGS.get("IDIRA_CLIENT_ID")
    secret = SETTINGS.get("IDIRA_CLIENT_SECRET")
    if not client_id or not secret:
        sys.exit("IDIRA_CLIENT_ID and IDIRA_CLIENT_SECRET must be set in .env")
    _, body = request("POST", f"{IDENTITY}/oauth2/platformtoken",
                      urllib.parse.urlencode({"grant_type": "client_credentials",
                                              "client_id": client_id,
                                              "client_secret": secret}),
                      {"Content-Type": "application/x-www-form-urlencoded"}, expect=(200,))
    return body["access_token"]


def secrets_manager_headers(accept=V2):
    """Authorization headers for Secrets Manager, signed in as the service user."""
    _, token = request("POST", f"{SECRETS_MANAGER}/authn-oidc/cyberark/conjur/authenticate",
                       urllib.parse.urlencode({"id_token": platform_token()}),
                       {"Content-Type": "application/x-www-form-urlencoded",
                        "Accept-Encoding": "base64"}, expect=(200,))
    if isinstance(token, dict):  # some tenants return raw JSON instead of base64
        token = base64.b64encode(json.dumps(token).encode()).decode()
    return {"Authorization": f'Token token="{token}"', "Accept": accept}


def say(message):
    print(message, flush=True)
