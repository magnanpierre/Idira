"""Imaging export: a data pipeline from the imaging archive (PACS) to research.

Every IMAGING_INTERVAL seconds it exports the metadata of one synthetic,
de-identified imaging study to the research bucket.

Monday: it uses an AWS credentials file (IMAGING_AWS_CREDENTIALS_FILE) that
Priya set up -- and the same key is still on Priya's laptop. On Friday,
when Priya leaves, that copy still works.
"""

import json
import os
import random
import time
import uuid

from medcare import credentials
from medcare.status import Status, log

NAME = "imaging-export"
MODALITIES = ["CT", "MR", "XR", "US", "NM"]


def main():
    status = Status(NAME)
    status.serve()
    bucket = os.environ["RESEARCH_BUCKET"]
    interval = float(os.environ.get("IMAGING_INTERVAL", "30"))
    log(NAME, "started", interval=interval, bucket=bucket)
    while True:
        try:
            study = {"study_id": f"STUDY-{uuid.uuid4().hex[:12]}",   # de-identified: no patient id
                     "modality": random.choice(MODALITIES), "series": random.randint(1, 6),
                     "exported_at": time.time()}
            key = f"studies/{study['study_id']}.json"
            session = credentials.aws_session("imaging")
            session.client("s3").put_object(
                Bucket=bucket, Key=key, Body=json.dumps(study).encode(), ContentType="application/json")
            # AKIA: a long-lived IAM user key. ASIA: temporary STS credentials.
            status.success(last_study=key, aws_key_kind=session.get_credentials().access_key[:4])
        except Exception as e:
            status.failure(e)
            log(NAME, "failed", error=str(e)[:200])
        time.sleep(interval)


if __name__ == "__main__":
    main()
