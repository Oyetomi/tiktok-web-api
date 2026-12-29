"""The local web app behind `tiktokrapi app`: creator reports and LIVE, in your browser."""
from __future__ import annotations

from .report import build_report
from .server import AppServer

__all__ = ["AppServer", "build_report"]
