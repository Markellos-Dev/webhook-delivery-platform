"""Called by the manually triggered deployment workflow; no AWS SDK dependency."""

import json
import os
import subprocess
import sys
import time


def aws(*args):
    return json.loads(subprocess.check_output(["aws", *args, "--output", "json"], text=True))


image = sys.argv[1]
instance = os.environ["INSTANCE_ID"]
params = {
    "ImageUri": [image],
    "Registry": [os.environ["REGISTRY"]],
    "ConfigParameter": [os.environ["CONFIG_PARAMETER"]],
    "Region": [os.environ["AWS_REGION"]],
}
sent = aws(
    "ssm",
    "send-command",
    "--instance-ids",
    instance,
    "--document-name",
    os.environ["DOCUMENT_NAME"],
    "--parameters",
    json.dumps(params),
)
identity = sent["Command"]["CommandId"]
deadline = time.monotonic() + 960
while time.monotonic() < deadline:
    # Invocation records may appear shortly after send-command returns.
    records = aws("ssm", "list-command-invocations", "--command-id", identity, "--details")[
        "CommandInvocations"
    ]
    if records:
        status = records[0]["Status"]
        if status == "Success":
            print("Deployment and remote HTTP health check passed")
            break
        if status not in {"Pending", "InProgress", "Delayed"}:
            raise SystemExit(
                "SSM deployment failed: " + status + ". Inspect command " + identity + " in AWS."
            )
    time.sleep(5)
else:
    raise SystemExit("Timed out waiting for SSM command " + identity)
