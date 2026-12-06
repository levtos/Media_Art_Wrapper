from __future__ import annotations

import asyncio
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import ClientConnectionError
from homeassistant.core import HomeAssistant, State

from custom_components import media_art_wrapper as integration
from custom_components.media_art_wrapper.camera import MediaCoverArtCamera
from custom_components.media_art_wrapper.config_flow import (
    MediaCoverArtConfigFlow,
    MediaCoverArtOptionsFlow,
)
from custom_components.media_art_wrapper.const import DOMAIN
from custom_components.media_art_wrapper.game_artwork import async_resolve_game_artwork
from custom_components.media_art_wrapper.image import MediaCoverArtImage
from custom_components.media_art_wrapper.media_player import (
    CombinedMediaPlayer,
    MediaCoverArtUniversalPlayer,
)
from custom_components.media_art_wrapper.providers import ArtworkQuery, ArtworkResult, resolve_cover
from custom_components.media_art_wrapper.providers.itunes import ITunesProvider
from custom_components.media_art_wrapper.providers.musicbrainz import MusicBrainzProvider
from custom_components.media_art_wrapper.sensor import MediaCoverArtStatusSensor

SOURCE = "media_player.test_source"
VALID_IMAGE = b"cover bytes"


class Response:
    def __init__(self, *, payload=None, image=VALID_IMAGE, content_type="image/jpeg", failing=False):
        self.payload = payload
        self.image = image
        self.headers = {"Content-Type": content_type}
        self.status = 503 if failing else 200
        self.failing = failing

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def raise_for_status(self):
        if self.failing:
            raise ClientConnectionError("test connection failed")

    async def json(self, **_):
        return self.payload

    async def read(self):
        return self.image


def run(coroutine):
    return asyncio.run(coroutine)


def make_entry(data=None, options=None, version=7):
    return SimpleNamespace(
        data=MappingProxyType({"source_entity_id": SOURCE, **(data or {})}),
        options=MappingProxyType(options or {}),
        entry_id="test_entry",
        version=version,
        title="Test wrapper",
        add_update_listener=Mock(),
        async_on_unload=Mock(),
    )


def setup_coordinator(tmp_path, monkeypatch, session, entry=None):
    hass = HomeAssistant(str(tmp_path))
    monkeypatch.setattr(integration.aiohttp_client, "async_get_clientsession", lambda _: session)
    return hass, integration.CoverCoordinator(hass, entry or make_entry())


def test_minimal_config_flow(tmp_path):
    async def scenario():
        flow = MediaCoverArtConfigFlow()
        flow.hass = HomeAssistant(str(tmp_path))
        flow.hass.states.async_set(SOURCE, "playing", {"friendly_name": "Test"})
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_configured = Mock()

        form = await flow.async_step_user({"source_entity_id": SOURCE, "display_name": "Test"})
        assert form["step_id"] == "artwork"
        fields = {field.schema: field for field in form["data_schema"].schema}
        assert type(fields["ratio"]).__name__ == "Required"
        assert type(fields["fallback_mode"]).__name__ == "Optional"
        assert "epg_sensor" not in fields
        assert "maw_sensor_discord_game" not in fields

        result = await flow.async_step_artwork(form["data_schema"]({"ratio": "1:1_2000"}))
        assert result["data"] == {"source_entity_id": SOURCE}
        assert result["options"]["category"] == "auto"
        assert "fallback_mode" not in result["options"]

    run(scenario())


