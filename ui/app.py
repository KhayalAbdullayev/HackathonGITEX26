"""GovEase demo UI: a citizen chat plus a live view of every step the agent takes.

Real: the deployed AgentCore agent, its Gateway tools, Textract, DynamoDB, S3 uploads.
Mock: the UAE PASS sign-in screen, and the seeded citizens CIT-01..03.
"""

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import boto3
import streamlit as st

from agent_client import REGION, invoke, runtime_arn

UPLOAD_TYPES = ["pdf", "png", "jpg", "jpeg"]
MAX_UPLOAD_MB = 5  # Textract's synchronous API takes single-page documents up to 10 MB
CONTENT_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}
SAMPLES_DIR = Path(__file__).with_name("samples")  # Mock documents made by make_sample_lease.py
CITIZENS = ["CIT-01", "CIT-02", "CIT-03"]

DEMO_CITIZEN = "CIT-01"  # Aisha Rahman, whose name is on the sample documents
DEMO_REQUEST = "I just signed a tenancy contract for my new apartment. Please register it with Ejari."
LOCAL = "local:"  # Prefix: a file in ui/samples, uploaded on first use
UPLOADED = "@uploaded"  # Marker: the file attached in the upload box
DEMO_DOCS = {
    "Aisha's national ID (valid)": LOCAL + "national-id-aisha.pdf",
    "Aisha's signed tenancy contract": LOCAL + "lease-contract-aisha.pdf",
    # Kit samples belong to another person, so picking them shows the agent's mismatch checks
    "Kit national ID (Omar, expired)": "samples/national-id.pdf",
    "Kit lease contract": "samples/lease-contract.pdf",
}
DEMO_DEFAULT = ["Aisha's national ID (valid)", "Aisha's signed tenancy contract"]
CONTRACT_QUESTIONS = [
    "When is my next cheque due?",
    "Is chiller included in my contract?",
    "What is the final date for leaving the apartment?",
    "What is the penalty if I leave early?",
    "When will I get my security deposit back?",
    "By when must I tell the landlord I won't renew?",
]

# How each tool is described to the audience, and which AWS service does the work
TOOLS = {
    "extract_document": ("📄", "Read document", "Amazon Textract"),
    "lookup_service": ("📋", "Look up service rules", "Amazon DynamoDB"),
    "submit_application": ("📤", "Submit application", "Amazon DynamoDB"),
    "check_status": ("🔎", "Check application status", "Amazon DynamoDB"),
    "search_knowledge": ("📚", "Search contract and knowledge", "S3 knowledge + Bedrock KB"),
    "book_appointment": ("📅", "Book appointment", "Scheduler (mock)"),
    "translate_text": ("🌐", "Translate", "Amazon Translate"),
}
BASELINE = "3 days · 2 office visits"  # From the GovEase brief: the citizen's experience today

