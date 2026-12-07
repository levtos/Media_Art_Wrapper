"""Category-specific query construction."""
from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import urlsplit

from .base import ArtworkQuery

_RE_CLEAN = re.compile(
    r"""
       \s*
       (
           \([^)]*(?:Remix|Edit|Mix)[^)]*\) |
           \[[^\]]*(?:Remix|Edit|Mix)[^\]]*\] |
           -\s*.*(?:Remix|Edit|Mix).* |
           \(?\s*\d+[_:]\d+\s*\)?
       )
    """,
    re.I | re.X,
)
_RE_SPACES = re.compile(r"\s{2,}")
_BAD = {"", "none", "null", "unknown", "n/a", "-"}

_RE_PLATFORM_SUFFIX = re.compile(
    r"\s*[-–|]\s*(?:PS\s*[2345]|PlayStation\s*[2345]?|Xbox(?:\s*One|\s*Series\s*[XS])?|"
    r"PC|Nintendo\s*Switch|Switch|Steam|Epic)\s*$",
    re.IGNORECASE,
)
_RE_CHANNEL_SUFFIX = re.compile(r"\s+\b(hd|sd|uhd|4k|hbbtv)\b.*$", re.IGNORECASE)

TIMESTAMP_PATTERN = re.compile(r"^\d{2}\.\d{2}\.\d{4}(\s+\d{2}:\d{2})?\.?$")
UMLAUT_CANDIDATES = [
    ("a", "ä"), ("o", "ö"), ("u", "ü"),
    ("A", "Ä"), ("O", "Ö"), ("U", "Ü"),
    ("ss", "ß"),
]

# ---------------------------------------------------------------------------
# EPG encoding helpers
# ---------------------------------------------------------------------------

EPG_TITLE_CORRECTIONS: dict[str, str] = {
    # ZDF
    "Die Kuchenschlacht":                        "Die Küchenschlacht",
    "Bares fur Rares":                           "Bares für Rares",
    "Volle Kanne - Service taglich":             "Volle Kanne - Service täglich",
    "Notruf Hafenkante":                         "Notruf Hafenkante",
    "Die Rosenheim-Cops":                        "Die Rosenheim-Cops",
    "SOKO Donau":                                "SOKO Donau",
    "SOKO Stuttgart":                            "SOKO Stuttgart",
    "SOKO Leipzig":                              "SOKO Leipzig",
    "SOKO Wismar":                               "SOKO Wismar",
    "heute-show":                                "heute-show",
    "ZDF Magazin Royale":                        "ZDF Magazin Royale",
    "Bettys Diagnose":                           "Bettys Diagnose",
    # ARD
    "Die Pfefferkorner":                         "Die Pfefferkörner",
    "Wer weiss denn sowas?":                     "Wer weiß denn sowas?",
    "Wer weiSS denn sowas?":                     "Wer weiß denn sowas?",
    "GroSSstadtrevier":                          "Großstadtrevier",
    "Grossstadtrevier":                          "Großstadtrevier",
    "WaPo Berlin":                               "WaPo Berlin",
    "Praxis mit Meerblick":                      "Praxis mit Meerblick",
    "Morden im Norden":                          "Morden im Norden",
    # WDR
    "Lokalzeit aus Koln":                        "Lokalzeit aus Köln",
    "Lokalzeit aus Dusseldorf":                  "Lokalzeit aus Düsseldorf",
    "Lokalzeit Sudwestfalen":                    "Lokalzeit Südwestfalen",
    "Lokalzeit Munsterland":                     "Lokalzeit Münsterland",
    "Kolner Treff":                              "Kölner Treff",
    "Das Waisenhaus fur wilde Tiere":            "Das Waisenhaus für wilde Tiere",
    "Giraffe, Erdmannchen und Co.":              "Giraffe, Erdmännchen & Co.",
    "Giraffe, Erdmannchen and Co.":              "Giraffe, Erdmännchen & Co.",
    "Feuer und Flamme":                          "Feuer und Flamme",
    "Feuer and Flamme":                          "Feuer und Flamme",
    "Gefragt - Gejagt":                          "Gefragt – Gejagt",
    # Gemeinsam ÖR
    "Report Munchen":                            "Report München",
    "Report Mainz":                              "Report Mainz",
}

