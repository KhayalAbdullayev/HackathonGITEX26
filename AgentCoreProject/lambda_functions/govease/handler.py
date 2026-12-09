"""GovEase tools served to the agent through AgentCore Gateway.

One Lambda handles all six tools. The Gateway sends the tool name in the
client context as "<target>___<tool>", so the handler strips the prefix and
routes on the rest.
"""

import re
import uuid
from datetime import date, timedelta
from functools import lru_cache
from typing import Any

import boto3

REGION = "us-west-2"
PARAM_PREFIX = "/app/workshop/govease"

ssm = boto3.client("ssm", region_name=REGION)
dynamodb = boto3.resource("dynamodb", region_name=REGION)
textract = boto3.client("textract", region_name=REGION)
translate = boto3.client("translate", region_name=REGION)


@lru_cache(maxsize=None)
def param(name: str) -> str:
    # Resource names come from SSM so no ARN or table name is hardcoded; cached per container
    return ssm.get_parameter(Name=f"{PARAM_PREFIX}/{name}")["Parameter"]["Value"]


def table(name: str) -> Any:
    return dynamodb.Table(param(f"{name}-table"))


# ---------- extract_document ----------

def _text(block: dict, blocks: dict) -> str:
    # A KEY or VALUE block holds no text itself; its child WORD blocks do
    words = []
    for rel in block.get("Relationships", []):
        if rel["Type"] == "CHILD":
            for child_id in rel["Ids"]:
                child = blocks[child_id]
                if child["BlockType"] == "WORD":
                    words.append(child["Text"])
                elif child["BlockType"] == "SELECTION_ELEMENT" and child.get("SelectionStatus") == "SELECTED":
                    words.append("X")
    return " ".join(words)


def _value_text(key_block: dict, blocks: dict) -> str:
    # Follow the KEY block's VALUE relationship to find the matching answer
    for rel in key_block.get("Relationships", []):
        if rel["Type"] == "VALUE":
            return " ".join(_text(blocks[v], blocks) for v in rel["Ids"]).strip()
    return ""


def extract_document(document_key: str, include_text: bool = False, save_to_knowledge: bool = True) -> dict:
    response = textract.analyze_document(
        Document={"S3Object": {"Bucket": param("documents-bucket"), "Name": document_key}},
        FeatureTypes=["FORMS"],
    )
    blocks = {b["Id"]: b for b in response["Blocks"]}
    fields = {}
    for block in blocks.values():
        if block["BlockType"] == "KEY_VALUE_SET" and "KEY" in block.get("EntityTypes", []):
            key = _text(block, blocks).rstrip(":").strip()
            if key:
                fields[key] = _value_text(block, blocks)

    lines = [b["Text"] for b in response["Blocks"] if b["BlockType"] == "LINE"]

    # A citizen's upload becomes part of their knowledge, so later questions can be answered from it
    saved = None
    match = re.match(r"^uploads/(CIT-\d{1,6})/(.+)$", document_key)
    if match and save_to_knowledge:
        citizen_id, name = match.groups()
        # Drop the random upload prefix, so uploading the same document again replaces its
        # knowledge copy instead of leaving an older, contradicting version next to it
        base = re.sub(r"^[0-9a-f]{8}-", "", name).rsplit(".", 1)[0]
        saved = f"knowledge/{citizen_id}/{base}.md"
        body = "\n".join([
            f"# Uploaded document: {name.split('-', 1)[-1]}",
            f"Uploaded on {date.today().isoformat()}.",
            "", "## Extracted fields", *[f"- {k}: {v}" for k, v in fields.items()],
            "", "## Full text", *lines,
        ])
        boto3.client("s3", region_name=REGION).put_object(
            Bucket=param("documents-bucket"), Key=saved, Body=body.encode(), ContentType="text/markdown"
        )
    result = {"document_key": document_key, "fields": fields, "saved_to_knowledge": bool(saved)}
    # The full text goes to the agent only when asked, for answering straight from the document;
    # it is never logged
    if include_text:
        result["text"] = "\n".join(lines)[:8000]
    return result


# ---------- lookup_service ----------

def lookup_service(service_id: str = "", name: str = "") -> dict:
    services = table("services")
    if service_id:
        item = services.get_item(Key={"service_id": service_id}).get("Item")
        return {"service": item} if item else {"error": f"No service with id {service_id}"}
    # The table is small, so a scan with a name match is simpler than an index
    query = name.lower()
    matches = [s for s in services.scan()["Items"] if query in s["name"].lower()]
    return {"services": matches} if matches else {"error": f"No service matching '{name}'"}


# ---------- submit_application ----------

def submit_application(citizen_id: str, service_id: str) -> dict:
    service = table("services").get_item(Key={"service_id": service_id}).get("Item")
    if not service:
        return {"error": f"No service with id {service_id}"}
    today = date.today()
    expected = today + timedelta(days=int(service["timeline_days"]))
    # A deterministic id keeps a retried submission from creating duplicates
    application = {
        "application_id": f"APP-{citizen_id}-{service_id}",
        "citizen_id": citizen_id,
        "service_id": service_id,
        "department": service["department"],
        "status": "SUBMITTED",
        "submitted_date": today.isoformat(),
        "expected_date": expected.isoformat(),
    }
    table("applications").put_item(Item=application)
    return {**application, "fee": service["fee"], "timeline_days": service["timeline_days"]}


