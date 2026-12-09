"""GovEase mock web UI: a Streamlit chat that calls the deployed agent.

Mock parts: citizens are the seeded CIT-01..03 and documents are picked from the
kit's samples/ folder instead of uploaded. The agent call itself is real.
"""

import json
import os
import uuid

import boto3
import streamlit as st

REGION = "us-west-2"
CITIZENS = {"CIT-01": "Citizen CIT-01", "CIT-02": "Citizen CIT-02", "CIT-03": "Citizen CIT-03"}
SAMPLES = [
    "samples/national-id.pdf",
    "samples/lease-contract.pdf",
    "samples/business-license.pdf",
    "samples/tax-clearance-certificate.pdf",
    "samples/vehicle-title.pdf",
    "samples/insurance-certificate.pdf",
]
DEMO_PROMPT = "I need to renew my business license and change my address. Here is my ID."


@st.cache_resource
def runtime_arn() -> str:
    # Find the deployed runtime by name so no ARN is hardcoded; an env var can override it
    if os.environ.get("GOVEASE_RUNTIME_ARN"):
        return os.environ["GOVEASE_RUNTIME_ARN"]
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    for rt in control.list_agent_runtimes()["agentRuntimes"]:
        if "GovEaseAgent" in rt["agentRuntimeName"]:
            return rt["agentRuntimeArn"]
    raise RuntimeError("GovEaseAgent runtime not found. Has the deploy finished?")


@st.cache_resource
def client():
    return boto3.client("bedrock-agentcore", region_name=REGION)


def ask_agent(prompt: str, citizen_id: str, document_key: str | None) -> str:
    payload = {"prompt": prompt, "actor_id": citizen_id}
    if document_key:
        payload["document_key"] = document_key
    response = client().invoke_agent_runtime(
        agentRuntimeArn=runtime_arn(),
        # Same session id across turns so the agent remembers the summary it asked us to confirm
        runtimeSessionId=st.session_state.session_id,
        payload=json.dumps(payload).encode(),
    )
    body = b"".join(response["response"]).decode()
    try:
        return json.loads(body).get("result", body)
    except json.JSONDecodeError:
        return body


st.set_page_config(page_title="GovEase", page_icon="🏛️")
st.title("🏛️ GovEase")
st.caption("From the first question to a submitted application, in one conversation.")

if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())
    st.session_state.messages = []
    st.session_state.signed_in = False


def mock_uae_pass() -> None:
    # Visual mock only: no UAE PASS service is called and nothing is sent anywhere
    st.markdown(
        """
        <div style="max-width:420px;margin:40px auto;padding:32px;border:1px solid #ddd;
                    border-radius:12px;text-align:center;background:#fff">
          <div style="font-size:26px;font-weight:700;color:#1a1a1a">UAE PASS</div>
          <div style="color:#666;margin:6px 0 20px">Mock sign-in for the GovEase demo</div>
          <div style="text-align:left;color:#444;font-size:14px;line-height:1.6">
            GovEase is requesting permission to:<br>
            • read your name and Emirates ID details<br>
            • submit applications on your behalf after you confirm them
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        st.text_input("Emirates ID or mobile number", placeholder="784-XXXX-XXXXXXX-X", key="mock_uae_id")
        if st.button("Sign in with UAE PASS", type="primary", use_container_width=True):
            st.session_state.signed_in = True
            st.rerun()
        st.caption("Demo only. Any input is accepted and nothing is verified or stored.")


if not st.session_state.signed_in:
    mock_uae_pass()
    st.stop()

with st.sidebar:
    st.header("Citizen")
    st.success("Signed in with UAE PASS (mock)")
    citizen_id = st.selectbox("Signed in as", list(CITIZENS))
    st.header("Document")
    document_key = st.selectbox("Attach a sample document", ["(none)"] + SAMPLES)
    document_key = None if document_key == "(none)" else document_key
    st.caption("Mock upload: picks a file already in the kit's documents bucket.")
    if st.button("New conversation"):
        st.session_state.session_id = str(uuid.uuid4())
        st.session_state.messages = []
        st.rerun()
    if st.button("Sign out"):
        st.session_state.signed_in = False
        st.rerun()
    st.divider()
    use_demo = st.button("▶ Run demo request", type="primary")

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

prompt = st.chat_input("Ask about a government service")
if use_demo:
    prompt, document_key = DEMO_PROMPT, "samples/national-id.pdf"

if prompt:
    shown = prompt + (f"\n\n📎 `{document_key}`" if document_key else "")
    st.session_state.messages.append({"role": "user", "content": shown})
    with st.chat_message("user"):
        st.markdown(shown)
    with st.chat_message("assistant"):
        with st.spinner("GovEase is working on it..."):
            try:
                answer = ask_agent(prompt, citizen_id, document_key)
            except Exception as exc:
                answer = f"⚠️ Could not reach the agent: {type(exc).__name__}: {exc}"
        st.markdown(answer)
    st.session_state.messages.append({"role": "assistant", "content": answer})
