"""Public game-artwork resolver for integrations that expose game context.

The Media Art Wrapper owns the gaming provider chain.  Small source
integrations can use this entry point instead of copying provider selection,
title normalization, and cache behaviour into their own code.
"""

from __future__ import annotations

import logging
from typing import Any

from .const import (
    CATEGORY_AUTO,
    CATEGORY_GAMING,
    CONF_CATEGORY,
    CONF_SOURCE_ENTITY_ID,
    DOMAIN,
)
from .providers import get_providers, resolve_cover
from .providers.base import ArtworkQuery

_LOGGER = logging.getLogger(__name__)


def _entry_options(hass: Any, source_entity_id: str | None) -> dict[str, Any]:
    """Return the most relevant MAW options for an external source."""
    config_entries = getattr(hass, "config_entries", None)
    if config_entries is None:
        return {}

    entries = config_entries.async_entries(DOMAIN)
    source_match: list[Any] = []
    gaming_match: list[Any] = []
    for entry in entries:
        data = getattr(entry, "data", {}) or {}
        options = getattr(entry, "options", {}) or {}
        if source_entity_id and data.get(CONF_SOURCE_ENTITY_ID) == source_entity_id:
            source_match.append(entry)
        category = str(options.get(CONF_CATEGORY, data.get(CONF_CATEGORY, CATEGORY_AUTO))).strip().lower()
        if category in {CATEGORY_GAMING, CATEGORY_AUTO}:
            gaming_match.append(entry)

    selected = (source_match or gaming_match or entries[:1])
    if not selected:
        return {}
    return dict(getattr(selected[0], "options", {}) or {})


async def async_resolve_game_artwork(
    hass: Any,
    session: Any,
    title: str | None,
    *,
    source_entity_id: str | None = None,
    artwork_width: int = 1200,
    artwork_height: int = 1800,
) -> str | None:
    """Resolve a game title through the configured MAW gaming providers.

    The returned URL is suitable for Home Assistant's ``media_image_url`` or
    ``entity_picture`` attributes.  Provider failures are handled by the
    common resolution pipeline and return ``None`` when no source succeeds.
    """
    if not isinstance(title, str) or not title.strip():
        return None

    options = _entry_options(hass, source_entity_id)
    query = ArtworkQuery(
        title=title.strip(),
        original_title=title.strip(),
        content_type="game",
        category=CATEGORY_GAMING,
        artwork_width=artwork_width,
        artwork_height=artwork_height,
    )

    try:
        result = await resolve_cover(
            session,
            query,
            get_providers(CATEGORY_GAMING, options),
            options=options,
        )
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Game artwork resolution failed for %r: %s", title, err)
        return None

    if result is None or not result.image_url:
        return None
    _LOGGER.debug("Game artwork resolved by %s for %r", result.provider_name, title)
    return result.image_url


__all__ = ["async_resolve_game_artwork"]
