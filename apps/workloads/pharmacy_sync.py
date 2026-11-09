"""Pharmacy sync: takes medication orders from the EHR to the dispensing system.

Every PHARMACY_INTERVAL seconds it dispenses one new order (and, so the
demo never runs dry, re-opens one dispensed order). Monday: it connects as
the same svc_hl7 as the HL7 bridge, from its OWN copy of the config file --
the copy nobody remembers when the password changes.
"""

import os
import time

from medcare import db
from medcare.status import Status, log

NAME = "pharmacy-sync"


def dispense(conn):
    with conn.cursor() as cur:
        cur.execute("""UPDATE medication_orders SET status = 'dispensed'
                       WHERE order_id = (SELECT order_id FROM medication_orders
                                         WHERE status = 'new' ORDER BY ordered_at LIMIT 1)
                       RETURNING order_id, patient_id, medication""")
        row = cur.fetchone()
        cur.execute("""UPDATE medication_orders SET status = 'new', ordered_at = now()
                       WHERE order_id = (SELECT order_id FROM medication_orders
                                         WHERE status = 'dispensed' ORDER BY random() LIMIT 1)""")
        cur.execute("SELECT current_user")
        (user,) = cur.fetchone()
    return row, user


def main():
    status = Status(NAME)
    status.serve()
    interval = float(os.environ.get("PHARMACY_INTERVAL", "5"))
    log(NAME, "started", interval=interval)
    while True:
        try:
            row, user = db.run("ehr", dispense)
            status.success(last_order=row[0] if row else None, db_user=user)
        except Exception as e:
            status.failure(e)
            log(NAME, "failed", error=str(e)[:200])
        time.sleep(interval)


if __name__ == "__main__":
    main()
