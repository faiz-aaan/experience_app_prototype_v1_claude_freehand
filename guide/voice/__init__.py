"""The voice of the app, registered once when this module is first imported."""

from pathlib import Path

import streamlit as st

_here = Path(__file__).parent


def _read(*names: str) -> str:
    return "\n".join((_here / n).read_text(encoding="utf-8") for n in names)


orb = st.components.v2.component("voice_orb", css=_read("orb.css"), js=_read("blob.js", "orb.js"))