def test_options_keep_hidden_remove_cleared_and_save_stash(tmp_path, monkeypatch):
    async def scenario():
        entry = make_entry(
            data={"epg_sensor": "sensor.old_epg"},
            options={"maw_sensor_tv_input": "sensor.tv", "stash_url": "http://example.test", "custom_option": 7},
        )
        flow = MediaCoverArtOptionsFlow(entry)
        flow.hass = HomeAssistant(str(tmp_path))
        monkeypatch.setattr("custom_components.media_art_wrapper.config_flow._maw_wrapper_entities", AsyncMock(return_value=[]))
        monkeypatch.setattr("custom_components.media_art_wrapper.config_flow._map_control_target_by_wrapper", lambda _: {})

        form = await flow.async_step_init({"category": "auto"})
        advanced = await flow.async_step_artwork(form["data_schema"]({"ratio": "1:1_2000", "artwork_advanced": True}))
        epg = next(field for field in advanced["data_schema"].schema if field.schema == "epg_sensor")
        assert epg.description["suggested_value"] == "sensor.old_epg"
        assert not callable(epg.default)

        combined = await flow.async_step_artwork(advanced["data_schema"]({
            "ratio": "1:1_2000",
            "artwork_advanced": True,
            "stash_url": "http://stash.example.test",
            "stash_host_rewrite": "stash.example.test",
            "maw_sensor_tv_input": "sensor.tv",
        }))
        assert combined["step_id"] == "combined"
        stored = (await flow.async_step_combined({}))["data"]
        assert stored["epg_sensor"] is None
        assert stored["maw_sensor_tv_input"] == "sensor.tv"
        assert stored["stash_url"] == "http://stash.example.test"
        assert stored["stash_host_rewrite"] == "stash.example.test"
        assert stored["custom_option"] == 7
        assert "artwork_advanced" not in stored

        untouched = MediaCoverArtOptionsFlow(entry)
        untouched.hass = flow.hass
        form = await untouched.async_step_init({"category": "music"})
        await untouched.async_step_artwork(form["data_schema"]({"ratio": "1:1_2000"}))
        stored = (await untouched.async_step_combined({}))["data"]
        assert stored["epg_sensor"] == "sensor.old_epg"
        assert stored["stash_url"] == "http://example.test"

    run(scenario())


def test_custom_fallback_requires_valid_url_only_when_selected():
    async def scenario():
        flow = MediaCoverArtConfigFlow()
        flow._step1 = {"source_entity_id": SOURCE, "category": "auto"}
        first = await flow.async_step_artwork({"ratio": "1:1_2000", "fallback_mode": "custom_url"})
        assert first["step_id"] == "artwork"
        form = await flow.async_step_artwork({"ratio": "1:1_2000", "fallback_mode": "custom_url"})
        assert form["errors"] == {"fallback_custom_url": "invalid_fallback_url"}
        result = await flow.async_step_artwork({
            "ratio": "1:1_2000", "fallback_mode": "custom_url", "fallback_custom_url": "https://example.test/image.png"
        })
        assert result["options"]["fallback_custom_url"] == "https://example.test/image.png"

    run(scenario())


def test_migration_preserves_explicit_legacy_values(tmp_path):
    async def scenario():
        hass = HomeAssistant(str(tmp_path))
        hass.config_entries = SimpleNamespace(async_update_entry=Mock())
        entry = make_entry(
            data={"epg_sensor": "sensor.old", "category": "music", "artwork_size": 1024},
            options={"maw_sensor_tv_input": "sensor.explicit"},
            version=1,
        )
        assert await integration.async_migrate_entry(hass, entry)
        updated = hass.config_entries.async_update_entry.call_args.kwargs
        assert updated["version"] == 7
        assert updated["data"]["artwork_width"] == 1024
        assert updated["data"]["epg_sensor"] == "sensor.old"
        assert updated["options"]["category"] == "music"
        assert updated["options"]["maw_sensor_tv_input"] == "sensor.explicit"

    run(scenario())


