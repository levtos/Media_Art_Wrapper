"""MusicBrainz + Cover Art Archive provider."""
from __future__ import annotations

import re
from typing import Any

from aiohttp import ClientError

from .base import ArtworkProvider, ArtworkQuery, ArtworkResult
from .query_builder import music_artists_match, music_text, music_title

MB_SEARCH_URL = "https://musicbrainz.org/ws/2/recording"
CAA_FRONT_URL = "https://coverartarchive.org/release/{release_id}/front-500"
_JSON_KW = {"content_type": None}
_UA = "media-art-wrapper-ha/3.0 (+https://github.com/Levtos/Media_Art_Wrapper)"

_LUCENE_SPECIAL = re.compile(r'([+!(){}\[\]^"~*?:/\\&|\-])')


def _quoted(value: str) -> str:
    return '"' + _LUCENE_SPECIAL.sub(lambda match: "\\" + match[0], value) + '"'


def _recording_rank(query: ArtworkQuery, recording: dict[str, Any]) -> int:
    candidate = music_title(str(recording.get("title") or ""))
    base = music_title(query.title or "")
    original = music_title(query.original_title or query.title or "")
    if not candidate or candidate not in {base, original}:
        return 0
    credits = " & ".join(
        str(credit.get("name") or (credit.get("artist") or {}).get("name") or "")
        for credit in recording.get("artist-credit") or []
        if isinstance(credit, dict)
    )
    if not music_artists_match(query.artist or "", credits):
        return 0
    return 2 if original == candidate else 1


class MusicBrainzProvider(ArtworkProvider):
    """MusicBrainz recording search + Cover Art Archive image fetch."""

    categories = frozenset({"music", "auto"})

    async def fetch(self, session, query: ArtworkQuery) -> ArtworkResult | None:
        if not query.title or not query.artist:
            return None

        title = _quoted(query.title)
        artist = _quoted(query.artist)
        async with session.get(
            MB_SEARCH_URL,
            params={"query": f"recording:{title} AND artist:{artist}", "fmt": "json", "limit": "10"},
            headers={"User-Agent": _UA},
            timeout=8,
        ) as response:
            response.raise_for_status()
            payload = await response.json(**_JSON_KW)

        recordings = payload.get("recordings") if isinstance(payload, dict) else None
        if not isinstance(recordings, list):
            return None
        releases: dict[str, tuple[int, int]] = {}
        wanted_album = music_text(query.album or "")
        for recording in recordings:
            if not isinstance(recording, dict) or not (rank := _recording_rank(query, recording)):
                continue
            for release in recording.get("releases") or []:
                if not isinstance(release, dict) or not isinstance(release_id := release.get("id"), str):
                    continue
                same_album = int(bool(wanted_album) and wanted_album == music_text(str(release.get("title") or "")))
                releases[release_id] = max((rank, same_album), releases.get(release_id, (0, 0)))

        for release_id in sorted(releases, key=releases.__getitem__, reverse=True)[:3]:
            url = CAA_FRONT_URL.format(release_id=release_id)
            try:
                async with session.get(url, timeout=5) as response:
                    response.raise_for_status()
                    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                    if content_type.startswith("image/") and (image := await response.read()):
                        rank, _ = releases[release_id]
                        return ArtworkResult("musicbrainz", url, 1.0 if rank == 2 else 0.85, image, content_type)
            except (ClientError, TimeoutError) as err:
                if getattr(err, "status", None) == 429:
                    raise
            query.record_failure("invalid_artwork_url")
        return None
