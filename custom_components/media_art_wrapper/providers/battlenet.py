"""No-key Blizzard game artwork provider."""

from __future__ import annotations

import logging
import re
import time
from typing import NamedTuple

from .base import ArtworkProvider, ArtworkQuery, ArtworkResult

_LOGGER = logging.getLogger(__name__)

_CACHE_TTL = 3600
_RE_OG_IMAGE = re.compile(
    r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']'
    r'|<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
    re.IGNORECASE,
)
_RE_NON_ALNUM = re.compile(r"[^a-z0-9]+")


class _GameEntry(NamedTuple):
    display_name: str
    page_url: str


_BLIZZARD_GAMES: dict[str, _GameEntry] = {
    "overwatch": _GameEntry("Overwatch 2", "https://overwatch.blizzard.com/en-us/"),
    "overwatch 2": _GameEntry("Overwatch 2", "https://overwatch.blizzard.com/en-us/"),
    "hearthstone": _GameEntry("Hearthstone", "https://hearthstone.blizzard.com/en-us/"),
    "world of warcraft": _GameEntry("World of Warcraft", "https://worldofwarcraft.blizzard.com/en-us/"),
    "wow": _GameEntry("World of Warcraft", "https://worldofwarcraft.blizzard.com/en-us/"),
    "world of warcraft classic": _GameEntry("WoW Classic", "https://worldofwarcraft.blizzard.com/en-us/"),
    "wow classic": _GameEntry("WoW Classic", "https://worldofwarcraft.blizzard.com/en-us/"),
    "diablo iv": _GameEntry("Diablo IV", "https://diablo4.blizzard.com/en-us/"),
    "diablo 4": _GameEntry("Diablo IV", "https://diablo4.blizzard.com/en-us/"),
    "diablo immortal": _GameEntry("Diablo Immortal", "https://diabloimmortal.blizzard.com/en-us/"),
    "diablo iii": _GameEntry("Diablo III", "https://diablo3.blizzard.com/en-us/"),
    "diablo 3": _GameEntry("Diablo III", "https://diablo3.blizzard.com/en-us/"),
    "diablo": _GameEntry("Diablo IV", "https://diablo4.blizzard.com/en-us/"),
    "starcraft ii": _GameEntry("StarCraft II", "https://starcraft2.blizzard.com/en-us/"),
    "starcraft 2": _GameEntry("StarCraft II", "https://starcraft2.blizzard.com/en-us/"),
    "starcraft": _GameEntry("StarCraft", "https://starcraft.blizzard.com/en-us/"),
    "heroes of the storm": _GameEntry("Heroes of the Storm", "https://heroesofthestorm.blizzard.com/en-us/"),
    "hots": _GameEntry("Heroes of the Storm", "https://heroesofthestorm.blizzard.com/en-us/"),
    "warcraft iii": _GameEntry("Warcraft III", "https://warcraft3.blizzard.com/en-us/"),
    "warcraft 3": _GameEntry("Warcraft III", "https://warcraft3.blizzard.com/en-us/"),
}
_IMAGE_URL_CACHE: dict[str, tuple[str, float]] = {}


def _normalize(value: str) -> str:
    return _RE_NON_ALNUM.sub(" ", value.casefold()).strip()


def _match_game(title: str | None) -> _GameEntry | None:
    if not title:
        return None
    normalized = _normalize(title)
    exact = _BLIZZARD_GAMES.get(normalized)
    if exact:
        return exact

    matches = [
        (len(key), entry)
        for key, entry in _BLIZZARD_GAMES.items()
        if key in normalized
    ]
    return max(matches, default=(0, None), key=lambda item: item[0])[1]


async def _fetch_og_image(session, page_url: str) -> str | None:
    now = time.monotonic()
    cached = _IMAGE_URL_CACHE.get(page_url)
    if cached and now - cached[1] < _CACHE_TTL:
        return cached[0]

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (compatible; media-art-wrapper-ha/3.2; "
            "+https://github.com/Levtos/Media_Art_Wrapper)"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        async with session.get(page_url, headers=headers, timeout=15, allow_redirects=True) as response:
            if response.status != 200:
                return None
            html = await response.text(encoding="utf-8", errors="ignore")
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Blizzard game page fetch failed for %s: %s", page_url, err)
        return None

    match = _RE_OG_IMAGE.search(html)
    if not match:
        return None
    image_url = (match.group(1) or match.group(2) or "").strip()
    if not image_url or not image_url.startswith(("http://", "https://")):
        return None
    _IMAGE_URL_CACHE[page_url] = (image_url, now)
    return image_url


class BattleNetProvider(ArtworkProvider):
    """Resolve known Blizzard games from their official public game pages."""

    categories = frozenset({"gaming", "auto"})

    async def fetch(self, session, query: ArtworkQuery) -> ArtworkResult | None:
        entry = _match_game(query.title)
        if entry is None:
            return None

        image_url = await _fetch_og_image(session, entry.page_url)
        if not image_url:
            return None

        try:
            async with session.get(image_url, timeout=15) as response:
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "image/jpeg")
                image = await response.read()
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Blizzard artwork download failed for %r: %s", entry.display_name, err)
            return None
        if not image:
            return None

        return ArtworkResult(
            provider_name="battlenet",
            image_url=image_url,
            confidence=0.95,
            image=image,
            content_type=content_type,
        )
