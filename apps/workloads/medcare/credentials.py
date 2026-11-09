"""Where a workload gets its credential: the one switch in every workload.

    CREDENTIAL_SOURCE=static   Monday. The credential is in a file or an
                               environment variable, put there by a person.
    CREDENTIAL_SOURCE=idira    Friday. Fetched at runtime from Idira Secrets
                               Manager, as the workload itself. (Built with
                               the scenarios: so far api_key() for the data
                               centre; the rest still refuses loudly.)

Nobody rewrites an application to adopt Idira: it changes where it looks.
This module is that "where", and nothing else in a workload knows which
path is in use.
"""

import configparser
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

SOURCE = os.environ.get("CREDENTIAL_SOURCE", "static")


class CredentialError(Exception):
    pass


# --- Friday: Idira Secrets Manager, as the workload ---------------------------
# A data-centre workload proves who it is with authn-iam. The host's instance
# role (from the metadata service) assumes the workload's own IAM role, which
# has no permissions, and signs an STS GetCallerIdentity with it. Secrets
# Manager replays the signed request to STS, learns the role, and matches it
# to the host id <branch>/<account>/<role>. Nothing secret is stored or sent.
#
# A Kubernetes workload proves who it is with its SPIFFE identity instead
# (IDIRA_AUTHN=jwt): it asks the SWA agent on its node for a JWT-SVID and
# exchanges it with authn-jwt. Secrets Manager finds the workload by the
# token's sub, its SPIFFE ID. Nothing is stored in the pod.
#
#   IDIRA_SECRETS_MANAGER_URL   https://<subdomain>.secretsmgr.cyberark.cloud/api
#   IDIRA_AUTHN                 iam (default) or jwt
#   IDIRA_AUTHENTICATOR         iam: the authn-iam authenticator, e.g. medcare-week
#                               jwt: the authn-jwt one, e.g. swa-medcare-health
#   IDIRA_HOST                  iam only: data/medcare-week/<account>/<role name>;
#                               the role to assume is read from its last two parts
#   SWA_AGENT_BIN, SWA_AGENT_SOCKET
#                               jwt only: the swa-agent binary and the agent's
#                               Workload API socket (both mounted from the node)
#   <NAME>_IDIRA_VARIABLE       the variable that holds this credential
#   <NAME>_IDIRA_DB             database(): a prefix holding address, username
#                               and password (the layout of a synced PAM safe)

_token = {"value": None, "at": 0.0}
TOKEN_REUSE = 240  # seconds; Secrets Manager tokens live 8 minutes


def _idira_setting(key):
    value = os.environ.get(key)
    if not value:
        raise CredentialError(f"{key} is not set")
    return value


