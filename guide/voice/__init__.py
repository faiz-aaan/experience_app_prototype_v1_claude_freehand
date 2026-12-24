"""The voice orb, registered once when this module is first imported."""

from pathlib import Path

import streamlit as st

_here = Path(__file__).parent
orb = st.components.v2.component(
    "voice_orb", **{k: (_here / f"orb.{k}").read_text(encoding="utf-8") for k in ("css", "js")})
