"""Claims job: submits the day's claims to the payer clearinghouse.

Every CLAIMS_INTERVAL seconds it submits one synthetic claim. (In a real
hospital it runs nightly; the demo runs it often enough to watch.)

Monday: the clearinghouse API key is pasted into the job's own script file
(CLAIMS_API_KEY_FILE) -- a copy of the one in Vault, and the copy that ends
up in a public repository on Tuesday.
"""

import json
import os
import time
import urllib.error
import urllib.request
import uuid

from medcare import credentials
from medcare.status import Status, log

NAME = "claims-job"


def submit(url, key):
    claim = {"claim_id": f"CLM-{uuid.uuid4().hex[:10]}", "payer": "ClearPath (synthetic)"}
    req = urllib.request.Request(f"{url}/claims", json.dumps(claim).encode(),
                                 {"Content-Type": "application/json", "X-API-Key": key,
                                  "User-Agent": "medcare-claims-job/1.0"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return claim["claim_id"], resp.status


def submit_with_retry(url, attempts=4, pause=3):
    """A refused key is looked up again before giving up: the partner may
    have just issued a new one. Friday, the next lookup brings it; Monday, it
    rereads the same stale file and fails the same way."""
    for attempt in range(attempts):
        try:
            return submit(url, credentials.api_key("claims"))
        except urllib.error.HTTPError as e:
            if e.code != 401 or attempt == attempts - 1:
                raise
            log(NAME, "key refused; looking it up again", attempt=attempt + 1)
            time.sleep(pause)


def main():
    status = Status(NAME)
    status.serve()
    url = os.environ.get("CLEARINGHOUSE_URL", "http://clearinghouse:8080")
    interval = float(os.environ.get("CLAIMS_INTERVAL", "20"))
    log(NAME, "started", interval=interval, clearinghouse=url)
    while True:
        try:
            claim_id, code = submit_with_retry(url)
            status.success(last_claim=claim_id)
        except urllib.error.HTTPError as e:
            status.failure(f"clearinghouse refused the claim: HTTP {e.code}")
            log(NAME, "refused", code=e.code)
        except Exception as e:
            status.failure(e)
            log(NAME, "failed", error=str(e)[:200])
        time.sleep(interval)


if __name__ == "__main__":
    main()
