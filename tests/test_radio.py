from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import State

from custom_components import media_art_wrapper as integration
from custom_components.media_art_wrapper.providers import ArtworkResult
from custom_components.media_art_wrapper.providers.query_builder import (
    build_query,
    is_radio_source,
    radio_artist_variants,
    radio_title,
)
from custom_components.media_art_wrapper.sensor import MediaCoverArtStatusSensor
from test_maintenance import SOURCE, Response, make_entry, run, setup_coordinator

LOGO = "https://cdn-profiles.tunein.com/s000001/images/logoq.png"
COVER = "https://covers.example.test/100x100bb.jpg"
LOGO_BYTES = b"station logo"
COVER_BYTES = b"song cover"
RADIO = {
    "media_content_id": "library://radio/5",
    "media_content_type": "music",
    "media_title": "Rainy Example Song",
    "media_artist": "First Singer & Second Singer",
    "media_album_name": "Example FM",
    "entity_picture": LOGO,
}


def radio_session(itunes_items, *, mb_payload=None):
    """Fake iTunes/MusicBrainz/station endpoints and record every request."""
    calls = []

    def respond(url, **kwargs):
        calls.append((url, kwargs.get("params")))
        if url == LOGO:
            return Response(image=LOGO_BYTES, content_type="image/png")
        if url.startswith("https://itunes.apple.com/search"):
            term = kwargs["params"]["term"]
            return Response(payload={"results": [i for i in itunes_items if i["artistName"] in term]})
        if url.startswith("https://musicbrainz.org"):
            return Response(payload=mb_payload or {"recordings": []})
        if url.startswith("https://covers.example.test/"):
            return Response(image=COVER_BYTES)
        raise AssertionError(f"unexpected request {url}")

    return SimpleNamespace(get=Mock(side_effect=respond)), calls


def song(artist):
    return {"trackName": "Rainy Example Song", "artistName": artist, "artworkUrl100": COVER}


def terms(calls):
    return [params["term"] for url, params in calls if url.startswith("https://itunes.apple.com")]


def test_radio_station_logo_is_not_used_as_song_cover(tmp_path, monkeypatch):
    async def scenario():
        session, calls = radio_session([song("First Singer & Second Singer")])
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, session)
        coordinator._set_track_from_state(State(SOURCE, "playing", RADIO))
        result = await coordinator._async_update_data()

        assert result.provider == "itunes"
        assert result.image == COVER_BYTES
        assert result.fallback is None
        assert result.album is None
        assert "example fm" not in result.track_key
        assert all("Example FM" not in term for term in terms(calls))
        assert LOGO not in [url for url, _ in calls]

    run(scenario())


def test_radio_with_several_artists_retries_main_artist(tmp_path, monkeypatch):
    async def scenario():
        session, calls = radio_session([song("First Singer")])
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, session)
        coordinator._set_track_from_state(State(SOURCE, "playing", RADIO))
        result = await coordinator._async_update_data()

        assert result.provider == "itunes"
        assert result.image == COVER_BYTES
        assert terms(calls)[0] == "First Singer & Second Singer Rainy Example Song"
        assert terms(calls)[-1] == "First Singer Rainy Example Song"
        assert result.artist == "First Singer & Second Singer"

    run(scenario())


def test_radio_without_match_shows_station_logo_with_reason(tmp_path, monkeypatch):
    async def scenario():
        clock = Mock(return_value=0)
        monkeypatch.setattr(integration, "monotonic", clock)
        call_later = Mock(return_value=Mock())
        monkeypatch.setattr(integration, "async_call_later", call_later)
        session, calls = radio_session([])
        entry = make_entry()
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, session, entry)
        coordinator._set_track_from_state(State(SOURCE, "playing", RADIO))
        coordinator.data = await coordinator._async_update_data()

        data = coordinator.data
        assert data.image == LOGO_BYTES
        assert data.provider == "station_logo"
        assert data.fallback == "station_logo"
        assert data.artwork_diagnostics == ("no_match", "radio_station_logo")
        status = MediaCoverArtStatusSensor(coordinator, entry)
        assert status.native_value == "not_found"
        assert status.extra_state_attributes["fallback"] == "station_logo"
        assert status.extra_state_attributes["artwork_diagnostics"] == ["no_match", "radio_station_logo"]

        # Short negative cache: no new lookup before expiry, one timed retry per track.
        call_later.assert_called_once()
        assert call_later.call_args.args[1] == integration._RADIO_RETRY_DELAY
        lookups = len(calls)
        cached = await coordinator._async_update_data()
        assert "negative_cache_hit" in cached.artwork_diagnostics
        assert len(calls) == lookups

        clock.return_value = integration._AUDIO_NEGATIVE_CACHE_AGE + 1
        assert (await coordinator._async_update_data()).fallback == "station_logo"
        assert len(calls) > lookups
        call_later.assert_called_once()

        # The next title is looked up immediately.
        lookups = len(calls)
        coordinator._set_track_from_state(State(SOURCE, "playing", {**RADIO, "media_title": "Next Example"}))
        await coordinator._async_update_data()
        assert len(calls) > lookups
        assert call_later.call_count == 2

    run(scenario())


