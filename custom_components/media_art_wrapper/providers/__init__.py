"""providers/ — artwork provider registry and resolution pipeline.

Public API
----------
get_providers(category, options) -> list[ArtworkProvider]
    Build an ordered list of ArtworkProvider instances for the given category
    and config entry options dict.  Providers whose credentials are missing
    are silently omitted via is_available().

resolve_cover(session, query, providers) -> ArtworkResult | None
    Try each provider in order; return the first successful ArtworkResult.
"""
from __future__ import annotations

import logging
from typing import Any

from ..const import (
    CATEGORY_AUTO,
    CATEGORY_PROVIDERS,
    CONF_AEBN_API_KEY,
    CONF_FANART_API_KEY,
    CONF_IGDB_CLIENT_ID,
    CONF_IGDB_CLIENT_SECRET,
    CONF_PORNDB_API_KEY,
    CONF_STASH_API_KEY,
    CONF_STASH_HOST_REWRITE,
    CONF_STASH_URL,
    CONF_STASHDB_API_KEY,
    CONF_STEAMGRIDDB_API_KEY,
    CONF_TMDB_API_KEY,
    channel_in_epg_list,
)
from ..helpers import artwork_failure, download_image
from .base import ArtworkProvider, ArtworkQuery, ArtworkResult
from .aebn import AEBNProvider
from .battlenet import BattleNetProvider
from .fanart import FanartTvProvider
from .igdb import IGDBProvider
from .itunes import ITunesProvider
from .porndb import PornDBProvider
from .stash import StashProvider
from .stashdb import StashDBProvider
from .musicbrainz import MusicBrainzProvider
from .steamgriddb import SteamGridDBProvider, SteamProvider
from .tmdb import TMDbProvider
from .tvmaze import TVMazeProvider

__all__ = [
    "ArtworkProvider",
    "ArtworkQuery",
    "ArtworkResult",
    "build_provider_instances",
    "get_providers",
    "resolve_cover",
]

_LOGGER = logging.getLogger(__name__)


def build_provider_instances(options: dict[str, Any]) -> dict[str, ArtworkProvider]:
    """Instantiate every known provider keyed by its provider name.

    Used by both ``get_providers`` (category-based selection) and the §2.3
    hierarchy dispatcher (custom per-scenario chains). Providers whose
    credentials are missing are still returned — callers must filter on
    ``is_available()``.

    Includes §6.4 adult provider chain: stash -> stashdb -> porndb -> aebn.
    """
    return {
        "itunes": ITunesProvider(),
        "musicbrainz": MusicBrainzProvider(),
        "tmdb": TMDbProvider(options.get(CONF_TMDB_API_KEY, "")),
        "igdb": IGDBProvider(
            options.get(CONF_IGDB_CLIENT_ID, ""),
            options.get(CONF_IGDB_CLIENT_SECRET, ""),
        ),
        "steamgriddb": SteamGridDBProvider(options.get(CONF_STEAMGRIDDB_API_KEY, "")),
        "battlenet": BattleNetProvider(),
        "steam": SteamProvider(),
        "tvmaze": TVMazeProvider(),
        "fanart": FanartTvProvider(options.get(CONF_FANART_API_KEY, "")),
        "stash": StashProvider(
            options.get(CONF_STASH_URL, ""),
            options.get(CONF_STASH_API_KEY, ""),
            options.get(CONF_STASH_HOST_REWRITE, ""),
        ),
        "stashdb": StashDBProvider(options.get(CONF_STASHDB_API_KEY, "")),
        "porndb": PornDBProvider(options.get(CONF_PORNDB_API_KEY, "")),
        "aebn": AEBNProvider(options.get(CONF_AEBN_API_KEY, "")),
    }


def get_providers(
    category: str,
    options: dict[str, Any],
) -> list[ArtworkProvider]:
    """Return an ordered list of available providers for *category*.

    Providers that require credentials are instantiated with the values from
    *options*; those whose ``is_available()`` returns False are excluded.

    The order follows ``CATEGORY_PROVIDERS[category]``.
    """
    wanted: list[str] = CATEGORY_PROVIDERS.get(category, CATEGORY_PROVIDERS[CATEGORY_AUTO])
    all_instances = build_provider_instances(options)

    result: list[ArtworkProvider] = []
    for name in wanted:
        provider = all_instances.get(name)
        if provider is None:
            _LOGGER.debug("Unknown provider %r skipped", name)
            continue
        if not provider.is_available():
            _LOGGER.debug("Provider %r not available (missing credentials)", name)
            continue
        result.append(provider)

    return result


async def resolve_cover(
    session,
    query: ArtworkQuery,
    providers: list[ArtworkProvider],
    options: dict[str, Any] | None = None,
) -> ArtworkResult | None:
    """Try each provider in order; return the first successful ArtworkResult.

    Providers are tried in the order supplied by *providers*.  If a provider
    raises an unexpected exception it is logged and skipped so that the next
    provider can be tried.

    *options* is the config-entry options dict; passed through so the EPG
    channel-icon shortcut consults the user-configured full-lookup channel
    list (case-insensitive) instead of the hardcoded default.
    """
    opts = options or {}
    # A configured channel icon is the artwork for channels outside the EPG list.
    if query.category == "tv" and query.channel_name and query.channel_icon:
        if not channel_in_epg_list(query.channel_name, opts):
            result = ArtworkResult("channel_icon", query.channel_icon, 0.5)
            if await ensure_image(session, query, result):
                return result

    best: ArtworkResult | None = None
    for provider in providers:
        try:
            result = await provider.fetch(session, query)
        except Exception as err:
            reason = artwork_failure(err)
            query.record_failure(reason)
            _LOGGER.debug("Artwork provider %s failed (%s)", type(provider).__name__, reason)
            continue

        if result is None or (best is not None and result.confidence <= best.confidence):
            continue
        if await ensure_image(session, query, result):
            best = result
            if best.confidence >= 1.0:
                break

    if best is not None:
        _LOGGER.debug("Artwork resolved by %s (confidence=%.2f)", best.provider_name, best.confidence)
    elif not query.failures:
        query.record_failure("no_match")
    return best


async def ensure_image(session, query: ArtworkQuery, result: ArtworkResult) -> bool:
    """Verify URL-only results before returning them ahead of other providers."""
    if result.image and result.content_type.startswith("image/"):
        return True
    if not result.image_url or not result.image_url.startswith(("http://", "https://")):
        query.record_failure("invalid_artwork_url")
        return False

    try:
        result.image, result.content_type = await download_image(session, result.image_url)
    except Exception as err:
        if getattr(err, "status", None) in (400, 403, 404, 410):
            query.record_failure("invalid_artwork_url")
        else:
            query.record_failure(artwork_failure(err))
        return False

    if not result.image:
        query.record_failure("invalid_artwork_url")
    return bool(result.image)
