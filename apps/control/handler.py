"""The control page's backend, and the target of the nightly stop.

One function, three actions: status, start and stop. Deployments (plan,
unpack, pack) are not here: they run from the operator's machine with
Terraform. Invoked three ways:

* by API Gateway, for the control page's buttons (JWT-authorised) and its
  two unauthenticated sign-in helpers under /auth;
* by EventBridge Scheduler, with {"action": "stop"};
* by hand from the Lambda console's Test tab, with the same event shape,
  which is how the hosts are operated before sign-in is configured.

The hosts are found by tag (Project, Stack=env), never by instance ID, so a
Pack and Unpack that replaces them needs no change here.
"""

import json
import os
import urllib.parse
import urllib.request

import boto3

PROJECT = os.environ["PROJECT"]
ISSUER = os.environ.get("IDENTITY_ISSUER", "").rstrip("/")
CLIENT_ID = os.environ.get("IDENTITY_CLIENT_ID", "")
REDIRECT_URI = os.environ.get("REDIRECT_URI", "")

ec2 = boto3.client("ec2")


# --- hosts ---------------------------------------------------------------

def hosts():
    """Every env-stack instance that is not terminated, keyed by its Role tag."""
    pages = ec2.get_paginator("describe_instances").paginate(Filters=[
        {"Name": "tag:Project", "Values": [PROJECT]},
        {"Name": "tag:Stack", "Values": ["env"]},
        {"Name": "instance-state-name",
         "Values": ["pending", "running", "stopping", "stopped"]},
    ])
    found = {}
    for page in pages:
        for reservation in page["Reservations"]:
            for i in reservation["Instances"]:
                tags = {t["Key"]: t["Value"] for t in i.get("Tags", [])}
                found[tags.get("Role", i["InstanceId"])] = {
                    "id": i["InstanceId"],
                    "state": i["State"]["Name"],
                    "type": i["InstanceType"],
                    "public_ip": i.get("PublicIpAddress"),
                    "private_ip": i.get("PrivateIpAddress"),
                }
    return found


def start(include_connector=True):
    targets = [h for role, h in hosts().items()
               if h["state"] in ("stopped", "stopping")
               and (include_connector or role != "connector")]
    if targets:
        ec2.start_instances(InstanceIds=[h["id"] for h in targets])
    return {"starting": [h["id"] for h in targets]}


def stop():
    targets = [h for h in hosts().values() if h["state"] in ("pending", "running")]
    if targets:
        ec2.stop_instances(InstanceIds=[h["id"] for h in targets])
    return {"stopping": [h["id"] for h in targets]}


def status():
    return {"hosts": hosts()}


# --- sign-in helpers -----------------------------------------------------
# The page runs authorisation code with PKCE in the browser. The token
# exchange goes through here rather than straight to Identity, so the page
# does not depend on the Identity token endpoint allowing cross-origin calls.
# PKCE, plus the client secret the tenant requires (read from Parameter
# Store, never sent to the browser).

def discovery():
    with urllib.request.urlopen(f"{ISSUER}/.well-known/openid-configuration", timeout=10) as r:
        return json.loads(r.read())


def auth_config():
    if not CLIENT_ID:
        return {"configured": False}
    d = discovery()
    return {"configured": True, "authorization_endpoint": d["authorization_endpoint"],
            "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI}


_secret = {}


def client_secret():
    """The OIDC app's client secret: the tenant makes every OIDC web app a
    confidential client. Read at runtime from Parameter Store, never logged."""
    if "value" not in _secret:
        import boto3
        _secret["value"] = boto3.client("ssm").get_parameter(
            Name=os.environ["OIDC_SECRET_PARAM"], WithDecryption=True)["Parameter"]["Value"]
    return _secret["value"]


def auth_token(body):
    form = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "client_secret": client_secret(),
        "redirect_uri": REDIRECT_URI,
        "code": body["code"],
        "code_verifier": body["code_verifier"],
    }).encode()
    req = urllib.request.Request(discovery()["token_endpoint"], form,
                                 {"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return 200, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode(errors="replace")[:500]}


# --- dispatch ------------------------------------------------------------

def run_action(action, body):
    if action == "status":
        return status()
    if action == "start":
        return start(include_connector=body.get("connector", True))
    if action == "stop":
        return stop()
    raise ValueError(f"unknown action {action!r}")


def respond(code, payload):
    return {"statusCode": code, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(payload, default=str)}


def handler(event, context):
    # Scheduler and console Test invocations: {"action": "..."}.
    if "routeKey" not in event:
        result = run_action(event["action"], event)
        print(json.dumps({"invoked_by": "direct", "action": event["action"], "result": result}, default=str))
        return result

    route = event["routeKey"]
    body = json.loads(event.get("body") or "{}")
    claims = (event.get("requestContext", {}).get("authorizer", {})
              .get("jwt", {}).get("claims", {}))
    who = next((claims[k] for k in ("unique_name", "preferred_username", "email", "sub")
                if claims.get(k)), "anonymous")
    try:
        if route == "GET /auth/config":
            return respond(200, auth_config())
        if route == "POST /auth/token":
            return respond(*auth_token(body))
        if route == "GET /status":
            return respond(200, status())
        if route.startswith("POST /"):
            action = route.split("/", 1)[1]
            result = run_action(action, body)
            # Who pressed which button, in CloudWatch Logs.
            print(json.dumps({"invoked_by": who, "action": action, "result": result}, default=str))
            return respond(200, result)
        return respond(404, {"error": f"no route {route}"})
    except ValueError as e:
        return respond(400, {"error": str(e)})
