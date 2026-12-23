"""Optional Langfuse tracing for one agent turn: a trace, one generation per model call, and one
span per tool call.

Tracing is on only when both Langfuse keys are set (Settings.tracing_enabled); otherwise every
method here does nothing. A tracing failure is logged and never stops the agent.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _langfuse() -> Any:
    settings = get_settings()
    if not settings.tracing_enabled:
        return None
    from langfuse import Langfuse

    return Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        host=settings.langfuse_host,
    )


class Trace:
    """One agent turn. Built by start_trace; a no-op when tracing is off."""

    def __init__(self, trace: Any = None) -> None:
        self._trace = trace

    def generation(
        self,
        *,
        model: str,
        input: Any,
        output: Any,
        usage: dict[str, int] | None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self._trace is None:
            return
        try:
            self._trace.generation(
                name="claude",
                model=model,
                input=input,
                output=output,
                usage_details=usage,
                metadata=metadata,
            )
        except Exception:
            log.warning("langfuse generation failed", exc_info=True)

    def tool(self, *, name: str, input: Any, output: str, is_error: bool) -> None:
        if self._trace is None:
            return
        try:
            self._trace.span(
                name=f"tool:{name}",
                input=input,
                output=output,
                level="ERROR" if is_error else "DEFAULT",
            )
        except Exception:
            log.warning("langfuse span failed", exc_info=True)

    def end(self, output: str) -> None:
        if self._trace is None:
            return
        try:
            self._trace.update(output=output)
            _langfuse().flush()
        except Exception:
            log.warning("langfuse flush failed", exc_info=True)


def start_trace(question: Any) -> Trace:
    """A new trace for one agent turn, named after the agent."""
    client = _langfuse()
    if client is None:
        return Trace()
    try:
        return Trace(client.trace(name="solar-agent", input=question))
    except Exception:
        log.warning("langfuse trace failed", exc_info=True)
        return Trace()
