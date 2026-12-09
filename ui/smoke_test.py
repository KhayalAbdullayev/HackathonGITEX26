"""Run the workshop's test requests against the deployed GovEase runtime."""

import json
import sys
import uuid

import boto3

REGION = "us-west-2"


def runtime_arn() -> str:
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    return next(r["agentRuntimeArn"] for r in control.list_agent_runtimes()["agentRuntimes"]
                if "GovEaseAgent" in r["agentRuntimeName"])


def ask(arn: str, session_id: str, payload: dict) -> str:
    response = boto3.client("bedrock-agentcore", region_name=REGION).invoke_agent_runtime(
        agentRuntimeArn=arn, runtimeSessionId=session_id, payload=json.dumps(payload).encode()
    )
    return json.loads(b"".join(response["response"])).get("result", "")


if __name__ == "__main__":
    arn = runtime_arn()
    print("runtime:", arn)
    # Each scenario is a list of turns sharing one session, so follow-ups see earlier context
    scenarios = {
        "requirements": [{"prompt": "What documents do I need to renew a business license, and what does it cost?", "actor_id": "CIT-01"}],
        "extract": [{"prompt": "Read my uploaded ID and tell me which fields you found.", "document_key": "samples/national-id.pdf", "actor_id": "CIT-01"}],
        "demo": [
            {"prompt": "I need to renew my business license and change my address. Here is my ID.", "document_key": "samples/national-id.pdf", "actor_id": "CIT-01"},
            {"prompt": "Yes, the details are correct. Please submit both.", "actor_id": "CIT-01"},
        ],
    }
    for name in sys.argv[1:] or scenarios:
        session_id = str(uuid.uuid4())
        for turn in scenarios[name]:
            print(f"\n===== {name}: {turn['prompt']}\n{ask(arn, session_id, turn)}")
