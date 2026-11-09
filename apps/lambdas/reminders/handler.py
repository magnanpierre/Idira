"""Appointment reminders: MedCare's serverless workload (AWS Lambda).

Every few minutes it reads a handful of patients from the clinical API and
"sends" each a reminder. Nothing is sent: reminders are logged, by patient
ID only. The patients are synthetic.

It reaches the API the way any outside caller must: through the CloudFront
distribution, with the FHIR gateway's client secret.

Monday: the client secret is in the function's environment variables
(FHIR_CLIENT_SECRET), visible to anyone who can read the function's
configuration, and in every copy of its deployment settings.

Friday: the environment holds no secret. The function proves who it is to
Idira Secrets Manager with authn-iam -- a GetCallerIdentity signed with its
own execution role's credentials, which Lambda already gives it -- and reads
the client secret as itself (FHIR_IDIRA_VARIABLE).
"""

import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.environ["FHIR_API_URL"].rstrip("/")
SOURCE = os.environ.get("CREDENTIAL_SOURCE", "static")


_token = {"value": None, "at": 0.0}
TOKEN_REUSE = 240  # seconds; Secrets Manager tokens live 8 minutes, warm invocations reuse one


def _idira_token():
    """authn-iam with the execution role: sign STS GetCallerIdentity (global
    endpoint, us-east-1), never send it; Secrets Manager does."""
    if _token["value"] and time.time() - _token["at"] < TOKEN_REUSE:
        return _token["value"]
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.session import Session
    creds = Session().get_credentials().get_frozen_credentials()
    sts = "sts.amazonaws.com"
    req = AWSRequest(method="GET", url=f"https://{sts}/?Action=GetCallerIdentity&Version=2011-06-15",
                     headers={"Host": sts, "Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})
    SigV4Auth(creds, "sts", "us-east-1").add_auth(req)
    host = os.environ["IDIRA_HOST"]
    url = (f"{os.environ['IDIRA_SECRETS_MANAGER_URL'].rstrip('/')}/authn-iam/{os.environ['IDIRA_AUTHENTICATOR']}"
           f"/conjur/{urllib.parse.quote('host/' + host, safe='')}/authenticate")
    auth = urllib.request.Request(url, json.dumps(dict(req.prepare().headers)).encode(),
                                  {"Content-Type": "application/json", "Accept-Encoding": "base64"}, method="POST")
    try:
        with urllib.request.urlopen(auth, timeout=15) as resp:
            _token.update(value=resp.read().decode().strip(), at=time.time())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Idira refused the identity host/{host}: HTTP {e.code}") from e
    return _token["value"]


def client_secret():
    if SOURCE == "static":
        return os.environ["FHIR_CLIENT_SECRET"]
    if SOURCE == "idira":
        variable = os.environ["FHIR_IDIRA_VARIABLE"]
        req = urllib.request.Request(
            f"{os.environ['IDIRA_SECRETS_MANAGER_URL'].rstrip('/')}/secrets/conjur/variable/"
            f"{urllib.parse.quote(variable, safe='')}",
            headers={"Authorization": f'Token token="{_idira_token()}"'})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.read().decode()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                _token["value"] = None
            # 404 also means "not permitted": Secrets Manager does not confirm it exists.
            raise RuntimeError(f"Idira refused {variable}: HTTP {e.code}") from e
    raise RuntimeError(f"CREDENTIAL_SOURCE={SOURCE} is not built yet")


def fhir(path):
    req = urllib.request.Request(f"{API}/fhir/{path}", headers={
        "Authorization": f"Bearer {client_secret()}",
        "Accept": "application/fhir+json",
        "User-Agent": "medcare-appointment-reminders/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def handler(event, context):
    started = time.time()
    try:
        total = fhir("Patient?_summary=count")["total"]
        offset = random.randint(0, max(total - 3, 0))
        bundle = fhir(f"Patient?_count=3&_offset={offset}&_elements=id")
        patients = [e["resource"]["id"] for e in bundle.get("entry", [])]
        for patient in patients:
            print(json.dumps({"msg": "reminder sent (simulated)", "patient": patient}))
        result = {"ok": True, "reminders": len(patients), "patients_on_server": total,
                  "credential_source": SOURCE}
    except urllib.error.HTTPError as e:
        result = {"ok": False, "error": f"clinical API refused: HTTP {e.code}", "credential_source": SOURCE}
    except Exception as e:  # report, never raise: a scheduled failure must be visible, not retried blind
        result = {"ok": False, "error": str(e)[:300], "credential_source": SOURCE}
    result["seconds"] = round(time.time() - started, 2)
    print(json.dumps({"msg": "run", **result}))
    return result
