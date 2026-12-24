"""What the guide puts on the screen: lists to choose from, style cards, routes and notes."""

from pathlib import Path

import streamlit as st

_here = Path(__file__).parent
board = st.components.v2.component(
    "board", **{k: (_here / f"board.{k}").read_text(encoding="utf-8") for k in ("css", "js")})
