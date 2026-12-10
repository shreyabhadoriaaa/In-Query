"""Chat UI with quick-reply clarification buttons, result tables and SQL audit view.
Run:  streamlit run ui/streamlit_app.py"""
import os

import pandas as pd
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")
st.set_page_config(page_title="Ask your data", page_icon="💬")
st.title("💬 Ask your data")
st.caption("Natural-language questions over customers, products, orders and payments.")

def create_server_conversation() -> str:
    response = requests.post(f"{API}/conversations", json={}, timeout=10)
    response.raise_for_status()
    return response.json()["id"]


if "sid" not in st.session_state:
    try:
        st.session_state.sid = create_server_conversation()
    except Exception as e:
        st.error(f"Could not create a persistent conversation: {e}")
        st.stop()
    st.session_state.msgs = []
    st.session_state.queued = None

with st.sidebar:
    if st.button("New conversation"):
        try:
            st.session_state.sid = create_server_conversation()
            st.session_state.msgs = []
            st.rerun()
        except Exception as e:
            st.error(f"Could not create a persistent conversation: {e}")
    st.markdown("**Try:**\n- How many customers bought shirts?\n- Show me the best customer from last month.\n"
                "- Which products are performing poorly?")


def send(text: str):
    st.session_state.msgs.append({"role": "user", "content": text})
    try:
        r = requests.post(f"{API}/chat", json={"session_id": st.session_state.sid, "message": text}, timeout=120)
        r.raise_for_status()
        st.session_state.msgs.append({"role": "assistant", "data": r.json()})
    except Exception as e:
        st.session_state.msgs.append({"role": "assistant", "data": {"type": "error", "message": str(e)}})


def render(data: dict):
    st.write(data["message"])
    if data["type"] == "answer":
        if data.get("rows"):
            st.dataframe(pd.DataFrame(data["rows"], columns=data["columns"]), use_container_width=True)
        with st.expander("View SQL"):
            st.code(data["sql"], language="sql")


if st.session_state.queued:
    q, st.session_state.queued = st.session_state.queued, None
    send(q)

last_idx = len(st.session_state.msgs) - 1
for i, m in enumerate(st.session_state.msgs):
    with st.chat_message(m["role"]):
        if m["role"] == "user":
            st.write(m["content"])
        else:
            render(m["data"])
            if i == last_idx and m["data"]["type"] == "clarification":
                cols = st.columns(len(m["data"]["options"]) or 1)
                for c, opt in zip(cols, m["data"]["options"]):
                    if c.button(opt, key=f"opt-{i}-{opt}"):
                        st.session_state.queued = opt
                        st.rerun()

if prompt := st.chat_input("Ask a question about your data…"):
    send(prompt)
    st.rerun()
