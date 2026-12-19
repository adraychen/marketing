import streamlit as st
from backend.meta_accounts import LABELS


def choose(base, mode):
    if mode != "live":
        return ""
    saved = "selected-meta-account:" + base
    selected = st.selectbox("Meta advertising account", list(LABELS), format_func=LABELS.get,
                            index=list(LABELS).index(st.session_state.get(saved, "")),
                            key="meta-account:" + base)
    st.session_state[saved] = selected
    return selected
