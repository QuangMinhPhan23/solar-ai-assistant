"""Tool registry: name -> ToolSpec for every tool the agent can call.

Kept out of app/tools/__init__.py so importing one tool never imports all of them."""

from __future__ import annotations

from app.retrieval.hybrid_search import TOOL as SEARCH_DOCUMENTS
from app.tools.common import ToolSpec
from app.tools.data_quality import TOOL as DATA_QUALITY
from app.tools.energy import TOOL as ENERGY
from app.tools.general_stats import TOOL as GENERAL_STATS
from app.tools.performance_ratio import TOOL as PERFORMANCE_RATIO
from app.tools.specific_yield import TOOL as SPECIFIC_YIELD

TOOLS: dict[str, ToolSpec] = {
    tool.name: tool
    for tool in (
        ENERGY,
        SPECIFIC_YIELD,
        PERFORMANCE_RATIO,
        GENERAL_STATS,
        DATA_QUALITY,
        SEARCH_DOCUMENTS,
    )
}
