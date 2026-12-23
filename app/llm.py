"""Claude API client factory.

Credentials, in the SDK's own order: ANTHROPIC_API_KEY (from .env through Settings, or from the
environment), ANTHROPIC_AUTH_TOKEN, then the profile written by `ant auth login`. Nothing is
read here beyond passing the .env key on, because pydantic-settings does not export .env values
to the environment.
"""

from __future__ import annotations

from functools import lru_cache

import anthropic

from app.config import get_settings


@lru_cache(maxsize=1)
def get_claude_client() -> anthropic.Anthropic:
    settings = get_settings()
    key = settings.anthropic_api_key
    if key is not None and key.get_secret_value():
        return anthropic.Anthropic(api_key=key.get_secret_value())
    return anthropic.Anthropic()
