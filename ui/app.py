"""GovEase demo UI: chat with the agent, attach documents in the chat, and watch each step.

Real: the deployed AgentCore agent, its Gateway tools, Textract, DynamoDB, S3, the Bedrock KB.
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
SUGGESTIONS = [
    "When is my next cheque due?",
    "Is chiller included in my contract?",
    "What is the final date for leaving the apartment?",
    "What is the penalty if I leave early?",
    "Register my tenancy contract with Ejari.",
    "What is the status of my applications?",
]
# Tool -> (icon, AWS service that does the work)
TOOLS = {
    "search_knowledge": ("📚", "S3 + Bedrock KB"),
    "extract_document": ("📄", "Textract"),
    "lookup_service": ("📋", "DynamoDB"),
    "submit_application": ("📤", "DynamoDB"),
    "check_status": ("🔎", "DynamoDB"),
    "book_appointment": ("📅", "mock"),
    "translate_text": ("🌐", "Translate"),
}

st.set_page_config(page_title="GovEase", page_icon="🏛️", layout="wide")
st.markdown(
    """
    <style>
      .block-container {padding-top: 1.4rem;}
      .ge-badge {display:inline-block;padding:1px 8px;margin:1px 3px 1px 0;border-radius:10px;
                 background:#eef3f8;color:#1f4e79;font-size:11px;font-weight:600}
      .ge-step {font-family:ui-monospace,Menlo,monospace;font-size:12.5px;line-height:1.5;
                border-left:2px solid #1f4e79;padding:2px 0 2px 10px;margin:4px 0}
      .ge-err {border-left-color:#c0392b}
      .ge-muted {color:#6b7480;font-size:12px}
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


@st.cache_resource
def s3():
    return boto3.client("s3", region_name=REGION)


ARABIC = re.compile(r"[\u0600-\u06FF]")


def is_arabic(text: str) -> bool:
    # Mostly-Arabic text, ignoring digits, Latin ids, and punctuation
    letters = re.findall(r"[A-Za-z\u0600-\u06FF]", text)
    return bool(letters) and sum(1 for c in letters if ARABIC.match(c)) / len(letters) > 0.5


def translate(text: str) -> tuple[str, str, int]:
    # Arabic to English or English to Arabic with Amazon Translate; returns text, direction, ms
    target = "en" if is_arabic(text) else "ar"
    started = time.time()
    result = boto3.client("translate", region_name=REGION).translate_text(
        Text=text[:9000], SourceLanguageCode="auto", TargetLanguageCode=target
    )
    return result["TranslatedText"], f"{result['SourceLanguageCode']}→{target}", int((time.time() - started) * 1000)


def show_text(text: str) -> None:
    # Arabic reads right to left; blank lines around the text keep its markdown formatting
    if is_arabic(text):
        st.markdown(f"<div dir='rtl' style='text-align:right'>\n\n{text}\n\n</div>", unsafe_allow_html=True)
    else:
        st.markdown(text)


def table(name: str):
    return boto3.resource("dynamodb", region_name=REGION).Table(param(f"{name}-table"))


@st.cache_data(ttl=300)
def citizen_profile(citizen_id: str) -> dict[str, str]:
    item = table("citizens").get_item(Key={"citizen_id": citizen_id}).get("Item") or {}
    return {"name": item.get("name", citizen_id), "language": item.get("language", "en")}


def list_prefix(prefix: str) -> list[dict[str, Any]]:
    return s3().list_objects_v2(Bucket=param("documents-bucket"), Prefix=prefix).get("Contents", [])


def documents_on_file(citizen_id: str) -> list[dict[str, Any]]:
    # Documents the agent has read and saved for this citizen; these are what it answers from
    return [o for o in list_prefix(f"knowledge/{citizen_id}/") if o["Key"].endswith(".md")]


def applications(citizen_id: str) -> list[dict[str, Any]]:
    return [a for a in table("applications").scan()["Items"] if a.get("citizen_id") == citizen_id]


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
    s3().put_object(Bucket=param("documents-bucket"), Key=key, Body=data, ContentType=CONTENT_TYPES[ext])
    return key


def reset_demo(citizen_id: str) -> tuple[int, int]:
    # Start the demo from nothing on file: this citizen's uploads, saved knowledge, and the
    # applications GovEase submitted (ids APP-<citizen>-...). Seeded applications stay.
    objects = list_prefix(f"uploads/{citizen_id}/") + list_prefix(f"knowledge/{citizen_id}/")
    for obj in objects:
        s3().delete_object(Bucket=param("documents-bucket"), Key=obj["Key"])
    created = [a for a in applications(citizen_id) if a["application_id"].startswith(f"APP-{citizen_id}-")]
    for app in created:
        table("applications").delete_item(Key={"application_id": app["application_id"]})
    return len(objects), len(created)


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


def doc_name(key: str) -> str:
    # Strip the folder and the random upload prefix: uploads/CIT-01/1a2b3c4d-lease.pdf -> lease.pdf
    name = key.rsplit("/", 1)[-1]
    return name.split("-", 1)[-1] if re.match(r"^[0-9a-f]{8}-", name) else name


def compact(data: Any, limit: int = 140) -> str:
    text = json.dumps(mask_all(data), ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def call_args(step: dict[str, Any]) -> str:
    args = step.get("input", {})
    shown = {k: (doc_name(v) if k == "document_key" else v) for k, v in args.items() if k != "citizen_id"}
    if "question" in shown:
        shown["question"] = shown["question"][:48] + ("…" if len(shown["question"]) > 48 else "")
    return ", ".join(f"{k}={v!r}" for k, v in shown.items())


def result_summary(step: dict[str, Any]) -> str:
    out = step.get("output")
    if not isinstance(out, dict):
        return "…" if "output" not in step else "done"
    if "error" in out:
        return f"error: {out['error']}"
    name = step["name"]
    if name == "search_knowledge":
        return (f"{out.get('personal_documents_found', len(out.get('personal_documents', [])))} personal · "
                f"{len(out.get('ejari_guide', []))} guide · {len(out.get('policy_knowledge_base', []))} KB passages")
    if name == "extract_document":
        return f"{len(out.get('fields', {}))} fields" + (" · saved to knowledge" if out.get("saved_to_knowledge") else "")
    if name == "lookup_service":
        svcs = out.get("services") or [out.get("service") or {}]
        return " | ".join(f"{s.get('service_id')} AED {s.get('fee')} {s.get('timeline_days')}d" for s in svcs)
    if name == "submit_application":
        return f"{out.get('application_id')} · due {out.get('expected_date')}"
    if name == "check_status":
        apps = out.get("applications", [])
        return f"{len(apps)} applications · {sum(1 for a in apps if a.get('overdue'))} overdue"
    if name == "translate_text":
        return f"translated from {out.get('source_language')}"
    return compact(out, 60)


def render_step(step: dict[str, Any]) -> None:
    icon, service = TOOLS.get(step["name"], ("🛠️", "Lambda"))
    out = step.get("output")
    failed = isinstance(out, dict) and "error" in out or step.get("status") == "error"
    timing = f"{step['ms']} ms" if "ms" in step else "running"
    st.markdown(
        f"<div class='ge-step {'ge-err' if failed else ''}'>{icon} <b>{step['name']}</b>({call_args(step)})<br>"
        f"&nbsp;&nbsp;→ {result_summary(step)} <span class='ge-badge'>{service}</span>"
        f"<span class='ge-badge'>{timing}</span></div>",
        unsafe_allow_html=True,
    )


def render_step_details(step: dict[str, Any]) -> None:
    out = mask_all(step.get("output"))
    if step["name"] == "extract_document" and isinstance(out, dict) and out.get("fields"):
        st.dataframe([{"Field": k, "Value": v} for k, v in out["fields"].items()], hide_index=True, width="stretch")
    elif step["name"] == "search_knowledge" and isinstance(out, dict):
        rows = ([{"Source": "citizen document", "File": p["source"], "Passage": p["section"]} for p in out.get("personal_documents", [])]
                + [{"Source": "Ejari guide", "File": p["source"], "Passage": p["section"]} for p in out.get("ejari_guide", [])]
                + [{"Source": "Bedrock KB", "File": p["source"], "Passage": f"score {p.get('score')}"} for p in out.get("policy_knowledge_base", [])])
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
    st.json({"tool": step["name"], "input": mask_all(step.get("input")), "output": out}, expanded=False)


def render_turn(turn: dict[str, Any], number: int, expanded: bool) -> None:
    secs = (turn.get("ms") or 0) / 1000
    mode = "" if turn.get("knowledge", True) else " · KB off"
    title = f"Turn {number} · {len(turn['steps'])} tool calls · {secs:.1f} s{mode}"
    with st.expander(title, expanded=expanded):
        if not turn["steps"]:
            st.caption("Answered without tools." if "ms" in turn else "Waiting for the agent…")
        for step in turn["steps"]:
            render_step(step)
        if turn["steps"]:
            with st.popover("Step details", width="stretch"):
                for step in turn["steps"]:
                    st.markdown(f"**{step['name']}** ({step.get('ms', '?')} ms)")
                    render_step_details(step)
        if turn.get("log"):
            with st.popover("Event log", width="stretch"):
                st.code("\n".join(f"+{t:6.2f}s  {line}" for t, line in turn["log"]), language="text")
        if turn.get("input_tokens"):
            st.caption(f"{turn.get('cycles') or 0} model cycles · {turn['input_tokens']:,} in / "
                       f"{turn.get('output_tokens') or 0:,} out tokens")


# ---------------- Session and mock UAE PASS sign-in ----------------

if "session_id" not in st.session_state:
    st.session_state.update(session_id=str(uuid.uuid4()), messages=[], turns=[], signed_in=False, citizen=CITIZENS[0])

if not st.session_state.signed_in:
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        st.markdown("<div style='text-align:center;margin-top:24px'><div style='font-size:38px'>🏛️</div>"
                    "<div style='font-size:24px;font-weight:700'>GovEase</div>"
                    "<div class='ge-muted'>Sign in with UAE PASS (mock)</div></div>", unsafe_allow_html=True)
        with st.container(border=True):
            picked = st.selectbox("Demo citizen", CITIZENS, format_func=lambda c: f"{c} · {citizen_profile(c)['name']}")
            st.text_input("Emirates ID or mobile number", placeholder="784-XXXX-XXXXXXX-X")
            st.caption("GovEase will read the documents you attach and submit applications only after you confirm.")
            if st.button("Sign in with UAE PASS", type="primary", width="stretch"):
                # Widget values are dropped once the sign-in page stops rendering, so keep a copy
                st.session_state.update(signed_in=True, citizen=picked)
                st.rerun()
        st.caption("Demo only. Nothing is verified, sent, or stored.")
    st.stop()

citizen_id = st.session_state.citizen
profile = citizen_profile(citizen_id)


# ---------------- Sidebar: loaded data only ----------------

with st.sidebar:
    st.markdown(f"### {profile['name']}")
    st.caption(f"{citizen_id} · language `{profile['language']}` · UAE PASS (mock)")

    st.markdown("**Documents on file**")
    docs = documents_on_file(citizen_id)
    if docs:
        for d in docs:
            st.markdown(f"<span class='ge-muted'>📄 {doc_name(d['Key']).rsplit('.', 1)[0]} · "
                        f"{d['LastModified']:%d %b %H:%M}</span>", unsafe_allow_html=True)
    else:
        st.caption("None yet. Attach documents in the chat.")

    st.markdown("**Applications**")
    apps = applications(citizen_id)
    if apps:
        st.dataframe([{"id": a["application_id"], "service": a["service_id"].replace("SVC-", ""), "status": a["status"]}
                      for a in apps], hide_index=True, width="stretch")
    else:
        st.caption("None.")

    st.markdown("**Shared knowledge**")
    shared = [doc_name(o["Key"]) for o in list_prefix("knowledge/shared/")]
    st.caption(" · ".join(shared + ["Bedrock KB: service requirements, linked processes"]))


# ---------------- Header and layout ----------------

head, menu = st.columns([5, 1])
head.markdown("## 🏛️ GovEase")
with menu.popover("⋯ Session", width="stretch"):
    if st.button("New conversation", width="stretch"):
        st.session_state.update(session_id=str(uuid.uuid4()), messages=[], turns=[])
        st.rerun()
    if st.button(f"Reset {profile['name'].split()[0]}'s demo data", width="stretch",
                 help="Removes uploads, saved knowledge, and applications submitted in the demo"):
        files, apps_removed = reset_demo(citizen_id)
        st.toast(f"Removed {files} files and {apps_removed} applications")
        st.session_state.update(session_id=str(uuid.uuid4()), messages=[], turns=[])
        st.rerun()
    if st.button("Sign out", width="stretch"):
        st.session_state.signed_in = False
        st.rerun()
    st.caption("Sample documents to attach:")
    for sample in sorted(SAMPLES_DIR.glob("*.pdf")):
        st.download_button(sample.name, sample.read_bytes(), file_name=sample.name, mime="application/pdf",
                           key=f"dl-{sample.name}", width="stretch")

st.markdown(
    "<span class='ge-badge'>AgentCore Runtime</span><span class='ge-badge'>Claude Sonnet 5.5</span>"
    "<span class='ge-badge'>Gateway · MCP</span><span class='ge-badge'>Memory</span>"
    f"<span class='ge-badge'>{REGION}</span><span class='ge-badge'>session {st.session_state.session_id[:8]}</span>",
    unsafe_allow_html=True,
)

chat_col, process_col = st.columns([1.2, 1], gap="large")

with chat_col:
    c1, c2 = st.columns([1, 1.3])
    use_kb = c1.toggle("Use knowledge base", value=True, key="use_kb",
                       help="Off: the agent ignores stored knowledge and works only from documents attached in this chat.")
    reply_lang = c2.segmented_control("Reply in", ["Auto", "English", "العربية"], default="Auto",
                                      key="reply_lang", label_visibility="collapsed")
    if not use_kb:
        st.caption("Knowledge base off · attach documents to the chat and the agent reads them directly.")

    for i, msg in enumerate(st.session_state.messages):
        with st.chat_message(msg["role"]):
            show_text(msg["content"])
            if msg.get("translation"):
                with st.container(border=True):
                    show_text(msg["translation"])
                    st.caption(f"Amazon Translate · {msg['translation_info']}")
            elif msg["role"] == "assistant" and not msg["content"].startswith("⚠️"):
                label = "🌐 English" if is_arabic(msg["content"]) else "🌐 العربية"
                if st.button(label, key=f"tr{i}", help="Translate this reply with Amazon Translate"):
                    try:
                        text, direction, ms = translate(msg["content"])
                        msg.update(translation=text, translation_info=f"{direction} · {ms} ms")
                    except Exception as exc:
                        st.error(f"Translation failed: {type(exc).__name__}: {exc}")
                    st.rerun()

with process_col:
    st.markdown("##### What the agent is doing")
    if not st.session_state.turns:
        st.caption("Tool calls, inputs, results, and timings appear here as they happen.")
    for i, turn in enumerate(st.session_state.turns):
        render_turn(turn, i + 1, expanded=i == len(st.session_state.turns) - 1)
    if st.session_state.turns and "ms" in st.session_state.turns[-1]:
        total_ms = sum(t.get("ms") or 0 for t in st.session_state.turns)
        total_tools = sum(len(t["steps"]) for t in st.session_state.turns)
        st.caption(f"Conversation: {len(st.session_state.turns)} turns · {total_tools} tool calls · "
                   f"{total_ms / 1000:.0f} s, compared with about 3 days in person")


# ---------------- Input: chat with attachments, suggestions, confirmation ----------------

submission = st.chat_input(
    "Ask about a service or your contract, or attach a document",
    accept_file="multiple", file_type=UPLOAD_TYPES, max_upload_size=MAX_UPLOAD_MB,
)
prompt = (submission.text or "").strip() if submission else ""
files = list(submission.files) if submission else []

last = st.session_state.messages[-1]["content"] if st.session_state.messages else ""
if not prompt and not files:
    with chat_col:
        if re.search(r"confirm|reply \"?yes", last, re.I):
            c1, c2 = st.columns(2)
            if c1.button("✅ Yes, submit it", width="stretch"):
                prompt = "Yes, the details are correct. Please submit it."
            if c2.button("✋ Not yet", width="stretch"):
                prompt = "Not yet, please don't submit anything."
        elif not st.session_state.messages:
            st.caption("Try asking:")
            cols = st.columns(2)
            for n, question in enumerate(SUGGESTIONS):
                if cols[n % 2].button(question, key=f"s{n}", width="stretch"):
                    prompt = question

if files and not prompt:
    prompt = "I've attached " + ("this document." if len(files) == 1 else "these documents.")

if prompt:
    keys = []
    try:
        keys = [upload_document(f.name, f.getvalue(), citizen_id) for f in files]
    except Exception as exc:
        st.error(f"Upload failed: {type(exc).__name__}: {exc}")
        st.stop()

    shown = prompt + ("\n\n" + "  ".join(f"📎 `{doc_name(k)}`" for k in keys) if keys else "")
    st.session_state.messages.append({"role": "user", "content": shown})
    turn: dict[str, Any] = {"steps": [], "log": []}
    st.session_state.turns.append(turn)
    with chat_col:
        with st.chat_message("user"):
            show_text(shown)
        with st.chat_message("assistant"):
            reply = st.empty()
            reply.markdown("_Thinking…_")
    with process_col:
        live = st.container(border=True)
        live.caption(f"Turn {len(st.session_state.turns)} · live")

    text, started = "", time.time()
    slots: dict[str, Any] = {}

    def log(line: str) -> None:
        turn["log"].append((time.time() - started, line))

    language = {"English": "en", "العربية": "ar"}.get(reply_lang or "Auto", "")
    log(f"POST InvokeAgentRuntime · actor={citizen_id} · documents={len(keys)} · "
        f"knowledge={'on' if use_kb else 'off'} · reply={language or 'auto'}")
    payload = {"prompt": prompt, "actor_id": citizen_id, "use_knowledge": use_kb}
    if language:
        payload["reply_language"] = language
    turn["knowledge"] = use_kb
    if keys:
        payload.update(document_key=keys[0], document_keys=keys)
    try:
        for event in invoke(arn(), st.session_state.session_id, payload):
            kind = event.get("type")
            if kind == "start":
                log(f"agent start · model={event.get('model')} · memory={'on' if event.get('memory') else 'off'}")
            elif kind == "tools":
                log(f"gateway tools/list · {len(event['names'])} tools")
            elif kind == "tool_start":
                step = dict(event)
                turn["steps"].append(step)
                log(f"tools/call {event['name']} · {compact(event['input'])}")
                # Show the call as running now, then update the same line when its result arrives
                slots[event["id"]] = live.empty()
                with slots[event["id"]].container():
                    render_step(step)
            elif kind == "tool_end":
                step = next((s for s in turn["steps"] if s["id"] == event["id"]), None)
                log(f"result {step['name'] if step else '?'} · {event['status']} · {event['ms']} ms · {compact(event['output'])}")
                if step:
                    step.update(status=event["status"], output=event["output"], ms=event["ms"])
                    with slots[event["id"]].container():
                        render_step(step)
            elif kind == "text":
                if not text:
                    log("model streaming answer")
                text += event["data"]
                with reply.container():
                    show_text(text + " ▌")
            elif kind == "done":
                text = event.get("text") or text
                turn.update({k: event[k] for k in ("ms", "cycles", "input_tokens", "output_tokens")
                             if event.get(k) is not None})
                log(f"done · cycles={turn.get('cycles')} · tokens in={turn.get('input_tokens')} out={turn.get('output_tokens')}")
            elif kind == "error":
                text = f"⚠️ {event.get('message')}"
                log(f"error · {event.get('message')}")
    except Exception as exc:
        text = f"⚠️ Could not reach the agent: {type(exc).__name__}: {exc}"
        log(f"client error · {type(exc).__name__}")
    turn["ms"] = turn.get("ms") or int((time.time() - started) * 1000)
    with reply.container():
        show_text(text)
    st.session_state.messages.append({"role": "assistant", "content": text})
    st.rerun()
