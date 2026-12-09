"""GovEase: guides a citizen through government services end to end.

A Strands agent on AgentCore Runtime. Tools come from AgentCore Gateway,
and AgentCore Memory keeps each citizen's history between visits.
"""

import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import boto3
from bedrock_agentcore.identity.auth import requires_access_token
from bedrock_agentcore.memory.integrations.strands.config import AgentCoreMemoryConfig
from bedrock_agentcore.memory.integrations.strands.session_manager import AgentCoreMemorySessionManager
from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from strands import Agent
from strands.models import BedrockModel
from strands.tools.mcp import MCPClient

REGION = "us-west-2"
MODEL_ID = os.environ.get("BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-5-5")
GATEWAY_SCOPE = os.environ.get("GATEWAY_SCOPE", "workshop-gateway/invoke")
# The AgentCore CLI injects these at deploy time
GATEWAY_URL = os.environ.get("AGENTCORE_GATEWAY_WORKSHOP_GATEWAY_URL")
CREDENTIAL_NAME = os.environ.get("CREDENTIAL_WORKSHOP_GATEWAY_OAUTH_NAME", "workshop-gateway-oauth")
MEMORY_ID = os.environ.get("MEMORY_GOVEASE_MEMORY_ID")

# The packaged prompt is the fallback; the pipeline publishes edits to S3 so they go live without a redeploy
PROMPT_FILE = Path(__file__).with_name("system_prompt.md")
PROMPT_KEY = "config/system_prompt.md"
PROMPT_TTL_SECONDS = 60
LANGUAGES = {"en": "English", "ar": "Arabic"}

app = BedrockAgentCoreApp()
model = BedrockModel(model_id=MODEL_ID, region_name=REGION)
s3 = boto3.client("s3", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)
_prompt_cache: dict[str, Any] = {"text": PROMPT_FILE.read_text(), "fetched_at": 0.0}


def system_prompt() -> str:
    # Re-read from S3 at most once a minute, and keep the last good prompt if S3 is unreachable
    if time.time() - _prompt_cache["fetched_at"] < PROMPT_TTL_SECONDS:
        return _prompt_cache["text"]
    _prompt_cache["fetched_at"] = time.time()
    try:
        bucket = ssm.get_parameter(Name="/app/workshop/govease/documents-bucket")["Parameter"]["Value"]
        _prompt_cache["text"] = s3.get_object(Bucket=bucket, Key=PROMPT_KEY)["Body"].read().decode()
    except Exception as exc:
        print(f"Using cached system prompt: {type(exc).__name__}")
    return _prompt_cache["text"]


@requires_access_token(provider_name=CREDENTIAL_NAME, scopes=[GATEWAY_SCOPE], auth_flow="M2M")
async def _gateway_token(*, access_token: str) -> str:
    # AgentCore Identity fetches the token with the client-credentials flow, so no secret is in code
    return access_token


def _session_manager(actor_id: str, session_id: str) -> AgentCoreMemorySessionManager | None:
    # Memory is optional so the agent still runs locally before memory is deployed
    if not MEMORY_ID:
        return None
    config = AgentCoreMemoryConfig(memory_id=MEMORY_ID, session_id=session_id, actor_id=actor_id)
    return AgentCoreMemorySessionManager(agentcore_memory_config=config, region_name=REGION)


def document_keys(payload: dict[str, Any]) -> list[str]:
    # Accept one document_key or a document_keys list; only string keys are passed on
    keys = payload.get("document_keys") or ([payload["document_key"]] if payload.get("document_key") else [])
    return [k for k in keys if isinstance(k, str)]


def build_content(payload: dict[str, Any]) -> str:
    prompt = payload.get("prompt", "")
    # A non-string prompt could carry tool-use blocks that skip the model, so accept text only
    if not isinstance(prompt, str):
        raise ValueError("prompt must be a string")
    actor_id = payload.get("actor_id")
    if actor_id:
        prompt += f"\n\nThe citizen's id is {actor_id}."
    # Only S3 keys reach the model; Textract reads the documents inside the tool Lambda
    for key in document_keys(payload):
        prompt += f"\nThe citizen uploaded a document with document_key: {key}"
    if not use_knowledge(payload):
        prompt += ("\n\nKnowledge base is OFF for this message. search_knowledge is not available. "
                   "Work only from documents attached in this conversation: call extract_document with "
                   "include_text=true and save_to_knowledge=false, and answer from the returned text and "
                   "fields. If the answer needs a document that has not been attached, ask the citizen to "
                   "attach it.")
    language = LANGUAGES.get(payload.get("reply_language", ""))
    if language:
        prompt += f"\n\nReply in {language}, whatever language the question or documents are in."
    return prompt


