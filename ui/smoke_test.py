"""Run the workshop's test requests against the deployed GovEase runtime.

Fails with a non-zero exit code if the agent errors or never finishes, so CI can rely on it.
"""

import sys
import uuid

from agent_client import invoke, runtime_arn

SCENARIOS = {
    "requirements": [{"prompt": "What documents do I need to renew a business license, and what does it cost?", "actor_id": "CIT-01"}],
    "extract": [{"prompt": "Read my uploaded ID and tell me which fields you found.", "document_key": "samples/national-id.pdf", "actor_id": "CIT-01"}],
    "ejari": [{"prompt": "What does Ejari tenancy contract registration need and cost?", "actor_id": "CIT-01"}],
    "contract": [{"prompt": "When is my next cheque due, and is chiller included in my contract?", "actor_id": "CIT-01"}],
}


def run(arn: str, name: str) -> bool:
    session_id = str(uuid.uuid4())
    ok = True
    for turn in SCENARIOS[name]:
        print(f"\n===== {name}: {turn['prompt']}")
        done = False
        for event in invoke(arn, session_id, turn):
            if event["type"] == "tool_start":
                print(f"  -> {event['name']}({event['input']})")
            elif event["type"] == "tool_end":
                print(f"  <- {event['status']} in {event['ms']} ms")
            elif event["type"] == "error":
                print("  ERROR:", event["message"])
                ok = False
            elif event["type"] == "done":
                done = True
                print(event["text"])
        ok = ok and done
    return ok


if __name__ == "__main__":
    arn = runtime_arn()
    print("runtime:", arn)
    results = [run(arn, name) for name in (sys.argv[1:] or SCENARIOS)]
    sys.exit(0 if all(results) else 1)