# ---------- check_status ----------

def check_status(application_id: str = "", citizen_id: str = "") -> dict:
    applications = table("applications")
    if application_id:
        items = [applications.get_item(Key={"application_id": application_id}).get("Item")]
    else:
        items = [a for a in applications.scan()["Items"] if a.get("citizen_id") == citizen_id]
    items = [i for i in items if i]
    if not items:
        return {"error": "No matching applications"}

    services = table("services")
    for app in items:
        service = services.get_item(Key={"service_id": app["service_id"]}).get("Item") or {}
        days = (date.today() - date.fromisoformat(app["submitted_date"])).days
        # Overdue per the Knowledge Base rule: past processing time and not completed
        app["days_since_submission"] = days
        app["overdue"] = app["status"] != "COMPLETED" and days > int(service.get("timeline_days", 0))
    return {"applications": items}


# ---------- search_knowledge ----------

CITIZEN_ID = re.compile(r"^CIT-\d{1,6}$")


def _sections(markdown: str, source: str) -> list[dict]:
    # Split on headings so the agent gets clause-sized passages it can cite
    parts = re.split(r"\n(?=#{2,3} )", markdown)
    return [{"source": source, "section": p.splitlines()[0].lstrip("# ").strip(), "text": p.strip()}
            for p in parts if p.strip()]


def _score(passage: dict, question: str) -> int:
    words = {w for w in re.findall(r"[a-z]{3,}", question.lower())}
    return sum(1 for w in words if w in passage["text"].lower())


def search_knowledge(question: str, citizen_id: str) -> dict:
    # The id becomes an S3 prefix, so accept only the expected format; in production it comes
    # from the signed-in identity, never from the model
    if not CITIZEN_ID.match(citizen_id or ""):
        return {"error": "Invalid citizen_id"}
    s3 = boto3.client("s3", region_name=REGION)
    bucket = param("documents-bucket")

    def read_prefix(prefix: str) -> list[dict]:
        passages = []
        for obj in s3.list_objects_v2(Bucket=bucket, Prefix=prefix).get("Contents", []):
            if obj["Key"].endswith(".md"):
                body = s3.get_object(Bucket=bucket, Key=obj["Key"])["Body"].read().decode()
                passages += _sections(body, obj["Key"].rsplit("/", 1)[-1])
        return passages

    # The citizen's own documents are small, so return all of them; rank only the shared guide
    personal = read_prefix(f"knowledge/{citizen_id}/")
    guide = sorted(read_prefix("knowledge/shared/"), key=lambda p: _score(p, question), reverse=True)[:3]

    # Shared government policy from the workshop Bedrock Knowledge Base
    results = boto3.client("bedrock-agent-runtime", region_name=REGION).retrieve(
        knowledgeBaseId=param("knowledge-base-id"),
        retrievalQuery={"text": question},
        retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 2}},
    )["retrievalResults"]
    policy = [{"source": r["location"]["s3Location"]["uri"].rsplit("/", 1)[-1], "section": "policy",
               "text": r["content"]["text"][:1200], "score": round(r.get("score", 0), 3)} for r in results]

    return {
        "today": date.today().isoformat(),  # Lets the agent answer "next" and "how long until" questions
        # Tells the agent plainly when it must ask the citizen to upload a document first
        "personal_documents_found": len(personal),
        "personal_documents": personal,
        "ejari_guide": guide,
        "policy_knowledge_base": policy,
    }


# ---------- book_appointment ----------

def book_appointment(citizen_id: str, service_id: str, preferred_date: str) -> dict:
    # Mock booking: confirms the requested slot without a real calendar behind it
    return {
        "appointment_id": f"APT-{uuid.uuid4().hex[:8].upper()}",
        "citizen_id": citizen_id,
        "service_id": service_id,
        "date": preferred_date,
        "status": "CONFIRMED",
    }


# ---------- translate_text ----------

def translate_text(text: str, target_language: str) -> dict:
    result = translate.translate_text(
        Text=text, SourceLanguageCode="auto", TargetLanguageCode=target_language
    )
    return {"translated_text": result["TranslatedText"], "source_language": result["SourceLanguageCode"]}


TOOLS = {
    "extract_document": extract_document,
    "lookup_service": lookup_service,
    "submit_application": submit_application,
    "check_status": check_status,
    "search_knowledge": search_knowledge,
    "book_appointment": book_appointment,
    "translate_text": translate_text,
}


def handler(event: dict, context: Any) -> dict:
    full_name = context.client_context.custom["bedrockAgentCoreToolName"]
    tool_name = full_name.split("___", 1)[-1]
    tool = TOOLS.get(tool_name)
    if not tool:
        return {"error": f"Unknown tool {tool_name}"}
    try:
        return tool(**event)
    except Exception as exc:
        # Return the error type only, so no document content leaks into logs or traces
        return {"error": f"{tool_name} failed: {type(exc).__name__}"}
