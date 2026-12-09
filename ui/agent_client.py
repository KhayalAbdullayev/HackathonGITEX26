"""Calls the deployed GovEase runtime and yields its step events.

Shared by the UI and the smoke test. Handles both the streaming agent (Server-Sent
Events) and an older JSON-only deployment, so the UI keeps working during a rollout.
"""

import json
import os
from collections.abc import Iterator
from typing import Any

import boto3

REGION = "us-west-2"


def runtime_arn() -> str:
    # Find the deployed runtime by name so no ARN is hardcoded; an env var can override it
    if os.environ.get("GOVEASE_RUNTIME_ARN"):
        return os.environ["GOVEASE_RUNTIME_ARN"]
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    for rt in control.list_agent_runtimes()["agentRuntimes"]:
        if "GovEaseAgent" in rt["agentRuntimeName"]:
            return rt["agentRuntimeArn"]
    raise RuntimeError("GovEaseAgent runtime not found. Has the deploy finished?")


def invoke(arn: str, session_id: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
    response = boto3.client("bedrock-agentcore", region_name=REGION).invoke_agent_runtime(
        agentRuntimeArn=arn, runtimeSessionId=session_id, payload=json.dumps(payload).encode()
    )
    if "text/event-stream" in response.get("contentType", ""):
        # Small reads hand each event over as it arrives; the default 1 KB read held the stream back
        for line in response["response"].iter_lines(chunk_size=10):
            if line.startswith(b"data: "):
                event = json.loads(line[6:])
                # The runtime wraps generator errors as plain strings; surface them as error events
                yield event if isinstance(event, dict) else {"type": "error", "message": str(event)}
    else:
        body = json.loads(b"".join(response["response"]))
        yield {"type": "done", "text": body.get("result", str(body))}