def use_knowledge(payload: dict[str, Any]) -> bool:
    # On unless the caller turns it off explicitly
    return payload.get("use_knowledge") is not False


def _tool_output(content: list[dict[str, Any]]) -> Any:
    # Gateway tools return JSON as text; decode it so the UI can show fields, not a string
    texts = [c.get("text", "") for c in content if "text" in c]
    joined = "".join(texts)
    try:
        return json.loads(joined)
    except (json.JSONDecodeError, TypeError):
        return joined or [c.get("json") for c in content if "json" in c]


async def run_agent(payload: dict[str, Any], session_id: str) -> AsyncIterator[dict[str, Any]]:
    """Run the agent and yield a compact event per step, so the UI can show its work live."""
    started = time.time()
    try:
        content = build_content(payload)
    except ValueError as exc:
        yield {"type": "error", "message": str(exc)}
        return

    actor_id = payload.get("actor_id", "anonymous")
    session_manager = _session_manager(actor_id, session_id)
    yield {"type": "start", "model": MODEL_ID, "region": REGION, "memory": bool(MEMORY_ID),
           "documents": len(document_keys(payload))}

    async def stream(agent: Agent) -> AsyncIterator[dict[str, Any]]:
        tool_started: dict[str, float] = {}
        async for event in agent.stream_async(content):
            if "data" in event:
                yield {"type": "text", "data": event["data"]}
            elif "message" in event:
                # Complete messages carry the full tool input and output, unlike the partial deltas
                for block in event["message"].get("content", []):
                    if "toolUse" in block:
                        use = block["toolUse"]
                        tool_started[use["toolUseId"]] = time.time()
                        yield {"type": "tool_start", "id": use["toolUseId"],
                               "name": use["name"].split("___")[-1], "input": use.get("input", {})}
                    elif "toolResult" in block:
                        res = block["toolResult"]
                        took = time.time() - tool_started.get(res["toolUseId"], time.time())
                        yield {"type": "tool_end", "id": res["toolUseId"], "status": res.get("status"),
                               "output": _tool_output(res.get("content", [])), "ms": int(took * 1000)}
            elif "result" in event:
                result = event["result"]
                usage = result.metrics.accumulated_usage
                yield {"type": "done", "text": str(result), "ms": int((time.time() - started) * 1000),
                       "cycles": result.metrics.cycle_count,
                       "input_tokens": usage.get("inputTokens", 0), "output_tokens": usage.get("outputTokens", 0)}

    # callback_handler=None stops Strands printing the reply, which can hold personal data, to the logs
    if not GATEWAY_URL:
        # Without a Gateway there are no tools, which only happens in local runs
        agent = Agent(model=model, system_prompt=system_prompt(), session_manager=session_manager,
                      callback_handler=None)
        async for item in stream(agent):
            yield item
        return

    gateway = MCPClient(url=GATEWAY_URL, headers={"Authorization": f"Bearer {await _gateway_token()}"})
    with gateway:
        tools = gateway.list_tools_sync()
        if not use_knowledge(payload):
            # Removing the tool guarantees the agent cannot read stored knowledge in this mode
            tools = [t for t in tools if not t.tool_name.endswith("search_knowledge")]
        yield {"type": "tools", "names": [t.tool_name.split("___")[-1] for t in tools],
               "knowledge": use_knowledge(payload)}
        agent = Agent(model=model, system_prompt=system_prompt(), tools=tools,
                      session_manager=session_manager, callback_handler=None)
        async for item in stream(agent):
            yield item


@app.entrypoint
async def invoke(payload: dict[str, Any], context: RequestContext) -> AsyncIterator[dict[str, Any]]:
    # The runtime session id keeps one conversation together; actor_id separates citizens
    session_id = context.session_id or str(uuid.uuid4())
    async for item in run_agent(payload, session_id):
        yield item


if __name__ == "__main__":
    app.run()
