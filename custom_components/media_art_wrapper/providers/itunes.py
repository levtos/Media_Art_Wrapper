"""iTunes Search API provider — music and TV/movie artwork."""
from __future__ import annotations

import re
from typing import Any

from aiohttp import ClientError, ClientResponseError

from .base import ArtworkProvider, ArtworkQuery, ArtworkResult
from .query_builder import music_artists_match, music_text, music_title

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
_JSON_KW = {"content_type": None}
_RE_ARTWORK_SIZE = re.compile(r"/(\d{2,4})x(\d{2,4})bb\.(jpg|png)$", re.IGNORECASE)

_RE_PAREN_FEAT = re.compile(r"\((feat\.|featuring|ft\.|remix|edit|mix).*?\)", re.IGNORECASE)
_RE_BRACKET_FEAT = re.compile(r"\[(feat\.|featuring|ft\.|remix|edit|mix).*?\]", re.IGNORECASE)
_RE_BARE_FEAT = re.compile(r"\s+(?:feat\.|featuring|ft\.)\s+.*$", re.IGNORECASE)
_RE_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_RE_SPACES = re.compile(r"\s+")


def _search_term(s: str) -> str:
    s = s.strip()
    s = _RE_BARE_FEAT.sub("", s)
    s = _RE_PAREN_FEAT.sub("", s)
    s = _RE_BRACKET_FEAT.sub("", s)
    return _RE_SPACES.sub(" ", s).strip()


def _clean_score(s: str) -> str:
    s = s.strip().lower()
    s = _RE_BARE_FEAT.sub("", s)
    s = _RE_PAREN_FEAT.sub("", s)
    s = _RE_BRACKET_FEAT.sub("", s)
    s = _RE_NON_ALNUM.sub(" ", s)
    return _RE_SPACES.sub(" ", s).strip()


def _score_music(query: ArtworkQuery, item: dict[str, Any]) -> int:
    title = music_title(query.title or "")
    original_title = music_title(query.original_title or query.title or "")
    candidate = music_title(str(item.get("trackName") or ""))
    credits = str(item.get("artistName") or "")
    if not title or candidate not in {title, original_title}:
        return 0
    if query.artist and not music_artists_match(query.artist, credits):
        return 0

    score = 20
    if candidate == original_title:
        score += 12
    album = music_text(query.album or "")
    collection = music_text(str(item.get("collectionName") or ""))
    collection_title = collection.removesuffix(" single").removesuffix(" ep")
    if album and album in {collection, collection_title}:
        score += 8
    elif not album and collection_title == title:
        score += 2
    return score


async def _music_image(session, item: dict[str, Any], size: int) -> tuple[str, bytes, str] | None:
    artwork = item.get("artworkUrl100") or item.get("artworkUrl60") or item.get("artworkUrl30")
    if not isinstance(artwork, str) or not artwork.startswith(("http://", "https://")):
        return None
    for url in dict.fromkeys((_upscale(artwork, size), artwork)):
        try:
            async with session.get(url, timeout=5) as response:
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                if content_type.startswith("image/") and (image := await response.read()):
                    return url, image, content_type
        except (ClientError, TimeoutError):
            continue
    return None


def _upscale(url: str, size: int) -> str:
    m = _RE_ARTWORK_SIZE.search(url)
    if not m:
        return url
    return _RE_ARTWORK_SIZE.sub(f"/{size}x{size}bb.{m.group(3)}", url)


async def _search(session, term: str, entity: str = "song", media: str = "music", *, country: str | None = None) -> list[dict[str, Any]]:
    params = {"term": term, "entity": entity, "media": media, "limit": "15"}
    if country:
        params["country"] = country
    async with session.get(ITUNES_SEARCH_URL, params=params, timeout=5) as resp:
        resp.raise_for_status()
        payload = await resp.json(**_JSON_KW)
    results = payload.get("results") if isinstance(payload, dict) else None
    return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []


class ITunesProvider(ArtworkProvider):
    """iTunes Search API — music tracks, TV shows, movies."""

    categories = frozenset({"music", "streaming", "tv", "auto"})

    async def fetch(self, session, query: ArtworkQuery) -> ArtworkResult | None:
        if not (query.artist or query.title):
            return None

        category = query.category
        if category in ("streaming", "tv"):
            return await self._fetch_video(session, query)
        return await self._fetch_music(session, query)

    # ------------------------------------------------------------------
    async def _fetch_music(self, session, query: ArtworkQuery) -> ArtworkResult | None:
        if not query.title:
            return None
        artist = _search_term(query.artist or "")
        title = _search_term(query.title)
        original = (query.original_title or "").strip()
        preferred = (f"{artist} {original or title}").strip()
        base = (f"{artist} {title}").strip()
        storefront = query.country
        searches = [(preferred, storefront), (base, storefront)]
        if storefront and storefront != "US":
            searches.append((base, "US"))

        requested = max(query.artwork_width, query.artwork_height)
        target = min(3000, max(100, requested))
        seen_artwork: set[str] = set()
        last_error: Exception | None = None
        had_response = False
        for term, country in dict.fromkeys(searches):
            try:
                results = await _search(session, term, country=country)
            except ClientResponseError as err:
                if err.status == 429:
                    raise
                last_error = err
                continue
            except (ClientError, TimeoutError, ValueError) as err:
                last_error = err
                continue
            had_response = True
            ranked = sorted(
                ((score, item) for item in results if (score := _score_music(query, item))),
                key=lambda match: match[0],
                reverse=True,
            )
            if ranked and not query.artist:
                top_score = ranked[0][0]
                credits = {
                    music_text(str(item.get("artistName") or ""))
                    for score, item in ranked if score == top_score
                }
                if len(credits) != 1 or "" in credits:
                    continue
                ranked = [(score, item) for score, item in ranked if score == top_score]

            for score, item in ranked:
                artwork = item.get("artworkUrl100") or item.get("artworkUrl60") or item.get("artworkUrl30")
                if not isinstance(artwork, str) or artwork in seen_artwork:
                    continue
                seen_artwork.add(artwork)
                if image := await _music_image(session, item, target):
                    url, payload, content_type = image
                    return ArtworkResult(
                        provider_name="itunes",
                        image_url=url,
                        confidence=1.0 if query.artist and score >= 32 else 0.8,
                        image=payload,
                        content_type=content_type,
                    )
        if last_error and not had_response:
            raise last_error
        if seen_artwork:
            query.record_failure("invalid_artwork_url")
        return None

    # ------------------------------------------------------------------
    async def _fetch_video(self, session, query: ArtworkQuery) -> ArtworkResult | None:
        """Fetch TV/movie artwork (used internally by TVMazeProvider cascade)."""
        term = query.series_title or query.title or ""
        if not term:
            return None

        if query.content_type in {"episode", "tvshow"} or query.category == "tv":
            sections = (("tvSeason", "tvShow"),)
        elif query.content_type == "movie":
            sections = (("movie", "movie"),)
        else:
            sections = (("movie", "movie"), ("tvSeason", "tvShow"))
        results = []
        last_error = None
        for entity, media in sections:
            try:
                results.extend(await _search(session, term, entity=entity, media=media, country=query.country))
            except (ClientError, TimeoutError, ValueError) as err:
                last_error = err
        if not results and last_error is not None:
            raise last_error

        q_clean = _clean_score(term)
        if not q_clean:
            return None

        scored: list[tuple[int, dict[str, Any]]] = []
        for item in results:
            result_name = str(item.get("trackName") or item.get("collectionName") or "")
            r_clean = _clean_score(result_name)
            if not r_clean:
                continue
            if q_clean == r_clean:
                score = 20
            elif q_clean in r_clean or r_clean in q_clean:
                score = 10
            else:
                q_tokens = set(q_clean.split())
                r_tokens = set(r_clean.split())
                overlap = len(q_tokens & r_tokens)
                if not overlap or overlap != min(len(q_tokens), len(r_tokens)):
                    continue
                score = overlap * 3
            scored.append((score, item))

        if not scored:
            return None

        scored.sort(key=lambda t: t[0], reverse=True)
        for score, item in scored:
            artwork = item.get("artworkUrl100") or item.get("artworkUrl60") or item.get("artworkUrl30")
            if not isinstance(artwork, str):
                continue
            requested = int(max(query.artwork_width, query.artwork_height))
            target = 3000 if requested >= 3000 else (2000 if requested >= 2000 else max(100, requested))
            url = re.sub(
                r"/(\d{2,4})x(\d{2,4})bb\.(jpg|png)$",
                f"/{target}x{target}bb.jpg",
                artwork,
                flags=re.IGNORECASE,
            )
            try:
                async with session.get(url, timeout=10) as r:
                    r.raise_for_status()
                    ct = r.headers.get("Content-Type", "image/jpeg")
                    image = await r.read()
                    if image:
                        return ArtworkResult(
                            provider_name="itunes_tv",
                            image_url=url,
                            confidence=min(1.0, score / 20),
                            image=image,
                            content_type=ct,
                        )
            except Exception:
                continue

        return None
