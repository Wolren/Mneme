"""Resolve runtime data paths outside the installed packages."""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    """Return the runtime data directory, rooted at ./data unless MNEME_DATA_DIR is set."""
    return Path(os.environ.get("MNEME_DATA_DIR") or Path.cwd() / "data").expanduser()