st.set_page_config(page_title="GovEase", page_icon="🏛️", layout="wide")
st.markdown(
    """
    <style>
      .block-container {padding-top: 1.6rem;}
      .ge-badge {display:inline-block;padding:2px 10px;margin:2px 4px 2px 0;border-radius:12px;
                 background:#eef3f8;color:#1f4e79;font-size:12px;font-weight:600}
      .ge-ok {background:#e7f6ec;color:#1e7b3c}
      .ge-step {border-left:3px solid #1f4e79;padding:4px 0 4px 12px;margin:6px 0}
      .ge-card {border:1px solid #e3e7ec;border-radius:10px;padding:14px 16px;background:#fbfcfd}
      .ge-big {font-size:28px;font-weight:700;color:#1e7b3c}
      .ge-muted {color:#6b7480;font-size:13px}
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------- AWS helpers ----------------

@st.cache_resource
def arn() -> str:
    return runtime_arn()


@st.cache_resource
def param(name: str) -> str:
    ssm = boto3.client("ssm", region_name=REGION)
    return ssm.get_parameter(Name=f"/app/workshop/govease/{name}")["Parameter"]["Value"]


@st.cache_data(ttl=300)
def citizen_profile(citizen_id: str) -> dict[str, str]:
    table = boto3.resource("dynamodb", region_name=REGION).Table(param("citizens-table"))
    item = table.get_item(Key={"citizen_id": citizen_id}).get("Item") or {}
    return {"name": item.get("name", citizen_id), "language": item.get("language", "en")}


def upload_document(name: str, data: bytes, citizen_id: str) -> str:
    # Validate at the trust boundary: allowed types and size only, and a safe key name
    ext = name.rsplit(".", 1)[-1].lower()
    if ext not in UPLOAD_TYPES:
        raise ValueError(f"Unsupported file type .{ext}")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise ValueError(f"File is larger than {MAX_UPLOAD_MB} MB")
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", name)[-80:]
    # Each citizen's uploads sit under their own prefix, ready for per-citizen access rules
    key = f"uploads/{citizen_id}/{uuid.uuid4().hex[:8]}-{safe_name}"
    boto3.client("s3", region_name=REGION).put_object(
        Bucket=param("documents-bucket"), Key=key, Body=data, ContentType=CONTENT_TYPES[ext]
    )
    return key


def resolve_documents(labels: list[str], options: dict[str, str]) -> list[str]:
    keys = []
    for label in labels:
        key = options[label]
        if key.startswith(LOCAL):
            # Upload each local sample once per session, so the demo shows real uploads through Textract
            cache = st.session_state.setdefault("demo_uploads", {})
            if key not in cache:
                path = SAMPLES_DIR / key[len(LOCAL):]
                cache[key] = upload_document(path.name, path.read_bytes(), DEMO_CITIZEN)
            key = cache[key]
        elif key == UPLOADED:
            key = st.session_state.upload["key"]
        keys.append(key)
    return keys


# ---------------- Presentation helpers ----------------

def mask(value: Any) -> Any:
    # Long digit runs are ID-like; show only the last 4 characters on a projected screen.
    # Dates also have 8 digits, so leave values that start with a YYYY-MM-DD date alone.
    if isinstance(value, str) and not re.match(r"\d{4}-\d{2}-\d{2}", value) and len(re.sub(r"\D", "", value)) >= 8:
        return re.sub(r"\d(?=(?:\D*\d){4})", "•", value)
    return value


def mask_all(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: mask_all(v) for k, v in data.items()}
    if isinstance(data, list):
        return [mask_all(v) for v in data]
    return mask(data)


def short_name(key: str) -> str:
    return key.rsplit("/", 1)[-1].split("-", 1)[-1] if key.startswith("uploads/") else key.rsplit("/", 1)[-1]


def render_step(step: dict[str, Any], batch_size: int = 1) -> None:
    icon, label, service = TOOLS.get(step["name"], ("🛠️", step["name"], "AWS Lambda"))
    done = "output" in step
    ok = done and step.get("status") == "success" and not (isinstance(step["output"], dict) and "error" in step["output"])
    # Tools the agent runs together return together, so they share one measured duration
    timing = f"⚡ {batch_size} in parallel · {step.get('ms')} ms" if batch_size > 1 else f"{step.get('ms')} ms"
    state = f"✅ {timing}" if ok else ("⚠️ error" if done else "⏳ running")
    target = step["input"].get("document_key") or step["input"].get("service_id") or step["input"].get("name") or ""
    st.markdown(
        f"<div class='ge-step'><b>{icon} {label}</b> "
        f"<span class='ge-badge'>{service}</span><span class='ge-badge'>Gateway → Lambda</span>"
        f"<span class='ge-badge {'ge-ok' if ok else ''}'>{state}</span><br>"
        f"<span class='ge-muted'>{short_name(target) if target else ''}</span></div>",
        unsafe_allow_html=True,
    )
    if not done:
        return
    out = mask_all(step["output"])
    if step["name"] == "extract_document" and isinstance(out, dict) and out.get("fields"):
        st.dataframe([{"Field": k, "Value": v} for k, v in out["fields"].items()],
                     hide_index=True, width="stretch")
    elif step["name"] == "lookup_service" and isinstance(out, dict):
        for svc in out.get("services", [out.get("service")]):
            if svc:
                a, b = st.columns(2)
                a.metric("Fee", f"AED {svc.get('fee')}")
                b.metric("Processing", f"{svc.get('timeline_days')} day(s)")
                st.caption(f"{svc.get('department', '')} · required: {svc.get('required_documents', '')}")
    elif step["name"] == "submit_application" and isinstance(out, dict) and out.get("application_id"):
        st.markdown(
            f"<div class='ge-card'><span class='ge-muted'>Application submitted</span><br>"
            f"<span class='ge-big'>{out['application_id']}</span><br>"
            f"Expected by <b>{out.get('expected_date')}</b> · {out.get('department')} · status {out.get('status')}</div>",
            unsafe_allow_html=True,
        )
    elif step["name"] == "check_status" and isinstance(out, dict) and out.get("applications"):
        st.dataframe(out["applications"], hide_index=True, width="stretch")
    elif step["name"] == "search_knowledge" and isinstance(out, dict) and "personal_documents" in out:
        rows = (
            [{"Source": "🔒 Your documents", "Document": p["source"], "Passage": p["section"]}
             for p in out["personal_documents"]]
            + [{"Source": "📘 Ejari guide", "Document": p["source"], "Passage": p["section"]}
               for p in out["ejari_guide"]]
            + [{"Source": "🏛️ Bedrock Knowledge Base", "Document": p["source"], "Passage": f"relevance {p['score']}"}
               for p in out["policy_knowledge_base"]]
        )
        st.caption(f"Retrieved {len(rows)} passages · today is {out.get('today')}")
        st.dataframe(rows, hide_index=True, width="stretch")
    with st.expander("Raw tool call", expanded=False):
        st.json({"input": mask_all(step["input"]), "output": out})


def format_log(log: list[tuple[float, str]]) -> str:
    return "\n".join(f"+{t:6.2f}s  {line}" for t, line in log)


def compact(data: Any, limit: int = 160) -> str:
    # One-line, masked preview of a tool's input or output for the activity log
    text = json.dumps(mask_all(data), ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def batch_size(steps: list[dict[str, Any]], step: dict[str, Any]) -> int:
    # Steps that finished with the same duration were one parallel batch of tool calls
    return sum(1 for s in steps if s.get("ms") is not None and s.get("ms") == step.get("ms"))


def render_summary(turn: dict[str, Any]) -> None:
    steps = turn["steps"]
    docs = sum(1 for s in steps if s["name"] == "extract_document")
    fields = sum(len(s.get("output", {}).get("fields", {})) for s in steps
                 if s["name"] == "extract_document" and isinstance(s.get("output"), dict))
    seconds = (turn.get("ms") or 0) / 1000
    cols = st.columns(4)
    cols[0].metric("Tool calls", len(steps))
    cols[1].metric("Documents read", docs)
    cols[2].metric("Fields extracted", fields)
    cols[3].metric("Total time", f"{seconds:.0f} s")
    st.markdown(
        f"<div class='ge-card'>⏱️ <b>Today:</b> {BASELINE} &nbsp;→&nbsp; "
        f"<b>With GovEase:</b> <span style='color:#1e7b3c;font-weight:700'>{seconds:.0f} seconds</span>, from home"
        + _detail_line(turn) + "</div>",
        unsafe_allow_html=True,
    )
    if not steps:
        st.caption("No step details: the deployed agent predates step streaming. Deploy the latest main.py to see each step.")


def _detail_line(turn: dict[str, Any]) -> str:
    # Show model metrics only when the agent sent them; `or 0` also covers values stored as None
    if not turn.get("input_tokens"):
        return ""
    return (f"<br><span class='ge-muted'>{turn.get('cycles') or 0} reasoning cycles · "
            f"{turn.get('input_tokens') or 0:,} input / {turn.get('output_tokens') or 0:,} output tokens · "
            f"model {turn.get('model') or ''}</span>")


# ---------------- Mock UAE PASS sign-in ----------------

if "session_id" not in st.session_state:
    st.session_state.update(session_id=str(uuid.uuid4()), messages=[], turns=[], signed_in=False)

if not st.session_state.signed_in:
    _, mid, _ = st.columns([1, 1.3, 1])
    with mid:
        st.markdown(
            """
            <div class='ge-card' style='text-align:center;margin-top:30px'>
              <div style='font-size:40px'>🏛️</div>
              <div style='font-size:26px;font-weight:700'>GovEase</div>
              <div class='ge-muted' style='margin-bottom:18px'>Government services, done for you</div>
              <div style='font-size:20px;font-weight:700;color:#1a1a1a'>UAE PASS</div>
              <div class='ge-muted'>Mock sign-in for the demo</div>
              <div style='text-align:left;margin-top:14px;font-size:14px;line-height:1.7'>
                GovEase is requesting permission to:<br>
                • read your name and Emirates ID details<br>
                • read the documents you upload<br>
                • submit applications for you, <b>only after you confirm</b>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.text_input("Emirates ID or mobile number", placeholder="784-XXXX-XXXXXXX-X")
        if st.button("Sign in with UAE PASS", type="primary", width="stretch"):
            st.session_state.signed_in = True
            st.rerun()
        st.caption("Demo only. Nothing is verified, sent, or stored.")
    st.stop()


# ---------------- Sidebar: citizen, documents, demo ----------------

with st.sidebar:
    citizen_id = st.selectbox("Citizen", CITIZENS, index=CITIZENS.index(DEMO_CITIZEN))
    profile = citizen_profile(citizen_id)
    st.markdown(f"**{profile['name']}**  \n{citizen_id} · prefers `{profile['language']}`")
    st.markdown("<span class='ge-badge ge-ok'>UAE PASS verified (mock)</span>", unsafe_allow_html=True)

    st.subheader("Documents")
    uploaded = st.file_uploader(f"Upload a document (PDF/image, ≤{MAX_UPLOAD_MB} MB)", type=UPLOAD_TYPES)
    if uploaded is None:
        st.session_state.pop("upload", None)
    elif st.session_state.get("upload", {}).get("file_id") != uploaded.file_id:
        # Streamlit reruns on every click, so upload each file only once
        try:
            key = upload_document(uploaded.name, uploaded.getvalue(), citizen_id)
            st.session_state.upload = {"file_id": uploaded.file_id, "key": key, "name": uploaded.name}
        except Exception as exc:
            st.error(f"Upload failed: {type(exc).__name__}: {exc}")
    if st.session_state.get("upload"):
        st.success(f"Uploaded to encrypted S3: {st.session_state.upload['name']}")

    options = dict(DEMO_DOCS)
    if st.session_state.get("upload"):
        options[f"Your upload: {st.session_state.upload['name']}"] = UPLOADED
    picked = st.multiselect("Attach to the next message", list(options), default=DEMO_DEFAULT)
    with st.expander("Download sample documents"):
        for sample in sorted(SAMPLES_DIR.glob("*.pdf")):
            st.download_button(f"⬇ {sample.name}", sample.read_bytes(), file_name=sample.name,
                               mime="application/pdf", key=sample.name)

    st.divider()
    run_demo = st.button("▶ Run Ejari demo", type="primary", width="stretch")
    st.caption("Registers a new tenancy contract with the documents ticked above.")
    if st.button("New conversation", width="stretch"):
        st.session_state.update(session_id=str(uuid.uuid4()), messages=[], turns=[], sent_docs=[])
        st.rerun()
    if st.button("Sign out", width="stretch"):
        st.session_state.signed_in = False
        st.rerun()


# ---------------- Header ----------------

st.markdown(
    f"## 🏛️ GovEase &nbsp;<span class='ge-muted'>for {profile['name']}</span>",
    unsafe_allow_html=True,
)
st.markdown(
    "<span class='ge-badge'>Amazon Bedrock AgentCore Runtime</span>"
    "<span class='ge-badge'>Claude Sonnet 5.5</span><span class='ge-badge'>AgentCore Gateway (MCP)</span>"
    "<span class='ge-badge'>AgentCore Memory</span><span class='ge-badge'>Amazon Textract</span>"
    f"<span class='ge-badge'>{REGION}</span>"
    f"<span class='ge-badge'>session {st.session_state.session_id[:8]}</span>",
    unsafe_allow_html=True,
)

chat_col, process_col = st.columns([1.15, 1], gap="large")

with chat_col:
    st.markdown("#### 💬 Conversation")
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

with process_col:
    st.markdown("#### ⚙️ What the agent is doing")
    process_area = st.container()
    with process_area:
        if not st.session_state.turns:
            st.info("Each step the agent takes appears here live: which documents it reads, "
                    "which rules it checks, and what it submits.")
        for i, turn in enumerate(st.session_state.turns):
            latest = i == len(st.session_state.turns) - 1
            with st.expander(f"Request {i + 1}: {len(turn['steps'])} steps, {(turn.get('ms') or 0) / 1000:.0f} s",
                             expanded=latest):
                for step in turn["steps"]:
                    render_step(step, batch_size(turn["steps"], step))
                if "ms" in turn:
                    render_summary(turn)
                if turn.get("log"):
                    with st.popover("📜 Full activity log", width="stretch"):
                        st.code(format_log(turn["log"]), language="text")


# ---------------- Input: demo button, quick replies, or typed message ----------------

prompt = st.chat_input("Ask GovEase about a government service or your contract")
keys: list[str] = []
attach = True  # Contract questions are answered from stored knowledge, so they skip uploads
last = st.session_state.messages[-1]["content"] if st.session_state.messages else ""
awaiting_confirmation = bool(re.search(r"confirm|reply \"?yes", last, re.I))
if awaiting_confirmation and not prompt and not run_demo:
    with chat_col:
        c1, c2 = st.columns(2)
        if c1.button("✅ Yes, submit it", width="stretch"):
            prompt = "Yes, the details are correct. Please submit it."
        if c2.button("✋ Not yet", width="stretch"):
            prompt = "Not yet, please don't submit anything."

if not prompt and not run_demo:
    with chat_col:
        st.caption("Ask about your tenancy contract:")
        qcols = st.columns(3)
        for n, question in enumerate(CONTRACT_QUESTIONS):
            if qcols[n % 3].button(question, key=f"q{n}", width="stretch"):
                prompt, attach = question, False

if run_demo:
    citizen_id = DEMO_CITIZEN  # The sample documents name Aisha, so the demo always runs as her
    prompt = DEMO_REQUEST + (" I've attached: " + ", ".join(picked) + "." if picked else "")
    st.session_state.update(session_id=str(uuid.uuid4()), messages=[], turns=[], sent_docs=[])
# Attach each ticked document once per conversation, not again on every follow-up message
new_docs = [label for label in picked if label not in st.session_state.get("sent_docs", [])] if attach else []
if prompt and new_docs:
    try:
        keys = resolve_documents(new_docs, options)
        st.session_state.sent_docs = st.session_state.get("sent_docs", []) + new_docs
    except Exception as exc:
        st.error(f"Could not upload the documents: {type(exc).__name__}: {exc}")
        prompt = None

if prompt:
    shown = prompt + ("\n\n" + "  ".join(f"📎 `{short_name(k)}`" for k in keys) if keys else "")
    st.session_state.messages.append({"role": "user", "content": shown})
    turn: dict[str, Any] = {"steps": [], "log": []}
    st.session_state.turns.append(turn)
    with chat_col:
        with st.chat_message("user"):
            st.markdown(shown)
        with st.chat_message("assistant"):
            reply = st.empty()
    with process_col:
        live = st.status("GovEase is working on it...", expanded=True)

    payload = {"prompt": prompt, "actor_id": citizen_id}
    if keys:
        payload.update(document_key=keys[0], document_keys=keys)
    text, started = "", time.time()

    def log(line: str) -> None:
        # Every event goes to the live panel and to the turn's log, with time since the request
        turn["log"].append((time.time() - started, line))
        live.write(f"`+{time.time() - started:5.1f}s` {line}")

    log(f"📨 Request sent to AgentCore Runtime · citizen {citizen_id} · {len(keys)} document(s)")
    try:
        for event in invoke(arn(), st.session_state.session_id, payload):
            kind = event.get("type")
            if kind == "start":
                turn["model"] = event.get("model")
                log(f"🧠 Agent started · {event.get('model')} · memory {'on' if event.get('memory') else 'off'}")
            elif kind == "tools":
                log(f"🔌 Gateway connected · {len(event['names'])} tools: {', '.join(event['names'])}")
            elif kind == "tool_start":
                turn["steps"].append(dict(event))
                icon, label, service = TOOLS.get(event["name"], ("🛠️", event["name"], "AWS Lambda"))
                log(f"{icon} → {event['name']} via {service} · input {compact(event['input'])}")
            elif kind == "tool_end":
                step = next((s for s in turn["steps"] if s["id"] == event["id"]), None)
                log(f"✅ ← {step['name'] if step else 'tool'} {event['status']} in {event['ms']} ms · "
                    f"output {compact(event['output'])}")
                if step:
                    step.update(status=event["status"], output=event["output"], ms=event["ms"])
                    with live:
                        render_step(step, batch_size(turn["steps"], step))
            elif kind == "text":
                if not text:
                    log("✍️ Model is writing the answer")
                text += event["data"]
                reply.markdown(text + " ▌")
            elif kind == "done":
                text = event.get("text") or text
                # Older deployments send no metrics, so store only the values that arrived
                turn.update({k: event[k] for k in ("ms", "cycles", "input_tokens", "output_tokens")
                             if event.get(k) is not None})
                log(f"🏁 Done · {turn.get('cycles', '?')} reasoning cycles · "
                    f"{turn.get('input_tokens', '?')} in / {turn.get('output_tokens', '?')} out tokens")
            elif kind == "error":
                text = f"⚠️ {event.get('message')}"
                log(f"⚠️ Error: {event.get('message')}")
        # Fall back to the time measured here when the agent sent none
        turn["ms"] = turn.get("ms") or int((time.time() - started) * 1000)
        live.update(label=f"Done: {len(turn['steps'])} steps in {turn['ms'] / 1000:.0f} s", state="complete")
    except Exception as exc:
        text = f"⚠️ Could not reach the agent: {type(exc).__name__}: {exc}"
        live.update(label="Agent call failed", state="error")
    reply.markdown(text)
    st.session_state.messages.append({"role": "assistant", "content": text})
    st.rerun()