def test_dai_dai_duet_single_bad_native_and_image_size_fallback(tmp_path, monkeypatch):
    async def scenario():
        artwork = "https://images.example.test/100x100bb.jpg"
        itunes_results = [
            {"trackName": "Dai Dai", "artistName": "Unrelated artist", "artworkUrl100": "https://wrong.example/test.jpg"},
            {"trackName": "Dai Dai", "artistName": "Shakira & Burna Boy", "collectionName": "Dai Dai - Single", "artworkUrl100": artwork},
        ]

        def respond(url, **kwargs):
            if url == "https://native.example.test/expired.jpg":
                return Response(content_type="text/html")
            if url.startswith("https://itunes.apple.com/search"):
                assert kwargs["params"]["term"] == "Shakira Dai Dai"
                return Response(payload={"results": itunes_results})
            if url == artwork:
                return Response()
            assert url == "https://images.example.test/2000x2000bb.jpg"
            return Response(failing=True)

        session = SimpleNamespace(get=Mock(side_effect=respond))
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, session)
        coordinator._set_track_from_state(State(SOURCE, "playing", {
            "media_title": "Dai Dai", "media_artist": "Shakira", "media_content_type": "music",
            "media_image_url": "https://native.example.test/expired.jpg"
        }))
        result = await coordinator._async_update_data()

        assert result.provider == "itunes"
        assert result.artwork_url == artwork
        assert result.artwork_diagnostics == ("invalid_artwork_url",)
        assert session.get.call_count == 4

    run(scenario())


def test_music_ambiguity_and_version_matching():
    async def scenario():
        def item(artist, url, title="Café"):
            return {"trackName": title, "artistName": artist, "artworkUrl100": url}

        items = [
            item("Other", "https://other.example/image"),
            item("Artist", "https://artist.example/album"),
            item("Artist", "https://artist.example/remix", "Café (Night Remix)"),
        ]

        def respond(url, **kwargs):
            if "params" in kwargs:
                return Response(payload={"results": items})
            return Response()

        session = SimpleNamespace(get=Mock(side_effect=respond))
        provider = ITunesProvider()
        assert await provider.fetch(session, ArtworkQuery("Cafe")) is None
        result = await provider.fetch(session, ArtworkQuery(
            "Cafe", artist="Artist", original_title="Cafe (Night Remix)"
        ))
        assert result is not None
        assert result.image_url == "https://artist.example/remix"

    run(scenario())


def test_musicbrainz_tries_other_release_after_missing_cover():
    async def scenario():
        payload = {"recordings": [{
            "title": "Title", "artist-credit": [{"name": "Artist"}, {"name": "Guest"}],
            "releases": [
                {"id": "missing", "title": "Original"},
                {"id": "valid", "title": "Single"},
            ],
        }]}

        def respond(url, **kwargs):
            if "params" in kwargs:
                return Response(payload=payload)
            if "/missing/" in url:
                return Response(failing=True)
            return Response()

        session = SimpleNamespace(get=Mock(side_effect=respond))
        result = await MusicBrainzProvider().fetch(session, ArtworkQuery("Title", artist="Artist", album="Original"))
        assert result is not None
        assert "/valid/" in result.image_url
        assert session.get.call_count == 3

    run(scenario())


@pytest.mark.parametrize(("media_type", "expected_category"), [
    ("music", "music"), ("game", "gaming"), ("movie", "streaming"), ("tv", "tv"), ("opaque", "auto"),
])
def test_auto_categories_without_context_sensors(tmp_path, monkeypatch, media_type, expected_category):
    async def scenario():
        spy = AsyncMock(return_value=ArtworkResult("mocked", None, image=VALID_IMAGE))
        monkeypatch.setattr(integration, "resolve_hierarchy", spy)
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, SimpleNamespace())
        coordinator._set_track_from_state(State(SOURCE, "playing", {
            "media_title": "Example", "media_content_type": media_type
        }))
        assert coordinator._tracked_entity_ids() == [SOURCE]
        assert (await coordinator._async_update_data()).image == VALID_IMAGE
        assert spy.call_args.kwargs["query"].category == expected_category

    run(scenario())


def test_context_sensor_does_not_replace_music_and_is_tracked(tmp_path, monkeypatch):
    async def scenario():
        spy = AsyncMock(return_value=ArtworkResult("mocked", None, image=VALID_IMAGE))
        monkeypatch.setattr(integration, "resolve_hierarchy", spy)
        hass, coordinator = setup_coordinator(tmp_path, monkeypatch, SimpleNamespace(), make_entry(options={
            "maw_sensor_discord_game": "sensor.game",
            "epg_sensor": "sensor.epg",
            "epg_sensor_map": {"Channel": "sensor.channel"},
        }))
        hass.states.async_set("sensor.game", "2")
        coordinator._set_track_from_state(State(SOURCE, "playing", {
            "media_title": "Example", "media_content_type": "music"
        }))
        await coordinator._async_update_data()
        assert spy.call_args.kwargs["query"].category == "music"
        assert spy.call_args.kwargs["scenario"].scenario == "fallback"
        assert coordinator._tracked_entity_ids() == [SOURCE, "sensor.game", "sensor.epg", "sensor.channel"]

    run(scenario())


