"""AMI's read-only tools. Importing this package registers every tool in ``REGISTRY``."""

from __future__ import annotations

from ami_assistant.tools import app_help, draft, draft_board, fantasy, stats, strategy, strategy_research, value  # noqa: F401  (registration)
from ami_assistant.tools.registry import REGISTRY, ToolResult, ToolSpec

__all__ = ["REGISTRY", "ToolResult", "ToolSpec"]
