"""HL7 bridge: lab results arriving from the lab system, written to the EHR.

Every HL7_INTERVAL seconds it writes one synthetic lab result for a random
patient. Monday: it connects as svc_hl7, from /etc/medcare/hl7/config.ini.
"""

import os
import random
import time

from medcare import db
from medcare.status import Status, log

NAME = "hl7-bridge"
TESTS = [("GLU", "mg/dL", 70, 180), ("HGB", "g/dL", 10, 17), ("K", "mmol/L", 3.2, 5.4),
         ("CREAT", "mg/dL", 0.5, 1.6), ("WBC", "10^9/L", 3.5, 12)]


def write_result(conn):
    code, unit, low, high = random.choice(TESTS)
    with conn.cursor() as cur:
        cur.execute("SELECT patient_id FROM patients ORDER BY random() LIMIT 1")
        (patient,) = cur.fetchone()
        cur.execute("INSERT INTO lab_results (patient_id, test_code, value, unit) VALUES (%s, %s, %s, %s)",
                    (patient, code, round(random.uniform(low, high), 1), unit))
        cur.execute("SELECT current_user")
        (user,) = cur.fetchone()
    return patient, code, user


def main():
    status = Status(NAME)
    status.serve()
    interval = float(os.environ.get("HL7_INTERVAL", "5"))
    log(NAME, "started", interval=interval)
    while True:
        try:
            patient, code, user = db.run("ehr", write_result)
            status.success(last_patient=patient, db_user=user)
        except Exception as e:  # report, never die: the panel must show the failure
            status.failure(e)
            log(NAME, "failed", error=str(e)[:200])
        time.sleep(interval)


if __name__ == "__main__":
    main()