def test_provider_chain_and_public_game_resolver(monkeypatch):
    async def scenario():
        after_bad = ArtworkResult("steam", "https://valid.example/image", image=VALID_IMAGE)
        providers = [
            SimpleNamespace(fetch=AsyncMock(side_effect=ClientConnectionError())),
            SimpleNamespace(fetch=AsyncMock(return_value=ArtworkResult("bad", "https://expired.example/cover"))),
            SimpleNamespace(fetch=AsyncMock(return_value=after_bad)),
        ]
        session = SimpleNamespace(get=Mock(return_value=Response(content_type="text/html")))
        query = ArtworkQuery("Example", category="gaming")
        result = await resolve_cover(session, query, providers)
        assert result is after_bad
        assert query.failures == {"invalid_artwork_url", "provider_unreachable"}

        selected = Mock(return_value=providers)
        monkeypatch.setattr("custom_components.media_art_wrapper.game_artwork.get_providers", selected)
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda _: [make_entry()]))
        assert await async_resolve_game_artwork(hass, session, " Example ", source_entity_id=SOURCE) == after_bad.image_url
        assert selected.call_args.args[0] == "gaming"

    run(scenario())


def test_fast_switch_uses_only_latest_cover(tmp_path, monkeypatch):
    async def scenario():
        started = asyncio.Event()
        unblock = asyncio.Event()

        async def resolve(**kwargs):
            title = kwargs["query"].title
            if title == "First":
                started.set()
                await unblock.wait()
            return ArtworkResult("test", None, image=title.encode())

        monkeypatch.setattr(integration, "resolve_hierarchy", resolve)
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, SimpleNamespace())

        def set_title(title):
            coordinator._set_track_from_state(State(SOURCE, "playing", {
                "media_title": title, "media_content_type": "music"
            }))

        set_title("First")
        refresh = asyncio.create_task(coordinator._async_update_data())
        await started.wait()
        set_title("Second")
        set_title("Third")
        unblock.set()
        result = await refresh
        assert result.title == "Third"
        assert result.image == b"Third"
        assert len(coordinator._audio_cache) == 1

    run(scenario())


def test_negative_cache_expiry_and_network_retry(tmp_path, monkeypatch):
    async def scenario():
        clock = Mock(return_value=0)
        monkeypatch.setattr(integration, "monotonic", clock)
        calls = []

        async def resolve(**kwargs):
            query = kwargs["query"]
            calls.append(query.title)
            query.record_failure("no_match" if query.title == "Missing" else "rate_limited")
            return None

        monkeypatch.setattr(integration, "resolve_hierarchy", resolve)
        _, coordinator = setup_coordinator(tmp_path, monkeypatch, SimpleNamespace())

        def set_title(title):
            coordinator._set_track_from_state(State(SOURCE, "playing", {
                "media_title": title, "media_content_type": "music"
            }))

        set_title("Missing")
        assert (await coordinator._async_update_data()).fallback == "placeholder"
        assert "negative_cache_hit" in (await coordinator._async_update_data()).artwork_diagnostics
        assert calls == ["Missing"]
        clock.return_value = integration._AUDIO_NEGATIVE_CACHE_AGE + 1
        await coordinator._async_update_data()
        set_title("Rate limited")
        await coordinator._async_update_data()
        await coordinator._async_update_data()
        assert calls == ["Missing", "Missing", "Rate limited", "Rate limited"]

    run(scenario())


