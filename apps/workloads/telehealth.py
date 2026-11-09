"""Telehealth: the cloud-native app that stays on its cloud's own secret store.

Every TELEHEALTH_INTERVAL seconds it opens a "virtual visit": reads a
patient from the EHR and the medication list the clinician will review.

Its database credential lives in AWS Secrets Manager (TELE_AWS_SECRET),
because that is where cloud-native teams keep secrets, and it fetches it on
every unit of work through the rotation-safe client.

Monday:  it reads AWS Secrets Manager with a static IAM access key, from a
         Kubernetes Secret.
Friday:  it still reads AWS Secrets Manager, unchanged; Secrets Hub keeps
         that secret in step with the PAM safe, so rotation reaches it.

Thursday, with SWA (MTLS_ALLOW set): it also serves the visit schedule over
X.509-SVID mTLS on MTLS_PORT, to one caller only, the SPIFFE ID in
MTLS_ALLOW. Any other caller -- a valid SVID from the same trust domain
included -- gets 403; a caller with no SVID does not finish the handshake.
"""

import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from medcare import credentials, db
from medcare.status import Status, log

NAME = "telehealth"


def visit(conn):
    with conn.cursor() as cur:
        cur.execute("""SELECT p.patient_id, count(m.order_id)
                       FROM patients p LEFT JOIN medication_orders m USING (patient_id)
                       GROUP BY p.patient_id ORDER BY random() LIMIT 1""")
        patient_id, medications = cur.fetchone()
        cur.execute("SELECT current_user")
        (user,) = cur.fetchone()
    return patient_id, medications, user


def serve_mtls(status, allow, port):
    from medcare import spiffe
    source = spiffe.X509Source()

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.peer = spiffe.peer_id(self.request)

        def do_GET(self):
            allowed = self.peer == allow
            with status.lock:
                status.extra["mtls_last_peer"] = self.peer
                status.extra["mtls_allowed" if allowed else "mtls_refused"] = \
                    status.extra.get("mtls_allowed" if allowed else "mtls_refused", 0) + 1
            code, payload = (200, {"next_visit": f"VISIT-{int(time.time()) % 100000}", "for": self.peer}) \
                if allowed else (403, {"error": f"{self.peer} may not call telehealth"})
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        def get_request(self):
            # Each connection is wrapped with the CURRENT SVID, so renewals
            # take effect without a restart. The handshake runs in the
            # request's own thread.
            sock, addr = self.socket.accept()
            return source.context(server=True).wrap_socket(sock, server_side=True,
                                                           do_handshake_on_connect=False), addr

        def finish_request(self, request, client_address):
            try:
                request.settimeout(10)
                request.do_handshake()
            except (OSError, socket.timeout) as e:
                with status.lock:
                    status.extra["mtls_handshake_refused"] = status.extra.get("mtls_handshake_refused", 0) + 1
                    status.extra["mtls_last_handshake_error"] = str(e)[:120]
                return
            super().finish_request(request, client_address)

    source.current()
    status.extra.update(mtls_spiffe_id=source.spiffe_id, mtls_allow=allow)
    server = Server(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(NAME, "mTLS listening", port=port, as_id=source.spiffe_id, allow=allow)


def main():
    status = Status(NAME)
    status.serve()
    if os.environ.get("MTLS_ALLOW"):
        serve_mtls(status, os.environ["MTLS_ALLOW"], int(os.environ.get("MTLS_PORT", "8443")))
    interval = float(os.environ.get("TELEHEALTH_INTERVAL", "10"))
    log(NAME, "started", interval=interval)
    while True:
        try:
            patient_id, medications, user = db.run("tele", visit)
            status.success(db_user=user, last_visit=patient_id, medications=medications)
        except Exception as e:
            status.failure(e)
            log(NAME, "failed", error=str(e)[:200])
        status.extra["secrets_written"] = dict(credentials.AWS_SECRET_WRITTEN)
        time.sleep(interval)


if __name__ == "__main__":
    main()
