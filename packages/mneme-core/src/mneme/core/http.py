"""User-Agent strings for public pharmacology APIs."""

from __future__ import annotations

import os


def user_agent() -> str:
    """Build a contactable User-Agent from MNEME_CONTACT when the operator sets it."""
    contact = os.environ.get("MNEME_CONTACT", "").strip()
    return f"MNEME/1.0 ({contact})" if contact else "MNEME/1.0"