def test_radio_retry_timer_refreshes_and_is_cancelled_on_stop(tmp_path, monkeypatch):
    async def scenario():
        unsub = Mock()
        monkeypatch.setattr(integration, "async_call_later", Mock(return_value=unsub))
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, SimpleNamespace())
        coordinator._schedule_refresh = Mock()
        coordinator._schedule_radio_retry("artist|title|")
        coordinator._radio_retry(None)
        coordinator._schedule_refresh.assert_called_once()

        coordinator._schedule_radio_retry("artist|other|")
        await coordinator.async_stop()
        unsub.assert_called_once()

    run(scenario())


def test_radio_provider_error_is_not_cached(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setattr(integration, "async_call_later", Mock(return_value=Mock()))
        calls = []

        async def resolve(**kwargs):
            calls.append(kwargs["query"].artist)
            kwargs["query"].record_failure("provider_unreachable")
            return None

        monkeypatch.setattr(integration, "resolve_hierarchy", resolve)
        session, _ = radio_session([])
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, session)
        coordinator._set_track_from_state(State(SOURCE, "playing", RADIO))
        first = await coordinator._async_update_data()
        assert first.fallback == "station_logo"
        assert "provider_unreachable" in first.artwork_diagnostics
        await coordinator._async_update_data()
        assert calls == ["First Singer & Second Singer", "First Singer"] * 2
        assert not coordinator._audio_cache

    run(scenario())


def test_normal_source_keeps_native_cover(tmp_path, monkeypatch):
    async def scenario():
        spy = AsyncMock(return_value=ArtworkResult("mocked", None, image=b"unused"))
        monkeypatch.setattr(integration, "resolve_hierarchy", spy)
        native = "https://images.example.test/album.jpg"
        session = SimpleNamespace(get=Mock(return_value=Response(image=COVER_BYTES)))
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, session)
        coordinator._set_track_from_state(State(SOURCE, "playing", {
            "media_content_id": "library://track/12", "media_content_type": "music",
            "media_title": "Album Song", "media_artist": "Band", "media_album_name": "Real Album",
            "entity_picture": native,
        }))
        result = await coordinator._async_update_data()

        assert result.provider == "native"
        assert result.artwork_url == native
        assert result.album == "Real Album"
        assert result.fallback is None
        spy.assert_not_called()

    run(scenario())


def test_radio_without_artist_skips_lookup(tmp_path, monkeypatch):
    async def scenario():
        monkeypatch.setattr(integration, "async_call_later", Mock(return_value=Mock()))
        spy = AsyncMock()
        monkeypatch.setattr(integration, "resolve_hierarchy", spy)
        session, _ = radio_session([])
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, session)
        coordinator._set_track_from_state(State(SOURCE, "playing", {
            **RADIO, "media_artist": None, "media_title": "Example FM Jingle",
        }))
        result = await coordinator._async_update_data()

        assert result.fallback == "station_logo"
        assert result.artwork_diagnostics == ("missing_metadata", "radio_station_logo")
        spy.assert_not_called()

    run(scenario())


@pytest.mark.parametrize("attrs", [
    {"media_content_id": "library://radio/5"},
    {"media_content_id": "tunein://radio/s1234"},
    {"media_content_type": "radio"},
    {"entity_picture": LOGO},
    {"media_image_url": "https://cdn-radiotime-logos.tunein.com/s1q.png"},
    {"media_album_name": "example.fm"},
    {"media_album_name": "https://stream.example.test/live"},
])
def test_radio_detection(attrs):
    assert is_radio_source(attrs)


@pytest.mark.parametrize("attrs", [
    {"media_content_id": "library://track/5", "media_album_name": "Example FM"},
    {"entity_picture": "https://images.example.test/radio.jpg"},
    {"media_album_name": "Greatest Hits"},
    {},
])
def test_non_radio_detection(attrs):
    assert not is_radio_source(attrs)


@pytest.mark.parametrize(("raw", "expected"), [
    ("Example Song (Radio Edit)", "Example Song"),
    ("Example Song [Remastered 2011]", "Example Song"),
    ("Example Song - 2011 Remaster", "Example Song"),
    ("Example Song (Single Version)", "Example Song"),
    ("Example Song (Live at Home)", "Example Song (Live at Home)"),
])
def test_radio_title_cleanup(raw, expected):
    assert radio_title(raw) == expected


@pytest.mark.parametrize(("artist", "expected"), [
    ("First Singer & Second Singer", ["First Singer & Second Singer", "First Singer"]),
    ("Producer feat. Vocalist", ["Producer feat. Vocalist", "Producer"]),
    ("Solo Artist", ["Solo Artist"]),
    (None, [None]),
])
def test_radio_artist_variants(artist, expected):
    assert radio_artist_variants(artist) == expected


def test_icy_title_without_artist_is_split_and_album_dropped():
    query = build_query({
        **RADIO, "media_artist": None, "media_title": "Some Band - Example Song (Radio Edit)",
    }, "music")
    assert query.is_radio
    assert query.artist == "Some Band"
    assert query.title == "Example Song"
    assert query.original_title is None
    assert query.album is None

    regular = build_query({"media_title": "Song", "media_artist": "Band", "media_album_name": "Album"}, "music")
    assert not regular.is_radio
    assert regular.album == "Album"