def test_platforms_share_custom_fallback_and_status(tmp_path, monkeypatch):
    async def scenario():
        entry = make_entry(options={
            "fallback_mode": "custom_url",
            "fallback_custom_url": "https://fallback.example/cover",
        })
        session = SimpleNamespace(get=Mock(return_value=Response()))
        hass, coordinator = setup_coordinator(tmp_path, monkeypatch, session, entry)
        coordinator.data = await coordinator._async_update_data()

        assert await MediaCoverArtImage(coordinator, entry).async_image() == VALID_IMAGE
        assert await MediaCoverArtCamera(coordinator, entry).async_camera_image() == VALID_IMAGE
        assert await MediaCoverArtUniversalPlayer(coordinator, entry).async_get_media_image() == (VALID_IMAGE, "image/jpeg")
        status = MediaCoverArtStatusSensor(coordinator, entry)
        assert status.native_value == "idle"
        assert status.extra_state_attributes["fallback"] == "custom_url"
        assert status.extra_state_attributes["artwork_diagnostics"] == ["missing_metadata"]
        assert session.get.call_count == 1

    run(scenario())


def test_setup_reload_unload_and_combined_transport(tmp_path, monkeypatch):
    async def scenario():
        session = SimpleNamespace()
        hass, _ = setup_coordinator(tmp_path, monkeypatch, session)
        hass.config_entries = SimpleNamespace(
            async_forward_entry_setups=AsyncMock(),
            async_unload_platforms=AsyncMock(return_value=True),
            async_reload=AsyncMock(),
        )
        entry = make_entry()
        assert await integration.async_setup_entry(hass, entry)
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator._unsub_state_change is not None
        await integration._async_update_listener(hass, entry)
        hass.config_entries.async_reload.assert_awaited_once_with(entry.entry_id)
        assert await integration.async_unload_entry(hass, entry)
        assert entry.entry_id not in hass.data[DOMAIN]
        assert coordinator._unsub_state_change is None
        assert coordinator._refresh_task is None

        hass.states.async_set(SOURCE, "paused")
        hass.states.async_set("media_player.second", "playing")
        control = "media_player.delegate"
        combined = CombinedMediaPlayer(
            hass, entry, [SOURCE, "media_player.second"], [], "Combined",
            slot_delegate_map={"media_player.second": control},
        )
        calls = []

        async def service(call):
            calls.append(dict(call.data))

        hass.services.async_register("media_player", "media_play", service)
        await combined.async_media_play()
        assert combined._active_entity_id() == "media_player.second"
        assert calls == [{"entity_id": control}]

    run(scenario())


def test_tvmaze_retries_failed_search_and_reuses_response():
    from custom_components.media_art_wrapper.providers.tvmaze import _tvmaze_search_shows

    async def scenario():
        payload = [{"show": {"id": 101, "name": "Regression TV Programme"}}]
        session = SimpleNamespace(get=Mock(side_effect=[
            Response(failing=True), Response(payload=payload),
        ]))
        with pytest.raises(ClientConnectionError):
            await _tvmaze_search_shows(session, "Regression TV Programme")
        assert await _tvmaze_search_shows(session, "Regression TV Programme") == payload
        assert await _tvmaze_search_shows(session, "Regression TV Programme") == payload
        assert session.get.call_count == 2

    run(scenario())


def test_legacy_game_failure_does_not_block_steam(monkeypatch):
    from custom_components.media_art_wrapper.providers import steamgriddb

    async def scenario():
        monkeypatch.setattr(steamgriddb, "touch_title", AsyncMock(return_value={
            "lookup_failed": True,
            "cover_url": "https://images.igdb.com/other-provider.jpg",
        }))
        search = AsyncMock(return_value=10001)
        monkeypatch.setattr(steamgriddb, "_steam_find_appid", search)
        monkeypatch.setattr(steamgriddb, "update_title", AsyncMock())
        session = SimpleNamespace(get=Mock(return_value=Response()))
        result = await steamgriddb.SteamProvider().fetch(session, ArtworkQuery("Example game", category="gaming"))

        assert result is not None
        assert result.provider_name == "steam"
        search.assert_awaited_once()
        assert session.get.call_count == 1

    run(scenario())
