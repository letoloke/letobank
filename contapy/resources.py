"""Locate bundled assets in source checkouts and frozen builds."""

from __future__ import annotations

import sys
from pathlib import Path


def asset_dir() -> Path:
    """The ``contapy/assets`` directory, including inside PyInstaller builds."""
    frozen_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and frozen_root:
        return Path(frozen_root) / "contapy" / "assets"
    return Path(__file__).resolve().parent / "assets"


def docs_path() -> Path:
    """Path to the bundled README used by the in-app knowledge base."""
    frozen_root = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and frozen_root:
        for candidate in (
            Path(frozen_root) / "README.md",
            Path(frozen_root) / "contapy" / "assets" / "README.md",
        ):
            if candidate.exists():
                return candidate
    source = Path(__file__).resolve().parents[1] / "README.md"
    if source.exists():
        return source
    return asset_dir() / "README.md"
