"""The attacker: someone outside MedCare holding a key they found.

Runs in another region (us-west-2), on someone else's network, and reaches
the clearinghouse the way any outsider can: its public address. It does what
an attacker with a leaked script does: runs it. Same key, same user agent,
same request as MedCare's own claims job.

    event: {"key": "<the leaked key>", "claims": 3}
    returns each attempt's claim id and HTTP status, and the key's
    fingerprint (the clearinghouse logs the same one). The key itself is
    never logged or returned.

The key arrives in the invocation, from the host that read it out of the
"public" repository: it never passes through the operator's machine.
"""

import hashlib
import json
import os
import urllib.error
import urllib.request
import uuid

URL = os.environ["CLEARINGHOUSE_URL"].rstrip("/")


def submit(key):
    claim_id = f"CLM-{uuid.uuid4().hex[:10]}"
    req = urllib.request.Request(f"{URL}/claims", json.dumps({"claim_id": claim_id, "payer": "ClearPath (synthetic)"}).encode(),
                                 {"Content-Type": "application/json", "X-API-Key": key,
                                  "User-Agent": "medcare-claims-job/1.0"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"claim": claim_id, "status": resp.status}
    except urllib.error.HTTPError as e:
        return {"claim": claim_id, "status": e.code}
    except Exception as e:  # noqa: BLE001
        return {"claim": claim_id, "status": None, "error": str(e)[:200]}


def handler(event, context):
    key = (event or {}).get("key", "")
    if not key:
        return {"error": "no key"}
    attempts = [submit(key) for _ in range(max(1, min(int(event.get("claims", 3)), 10)))]
    result = {"from_region": os.environ.get("AWS_REGION"), "key": hashlib.sha256(key.encode()).hexdigest()[:8],
              "accepted": sum(a["status"] == 200 for a in attempts), "attempts": attempts}
    print(json.dumps(result))
    return result
