"""Context-window management: size estimates and compaction."""

from terminal_agent.context.compaction import (
    CompactionError,
    CompactionPolicy,
    ContextBudget,
    Summary,
    compacted_history,
    estimate_tokens,
    summarize,
)

__all__ = [
    "CompactionError",
    "CompactionPolicy",
    "ContextBudget",
    "Summary",
    "compacted_history",
    "estimate_tokens",
    "summarize",
]