_RE_SS_BETWEEN = re.compile(r'([a-zA-Z])SS([a-zA-Z])')
_RE_SS_END = re.compile(r'([a-zA-Z])SS\b')


def fix_epg_encoding(title: str) -> str:
    """Fix common EPG encoding artifacts: SS→ß and English 'and'→'und'."""
    result = _RE_SS_BETWEEN.sub(lambda m: m.group(1) + "ß" + m.group(2), title)
    result = _RE_SS_END.sub(lambda m: m.group(1) + "ß", result)
    result = re.sub(r'\band\b', 'und', result)
    return result


def is_timestamp(value: str) -> bool:
    return bool(TIMESTAMP_PATTERN.match(value.strip()))


def umlaut_expand(title: str) -> list[str]:
    variants = [title]
    for ascii_char, umlaut in UMLAUT_CANDIDATES:
        if ascii_char in title:
            variant = title.replace(ascii_char, umlaut, 1)
            if variant not in variants:
                variants.append(variant)
    return variants[:4]


def _raw(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    s = _RE_SPACES.sub(" ", value).strip()
    return s if s.lower() not in _BAD else None


def _clean(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    s = _RE_SPACES.sub(" ", _RE_CLEAN.sub("", value)).strip()
    return s if s.lower() not in _BAD else None


def _strip_platform(title: str) -> str:
    return _RE_PLATFORM_SUFFIX.sub("", title).strip()


def _strip_channel(name: str) -> str:
    return _RE_CHANNEL_SUFFIX.sub("", name).strip()


_ARTIST_SEPARATOR = re.compile(r"\s+(?:&|and|feat\.?|featuring|ft\.?|with|×|x)\s+|,\s*", re.I)
_FEATURE_SUFFIX = re.compile(r"\s*[\[(]?(?:feat\.|featuring|ft\.)\s+.*$", re.I)


def music_text(value: str) -> str:
    """Compare names across accent, case and punctuation differences."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(
        "".join(
            char if char.isalnum() else " "
            for char in decomposed
            if not unicodedata.combining(char)
        ).split()
    )


def music_title(value: str) -> str:
    """Normalize a track title while keeping meaningful version information."""
    return music_text(_FEATURE_SUFFIX.sub("", value))


# Music Assistant and similar sources address stations as ``<provider>://radio/<id>``.
_RE_RADIO_CONTENT_ID = re.compile(r"^[\w.+-]+://radio/", re.I)
# Station directories whose images are station logos, never song covers.
_RADIO_IMAGE_HOSTS = (
    "tunein.com", "radiotime.com", "radio-browser.info", "radio-assets.com",
    "radio.net", "radio.de", "laut.fm",
)
_RE_DOMAIN_LIKE = re.compile(r"^[^\s/]+\.(?:de|fm|com|net|org|radio|at|ch|eu|uk|io)$", re.I)
# ICY metadata decorations that are not part of the recording title.
_RE_RADIO_DECORATION = re.compile(
    r"\s*[\[(][^\])]*\b(?:radio|edit|remaster(?:ed)?|version|mono|stereo|single|album|explicit|clean)\b[^\])]*[\])]"
    r"|\s+[-–]\s+(?:\d{4}\s+)?(?:remaster(?:ed)?|radio edit|single version|album version|mono|stereo)\b.*$",
    re.I,
)
_RE_ICY_SPLIT = re.compile(r"\s+[-–]\s+")


def is_radio_source(state_attrs: dict[str, Any]) -> bool:
    """Recognize radio streams independent of a specific station or provider."""
    content_id = state_attrs.get("media_content_id")
    if isinstance(content_id, str) and _RE_RADIO_CONTENT_ID.match(content_id.strip()):
        return True
    if str(state_attrs.get("media_content_type") or "").strip().lower() == "radio":
        return True
    for key in ("entity_picture", "media_image_url"):
        url = state_attrs.get(key)
        host = urlsplit(url).hostname if isinstance(url, str) else None
        if host and any(host == domain or host.endswith("." + domain) for domain in _RADIO_IMAGE_HOSTS):
            return True
    album = _raw(state_attrs.get("media_album_name"))
    return bool(album and ("://" in album or _RE_DOMAIN_LIKE.match(album)))


def radio_title(value: str | None) -> str | None:
    """Remove ICY decorations such as "(Radio Edit)" or "- Remastered 2011"."""
    if not value:
        return value
    cleaned = _RE_SPACES.sub(" ", _RE_RADIO_DECORATION.sub("", value)).strip()
    return cleaned or value


def radio_artist_variants(artist: str | None) -> list[str | None]:
    """Return the full artist credit first and the main artist second."""
    if not artist:
        return [artist]
    main = _FEATURE_SUFFIX.sub("", artist)
    main = _ARTIST_SEPARATOR.split(main, maxsplit=1)[0].strip()
    return list(dict.fromkeys(part for part in (artist, main) if part))


def music_artists_match(artist: str, credits: str) -> bool:
    """Require the source artist or all source collaborators in the result."""
    if not artist or not credits:
        return False
    if music_text(artist) == music_text(credits):
        return True
    expected = {music_text(part) for part in _ARTIST_SEPARATOR.split(artist)} - {""}
    actual = {music_text(part) for part in _ARTIST_SEPARATOR.split(credits)} - {""}
    return bool(expected) and expected <= actual


def build_query(
    state_attrs: dict[str, Any],
    category: str,
    artwork_width: int = 600,
    artwork_height: int = 600,
    epg_full_lookup_channels: set[str] | None = None,
) -> ArtworkQuery:
    raw_title = _raw(state_attrs.get("media_title"))
    clean_title = _clean(state_attrs.get("media_title"))
    artist = _raw(state_attrs.get("media_artist"))
    album = _raw(state_attrs.get("media_album_name"))
    content_type = state_attrs.get("media_content_type")
    app_name = _raw(state_attrs.get("app_name"))
    series_title = _clean(state_attrs.get("media_series_title"))
    sub_title = _clean(state_attrs.get("media_subtitle"))

    title = clean_title
    original = raw_title if (raw_title and raw_title != clean_title) else None
    title_candidates: list[str] = []
    subtitle_hint = ""
    is_radio = category == "music" and is_radio_source(state_attrs)

    if is_radio:
        # The album of a stream is the station name and must not narrow the lookup.
        album = None
        # ICY streams often send "Artist - Title" as the title without an artist.
        if not artist and raw_title and len(parts := _RE_ICY_SPLIT.split(radio_title(raw_title), maxsplit=1)) == 2:
            artist = _raw(parts[0])
            raw_title = _raw(parts[1])
            clean_title = _clean(parts[1])
        title = radio_title(clean_title)
        original = raw_title if (raw_title and raw_title != title) else None
    elif category == "streaming":
        artist = None
        if content_type == "episode" and series_title and not title:
            title = series_title
    elif category == "gaming":
        artist = None
        if title:
            title = _strip_platform(title)
        if original:
            original = _strip_platform(original)
    elif category == "tv":
        if not title and app_name:
            title = app_name
        if title:
            # Apply EPG encoding fixes before stripping channel suffix
            title = fix_epg_encoding(title)
            title = EPG_TITLE_CORRECTIONS.get(title, title)
            title = _strip_channel(title)
            title_candidates = umlaut_expand(title)
            # Also include the pre-correction raw title as a fallback candidate
            raw_stripped = _strip_channel(fix_epg_encoding(raw_title or title))
            if raw_stripped and raw_stripped not in title_candidates:
                title_candidates.append(raw_stripped)
        if sub_title and not is_timestamp(sub_title):
            sub_title = fix_epg_encoding(sub_title)
            subtitle_hint = sub_title

    return ArtworkQuery(
        title=title,
        original_title=original,
        artist=artist,
        album=album,
        content_type=content_type,
        app_name=app_name,
        category=category,
        artwork_width=artwork_width,
        artwork_height=artwork_height,
        series_title=series_title,
        title_candidates=title_candidates,
        subtitle_hint=subtitle_hint,
        channel_name=app_name or "",
        channel_icon=str(state_attrs.get("channel_icon") or ""),
        epg_full_lookup_channels=epg_full_lookup_channels or set(),
        is_radio=is_radio,
    )
