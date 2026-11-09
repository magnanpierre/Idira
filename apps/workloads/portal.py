"""Patient portal API: a Kubernetes microservice.

Every PORTAL_INTERVAL seconds it builds one patient's "latest results"
summary from the EHR and stores it as a document in the portal bucket.

Monday:
  database  svc_portal, from an INI file mounted from a Kubernetes Secret
            (base64 in etcd, readable by anyone who can read the namespace)
  AWS       a static access key, from the same Kubernetes Secret

Thursday, with SWA (TELEHEALTH_MTLS_URL set): each cycle it also asks
telehealth for the next visit over X.509-SVID mTLS, and accepts the answer
only if the server's SPIFFE ID is TELEHEALTH_SPIFFE_ID.
"""

import http.client
import json
import os
import time
import urllib.parse

from medcare import credentials, db
from medcare.status import Status, log

NAME = "patient-portal"


def summary(conn):
    with conn.cursor() as cur:
        cur.execute("""SELECT p.patient_id, p.display_name,
                              (SELECT json_agg(r ORDER BY r.received_at DESC)
                               FROM (SELECT test_code, value, unit, received_at FROM lab_results
                                     WHERE patient_id = p.patient_id ORDER BY received_at DESC LIMIT 3) r)
                       FROM patients p ORDER BY random() LIMIT 1""")
        patient_id, name, results = cur.fetchone()
        cur.execute("SELECT current_user")
        (user,) = cur.fetchone()
    return {"patient_id": patient_id, "patient": name, "latest_results": results or []}, user


def ask_telehealth(source, url, expect):
    from medcare import spiffe
    u = urllib.parse.urlparse(url)
    conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=10,
                                       context=source.context(server=False))
    try:
        conn.connect()
        peer = spiffe.peer_id(conn.sock)
        if peer != expect:
            raise spiffe.SpiffeError(f"telehealth presented {peer}, expected {expect}")
        conn.request("GET", u.path or "/")
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}"), peer
    finally:
        conn.close()


def main():
    status = Status(NAME)
    status.serve()
    interval = float(os.environ.get("PORTAL_INTERVAL", "10"))
    bucket = os.environ["PORTAL_BUCKET"]
    log(NAME, "started", interval=interval, bucket=bucket)
    mtls_url = os.environ.get("TELEHEALTH_MTLS_URL")
    if mtls_url:
        from medcare import spiffe
        source = spiffe.X509Source()
    while True:
        try:
            doc, user = db.run("ehr", summary)
            key = f"summaries/{doc['patient_id']}.json"
            credentials.aws_session("portal").client("s3").put_object(
                Bucket=bucket, Key=key, Body=json.dumps(doc, default=str).encode(),
                ContentType="application/json")
            status.success(db_user=user, last_document=key)
        except Exception as e:
            status.failure(e)
            log(NAME, "failed", error=str(e)[:200])
        if mtls_url:
            # Reported apart from the portal's own work: a broken call to
            # telehealth must be visible, not counted as the portal failing.
            try:
                code, answer, peer = ask_telehealth(source, mtls_url, os.environ["TELEHEALTH_SPIFFE_ID"])
                with status.lock:
                    status.extra.update(mtls_status=code, mtls_peer=peer, mtls_answer=answer,
                                        mtls_svid=source.spiffe_id, mtls_svid_not_after=source.not_after,
                                        mtls_error=None)
            except Exception as e:
                with status.lock:
                    status.extra.update(mtls_status=None, mtls_error=str(e)[:200])
        time.sleep(interval)


if __name__ == "__main__":
    main()
