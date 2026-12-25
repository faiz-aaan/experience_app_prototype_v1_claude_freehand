"""The small card that shows what has been spent, and how much is left."""

from pathlib import Path

import streamlit as st

_here = Path(__file__).parent
meter = st.components.v2.component(
    "meter", **{k: (_here / f"meter.{k}").read_text(encoding="utf-8") for k in ("css", "js")})