def _sign_get_caller_identity(creds):
    """SigV4 headers for STS GetCallerIdentity, signed and never sent: Secrets
    Manager sends it. Global endpoint, us-east-1, as authn-iam expects."""
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    host = "sts.amazonaws.com"
    req = AWSRequest(method="GET", url=f"https://{host}/?Action=GetCallerIdentity&Version=2011-06-15",
                     headers={"Host": host,
                              "Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})
    SigV4Auth(creds, "sts", "us-east-1").add_auth(req)
    # Every signed header, the session token included: the role's credentials
    # are temporary, and STS rejects the replay without it.
    return dict(req.prepare().headers)


def _jwt_svid(audience="conjur"):
    """A JWT-SVID for this audience, from the SWA agent. It lives 5 minutes."""
    import re
    import subprocess
    out = subprocess.run(
        [os.environ.get("SWA_AGENT_BIN", "/opt/swa/swa-agent"), "api", "fetch", "jwt", f"--audience={audience}",
         f"--socketPath={os.environ.get('SWA_AGENT_SOCKET', '/tmp/swa-agent/public/api.sock')}", "--output=json"],
        capture_output=True, text=True, timeout=15)
    found = re.search(r"eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*", out.stdout + out.stderr)
    if not found:
        raise CredentialError(f"the SWA agent gave no JWT-SVID: {(out.stderr or out.stdout)[:200]}")
    return found.group(0)


def _idira_token_jwt():
    url = _idira_setting("IDIRA_SECRETS_MANAGER_URL").rstrip("/")
    authenticator = _idira_setting("IDIRA_AUTHENTICATOR")
    req = urllib.request.Request(
        f"{url}/authn-jwt/{authenticator}/conjur/authenticate",
        urllib.parse.urlencode({"jwt": _jwt_svid()}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded", "Accept-Encoding": "base64"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode().strip()
    except urllib.error.HTTPError as e:
        # A bare 401 also when the workload lacks its authn-jwt/<authenticator>/sub
        # annotation, or is not in the authenticator's apps group.
        raise CredentialError(f"Idira refused the SPIFFE identity (authn-jwt/{authenticator}): HTTP {e.code}") from e


def _idira_token():
    if _token["value"] and time.time() - _token["at"] < TOKEN_REUSE:
        return _token["value"]
    if os.environ.get("IDIRA_AUTHN", "iam") == "jwt":
        _token.update(value=_idira_token_jwt(), at=time.time())
        return _token["value"]
    import boto3
    from botocore.credentials import ReadOnlyCredentials
    url = _idira_setting("IDIRA_SECRETS_MANAGER_URL").rstrip("/")
    authenticator = _idira_setting("IDIRA_AUTHENTICATOR")
    host = _idira_setting("IDIRA_HOST")
    account, role = host.split("/")[-2:]
    try:
        # boto3's default chain on purpose here: it is the host's instance
        # role, whose only use in this path is to become the workload's role.
        assumed = boto3.client("sts", region_name=os.environ.get("AWS_REGION", "us-east-1")).assume_role(
            RoleArn=f"arn:aws:iam::{account}:role/{role}", RoleSessionName=role)["Credentials"]
    except Exception as e:
        raise CredentialError(f"cannot assume role {role}: {e}") from e
    creds = ReadOnlyCredentials(assumed["AccessKeyId"], assumed["SecretAccessKey"], assumed["SessionToken"])
    signed = _sign_get_caller_identity(creds)
    req = urllib.request.Request(
        f"{url}/authn-iam/{authenticator}/conjur/{urllib.parse.quote('host/' + host, safe='')}/authenticate",
        json.dumps(signed).encode(),
        {"Content-Type": "application/json", "Accept-Encoding": "base64"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            token = resp.read().decode().strip()
    except urllib.error.HTTPError as e:
        raise CredentialError(f"Idira refused the identity host/{host}: HTTP {e.code}") from e
    _token.update(value=token, at=time.time())
    return token


_minted = {}
MINT_MARGIN = 120  # seconds: ask for fresh credentials this long before they expire


def _idira_aws(variable):
    """Minted AWS credentials, reused until shortly before they expire: a
    dynamic secret is minted by reading it, like any variable."""
    held = _minted.get(variable)
    if held and time.time() < held["expires"] - MINT_MARGIN:
        return held
    raw = json.loads(_idira_secret(variable))
    data = raw.get("data", raw) if isinstance(raw, dict) else {}
    try:
        creds = {"access_key_id": data["access_key_id"], "secret_access_key": data["secret_access_key"],
                 "session_token": data.get("session_token") or data.get("security_token")}
    except KeyError as e:
        raise CredentialError(f"{variable} returned no AWS credentials ({e})") from e
    creds["expires"] = time.time() + int(raw.get("ttl") or 900) if isinstance(raw, dict) else time.time() + 900
    _minted[variable] = creds
    return creds


def _idira_secret(variable):
    url = _idira_setting("IDIRA_SECRETS_MANAGER_URL").rstrip("/")
    req = urllib.request.Request(
        f"{url}/secrets/conjur/variable/{urllib.parse.quote(variable, safe='')}",
        headers={"Authorization": f'Token token="{_idira_token()}"'})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _token["value"] = None  # expired or revoked: authenticate again next time
        # 404 means "not permitted" as well as "absent": Secrets Manager does
        # not confirm a secret exists to someone who may not read it.
        raise CredentialError(f"Idira refused {variable}: HTTP {e.code}") from e


def aws_session(name):
    """A boto3 session with this workload's AWS credentials.

    static, two Monday forms:
      <NAME>_AWS_CREDENTIALS_FILE   an AWS credentials file ([default] with
                                    aws_access_key_id/aws_secret_access_key),
                                    the kind copied off someone's laptop
      <NAME>_AWS_ACCESS_KEY_ID and
      <NAME>_AWS_SECRET_ACCESS_KEY  environment variables (a Kubernetes Secret)
    idira: a dynamic secret (<NAME>_IDIRA_VARIABLE): AWS credentials the
      Secrets Manager issuer mints on request, which expire on their own.
    Never boto3's default chain: that would quietly fall back to whatever
    role the machine has, and hide which credential was really used.
    """
    import boto3
    region = os.environ.get("AWS_REGION", "us-east-1")
    if SOURCE == "static" and os.environ.get(f"{name.upper()}_AWS_CREDENTIALS_FILE"):
        path = os.environ[f"{name.upper()}_AWS_CREDENTIALS_FILE"]
        cfg = configparser.ConfigParser()
        if not cfg.read(path):
            raise CredentialError(f"cannot read {path}")
        p = cfg["default"]
        return boto3.Session(aws_access_key_id=p["aws_access_key_id"],
                             aws_secret_access_key=p["aws_secret_access_key"], region_name=region)
    if SOURCE == "static":
        key_id = os.environ.get(f"{name.upper()}_AWS_ACCESS_KEY_ID")
        secret = os.environ.get(f"{name.upper()}_AWS_SECRET_ACCESS_KEY")
        if not key_id or not secret:
            raise CredentialError(f"{name.upper()}_AWS_ACCESS_KEY_ID / _SECRET_ACCESS_KEY are not set")
        return boto3.Session(aws_access_key_id=key_id, aws_secret_access_key=secret, region_name=region)
    if SOURCE == "idira":
        c = _idira_aws(_idira_setting(f"{name.upper()}_IDIRA_VARIABLE"))
        # One session per set of minted credentials: a new boto3 session every
        # cycle grew the portal by ~2 MiB a minute (2026-11-03).
        if "session" not in c:
            c["session"] = boto3.Session(aws_access_key_id=c["access_key_id"],
                                         aws_secret_access_key=c["secret_access_key"],
                                         aws_session_token=c["session_token"], region_name=region)
        return c["session"]
    raise CredentialError(f"CREDENTIAL_SOURCE={SOURCE} is not built yet")


def database(name):
    """A database credential: dict with host, port, dbname, user, password.

    static, two Monday forms:
      <NAME>_CONFIG       an INI file, section [database] -- the kind of file
                          an integration engineer writes once and forgets
      <NAME>_AWS_SECRET   an AWS Secrets Manager secret, read with the
                          workload's static AWS key (aws_session(name)) -- the
                          cloud-native app on its cloud's own store
    idira, two forms:
      <NAME>_IDIRA_DB     {address,username,password}, read as the workload
      <NAME>_AWS_SECRET   the same AWS Secrets Manager secret as Monday, read
                          with minted AWS credentials: the app keeps its
                          cloud's own store and only stops holding a key
    """
    if os.environ.get(f"{name.upper()}_AWS_SECRET"):
        return _aws_secret_db(name, os.environ[f"{name.upper()}_AWS_SECRET"])
    if SOURCE == "static":
        path = os.environ.get(f"{name.upper()}_CONFIG")
        if not path:
            raise CredentialError(f"{name.upper()}_CONFIG is not set")
        cfg = configparser.ConfigParser()
        if not cfg.read(path):
            raise CredentialError(f"cannot read {path}")
        db = cfg["database"]
        return {"host": db["host"], "port": int(db.get("port", 5432)), "dbname": db["dbname"],
                "user": db["user"], "password": db["password"], "source": f"file {path}"}
    if SOURCE == "idira":
        return database_candidates(name)[0]
    raise CredentialError(f"CREDENTIAL_SOURCE={SOURCE} is not built yet")


# When each account's value was written to AWS, from the secret itself: a sync's proof.
AWS_SECRET_WRITTEN = {}


def _aws_secret_db(name, secret_id):
    """A database credential from an AWS Secrets Manager secret, read with
    the workload's AWS credentials."""
    import json
    value = aws_session(name).client("secretsmanager").get_secret_value(SecretId=secret_id)
    p = json.loads(value["SecretString"])
    AWS_SECRET_WRITTEN[p["username"]] = value["CreatedDate"].timestamp()
    # Two vocabularies: secrets this demo writes (host/dbname/username) and
    # secrets Secrets Hub syncs from Privilege Cloud (address/Database/Port).
    return {"host": p.get("host") or p["address"], "port": int(p.get("port") or p.get("Port") or 5432),
            "dbname": p.get("dbname") or p.get("Database"), "user": p["username"],
            "password": p["password"], "source": f"aws secret {secret_id}"}


def database_candidates(name):
    """The workload's database account(s), in order. One, unless it has a
    dual pair: then medcare.db fails over between the two halves.

    with <NAME>_AWS_SECRET, on either path: also <NAME>_AWS_SECRET_PAIR, the
                           other half's secret (telehealth: both halves synced
                           into AWS by Secrets Hub)
    idira, otherwise:

    <NAME>_IDIRA_DB        the account (a synced-safe prefix)
    <NAME>_IDIRA_DB_PAIR   optional: the other account of a dual pair. With it,
                           medcare.db fails over to whichever half still logs
                           in while the vault rotates the other: no failed
                           work. Without it, a rotation shows as failures until
                           the new password is synced (about a minute), then
                           the workload recovers by itself.
    """
    if os.environ.get(f"{name.upper()}_AWS_SECRET"):
        pair = os.environ.get(f"{name.upper()}_AWS_SECRET_PAIR")
        return [database(name), _aws_secret_db(name, pair)] if pair else [database(name)]
    if SOURCE == "static":
        return [database(name)]
    prefixes = [_idira_setting(f"{name.upper()}_IDIRA_DB")]
    if os.environ.get(f"{name.upper()}_IDIRA_DB_PAIR"):
        prefixes.append(os.environ[f"{name.upper()}_IDIRA_DB_PAIR"])
    port = int(os.environ.get(f"{name.upper()}_DB_PORT", "5432"))
    dbname = os.environ.get(f"{name.upper()}_DB_NAME", "ehr")
    return [{"host": _idira_secret(f"{p}/address"), "user": _idira_secret(f"{p}/username"),
             "password": _idira_secret(f"{p}/password"), "port": port, "dbname": dbname,
             "source": f"idira {p}"} for p in prefixes]


def api_key(name):
    """An API key, as a string.

    static: a file (path in <NAME>_KEY_FILE) holding KEY=value lines, as a
            script would keep it, or the bare value.
    idira:  the variable <NAME>_IDIRA_VARIABLE, read as the workload.
    """
    if SOURCE == "static":
        path = os.environ.get(f"{name.upper()}_KEY_FILE")
        if not path:
            raise CredentialError(f"{name.upper()}_KEY_FILE is not set")
        try:
            text = open(path, encoding="utf-8").read().strip()
        except OSError as e:
            raise CredentialError(f"cannot read {path}: {e}") from e
        for line in text.splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                return line.split("=", 1)[1].strip().strip('"')
        return text
    if SOURCE == "idira":
        return _idira_secret(_idira_setting(f"{name.upper()}_IDIRA_VARIABLE"))
    raise CredentialError(f"CREDENTIAL_SOURCE={SOURCE} is not built yet")
