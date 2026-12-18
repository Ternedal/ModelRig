"""Re-export of app.strict_literals (#2595); kept so existing imports stay valid."""

from __future__ import annotations

from ..strict_literals import StrictFalse, StrictTrue

__all__ = ["StrictFalse", "StrictTrue"]
