"""An outsider's machine: a DEMO STAND-IN, not a real machine and not an Idira component.

Runs in another region (us-west-2), away from the data centre, and does what a
person with a copied key can do from anywhere: use it. It stands in for Priya's laptop
with the imaging key, and for anyone holding the CI key. It holds a key only for the
length of one call. The host hands it over from the credentials
file on the host, so the key never passes through the operator's machine.

    event: {"aws_access_key_id": ..., "aws_secret_access_key": ..., "bucket": optional}
    returns who AWS says this is, the key's kind (its first four characters), and
    whether a write to the bucket (default: the research bucket) worked. The key itself is never logged
    or returned.
"""

import json
import os
import time

import boto3
from botocore.exceptions import ClientError

DEFAULT_BUCKET = os.environ["RESEARCH_BUCKET"]


def handler(event, context):
    key_id = (event or {}).get("aws_access_key_id", "")
    secret = (event or {}).get("aws_secret_access_key", "")
    if not key_id or not secret:
        return {"error": "no key"}
    session = boto3.Session(aws_access_key_id=key_id, aws_secret_access_key=secret, region_name="us-east-1")
    result = {"from_region": os.environ.get("AWS_REGION"), "key_kind": key_id[:4]}
    try:
        result["identity"] = session.client("sts").get_caller_identity()["Arn"]
        bucket = event.get("bucket") or DEFAULT_BUCKET
        target = f"from-a-laptop/{int(time.time())}.json"
        session.client("s3").put_object(Bucket=bucket, Key=target, ContentType="application/json",
                                        Body=json.dumps({"written_from": "the demo's laptop stand-in"}).encode())
        result.update(worked=True, wrote=f"s3://{bucket}/{target}")
    except ClientError as e:
        result.update(worked=False, refused=e.response["Error"]["Code"])
    print(json.dumps(result))
    return result
