from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from datetime import datetime
import logging
from time import monotonic
from typing import Any

from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CATEGORIES,
    CATEGORY_ADULT,
    CATEGORY_AUTO,
    CATEGORY_MUSIC,
    CATEGORY_STREAMING,
    CATEGORY_TV,
    CATEGORY_GAMING,
    CONF_ARTWORK_HEIGHT,
    CONF_ARTWORK_SIZE,
    CONF_ARTWORK_WIDTH,
    CONF_CATEGORY,
    CONF_CREATE_WRAPPER,
    CONF_EPG_FULL_LOOKUP_CHANNELS,
    CONF_EPG_SENSOR,
    CONF_EPG_SENSOR_MAP,
    CONF_FALLBACK_MODE,
    CONF_FALLBACK_CUSTOM_URL,
    CONF_MAW_SENSOR_DISCORD_GAME,
    CONF_MAW_SENSOR_STASH_ACTIVE,
    CONF_MAW_SENSOR_TV_INPUT,
    CONF_SOURCE_ENTITY_ID,
    COMBINED_NUM_SOURCE_SLOTS,
    DEFAULT_ARTWORK_HEIGHT,
    DEFAULT_ARTWORK_SIZE,
    DEFAULT_ARTWORK_WIDTH,
    DEFAULT_EPG_FULL_LOOKUP_CHANNELS,
    DOMAIN,
    FALLBACK_PLACEHOLDER,
    FALLBACK_CUSTOM_URL_MODE,
    FALLBACK_SERVICE_LOGO,
    PLATFORMS,
    RATIO_1_1_2000,
    SCENARIO_ATV_NO_TITLE,
    SCENARIO_ATV_TITLE,
    SCENARIO_FALLBACK,
    SCENARIO_GAME,
    SCENARIO_STASH,
    SCENARIO_TV_IN_LIST,
    SCENARIO_TV_OUT_OF_LIST,
    epg_sensor_for_channel,
)
from .helpers import FALLBACK_IMAGE, artwork_failure, service_logo
from .providers import ArtworkQuery, ArtworkResult, ensure_image
from .providers.epg_base import HaEpgProvider
from .providers.hierarchy import (
    ScenarioContext,
    detect_badge_game,
    detect_scenario,
    maybe_apply_badge_bytes,
    resolve_hierarchy,
)
from .providers.query_builder import build_query, radio_artist_variants

_LOGGER = logging.getLogger(__name__)

_ARTWORK_FIELDS = (
    "media_title", "media_artist", "media_album_name", "media_content_type", "media_content_id",
    "media_series_title", "media_subtitle", "app_name", "media_image_url",
    "entity_picture", "channel_icon",
)
_SCENARIO_CATEGORIES = {
    SCENARIO_ATV_TITLE: CATEGORY_STREAMING,
    SCENARIO_ATV_NO_TITLE: CATEGORY_STREAMING,
    SCENARIO_GAME: CATEGORY_GAMING,
    SCENARIO_STASH: CATEGORY_ADULT,
    SCENARIO_TV_IN_LIST: CATEGORY_TV,
    SCENARIO_TV_OUT_OF_LIST: CATEGORY_TV,
}
_CONTENT_CATEGORIES = {
    "music": CATEGORY_MUSIC, "audio": CATEGORY_MUSIC, "track": CATEGORY_MUSIC, "radio": CATEGORY_MUSIC,
    "movie": CATEGORY_STREAMING, "tvshow": CATEGORY_STREAMING, "episode": CATEGORY_STREAMING,
    "game": CATEGORY_GAMING, "channel": CATEGORY_TV, "tv": CATEGORY_TV,
}
_AUDIO_CACHE_AGE = 300
_AUDIO_NEGATIVE_CACHE_AGE = 30
# One retry of a station-logo fallback, after its negative cache entry expired.
_RADIO_RETRY_DELAY = _AUDIO_NEGATIVE_CACHE_AGE + 5
FALLBACK_STATION_LOGO = "station_logo"
_MAX_AUDIO_ENTRIES = 4
_MAX_CACHED_IMAGE = 4 * 1024 * 1024


@dataclass(slots=True)
class CoverData:
    source_entity_id: str
    track_key: str | None
    artist: str | None
    title: str | None
    album: str | None
    provider: str | None
    artwork_url: str | None
    content_type: str
    image: bytes | None
    last_updated: datetime | None
    category: str = CATEGORY_AUTO
    artwork_diagnostics: tuple[str, ...] = ()
    fallback: str | None = None


def _norm(s: str) -> str:
    return " ".join(s.strip().lower().split())


def _build_track_key(artist: str | None, title: str | None, album: str | None) -> str | None:
    if not artist and not title:
        return None
    parts = [
        _norm(artist) if artist else "",
        _norm(title) if title else "",
        _norm(album) if album else "",
    ]
    return "|".join(parts)


class CoverCoordinator(DataUpdateCoordinator[CoverData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.source_entity_id: str = entry.data[CONF_SOURCE_ENTITY_ID]
        self.category: str = CATEGORY_AUTO
        self.artwork_size: int = DEFAULT_ARTWORK_SIZE
        self.artwork_width: int = DEFAULT_ARTWORK_WIDTH
        self.artwork_height: int = DEFAULT_ARTWORK_HEIGHT

        self._session = aiohttp_client.async_get_clientsession(hass)
        self._unsub_state_change: Any | None = None
        self._lock = asyncio.Lock()

        self._state_attrs: dict[str, Any] = {}
        self._generation = 0
        self._refresh_task: asyncio.Task | None = None
        self._audio_cache: dict[tuple, tuple[float, CoverData]] = {}
        self._radio_retry_unsub: Any | None = None
        self._radio_retry_key: str | None = None
        self._options = {**entry.data, **entry.options}
        self._update_from_entry(entry)

        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}:{self.source_entity_id}",
            update_method=self._async_update_data,
            update_interval=None,  # event-driven
        )

    def _update_from_entry(self, entry: ConfigEntry) -> None:
        opts = self._options
        data = entry.data

        self.category = str(opts.get(CONF_CATEGORY, data.get(CONF_CATEGORY, CATEGORY_AUTO)))

        artwork_width = opts.get(
            CONF_ARTWORK_WIDTH,
            data.get(CONF_ARTWORK_WIDTH, data.get(CONF_ARTWORK_SIZE, DEFAULT_ARTWORK_WIDTH)),
        )
        artwork_height = opts.get(
            CONF_ARTWORK_HEIGHT,
            data.get(CONF_ARTWORK_HEIGHT, data.get(CONF_ARTWORK_SIZE, DEFAULT_ARTWORK_HEIGHT)),
        )

        self.artwork_width = int(artwork_width)
        self.artwork_height = int(artwork_height)
        self.artwork_size = max(self.artwork_width, self.artwork_height)
        self._sensor_tv_input = str(opts.get(CONF_MAW_SENSOR_TV_INPUT) or "")
        self._sensor_discord_game = str(opts.get(CONF_MAW_SENSOR_DISCORD_GAME) or "")
        self._sensor_stash_active = str(opts.get(CONF_MAW_SENSOR_STASH_ACTIVE) or "")
        raw_channels = opts.get(CONF_EPG_FULL_LOOKUP_CHANNELS, data.get(CONF_EPG_FULL_LOOKUP_CHANNELS))
        if isinstance(raw_channels, str):
            parsed = {part.strip() for part in raw_channels.split(",") if part.strip()}
        elif isinstance(raw_channels, (list, tuple, set)):
            parsed = {str(part).strip() for part in raw_channels if str(part).strip()}
        else:
            parsed = set(DEFAULT_EPG_FULL_LOOKUP_CHANNELS)
        self._epg_full_lookup_channels = parsed or set(DEFAULT_EPG_FULL_LOOKUP_CHANNELS)

    def _tracked_entity_ids(self) -> list[str]:
        """Source plus §7.1 context sensors used by the §2.3 detector."""
        epg_map = self._options.get(CONF_EPG_SENSOR_MAP)
        epg_entities = epg_map.values() if isinstance(epg_map, dict) else ()
        return list(dict.fromkeys(
            entity for entity in (
                self.source_entity_id, self._sensor_tv_input, self._sensor_discord_game,
                self._sensor_stash_active, self._options.get(CONF_EPG_SENSOR), *epg_entities,
            ) if isinstance(entity, str) and entity
        ))

    async def async_start(self) -> None:
        """Subscribe once and schedule the first resolution."""
        if self._unsub_state_change is not None:
            return
        self._unsub_state_change = async_track_state_change_event(
            self.hass, self._tracked_entity_ids(), self._handle_state_change
        )
        self._set_track_from_state(self.hass.states.get(self.source_entity_id))
        self._schedule_refresh()

    async def async_stop(self) -> None:
        """Stop the listener and await cancellation of any active download."""
        if self._unsub_state_change is not None:
            self._unsub_state_change()
            self._unsub_state_change = None
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            await asyncio.gather(self._refresh_task, return_exceptions=True)
            self._refresh_task = None
        self._cancel_radio_retry()
        self._audio_cache.clear()

    @callback
    def _schedule_refresh(self) -> None:
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = self.hass.async_create_background_task(
                self.async_refresh(), f"{self.name} artwork"
            )

    @callback
    def _handle_state_change(self, event) -> None:
        new_state = event.data.get("new_state")
        if event.data.get("entity_id") == self.source_entity_id:
            if not self._set_track_from_state(new_state):
                return
        else:
            old_state = event.data.get("old_state")
            if old_state and new_state and (
                old_state.state == new_state.state and old_state.attributes == new_state.attributes
            ):
                return
            self._audio_cache.clear()
            self._generation += 1
        self._schedule_refresh()

    def _set_track_from_state(self, state: State | None) -> bool:
        attrs = {}
        if state is not None and state.state not in {"unavailable", "unknown", "off", "standby"}:
            attrs = {key: state.attributes[key] for key in _ARTWORK_FIELDS if key in state.attributes}
        if attrs == self._state_attrs:
            return False
        self._state_attrs = attrs
        self._generation += 1
        return True

    @property
    def last_error(self) -> str | None:
        if self.data is None:
            return None
        return next((reason for reason in self.data.artwork_diagnostics if reason in {
            "api_error", "rate_limited", "provider_unreachable", "invalid_artwork_url",
        }), None)

    def _sensor_state(self, entity_id: str) -> State | None:
        state = self.hass.states.get(entity_id) if entity_id else None
        return state if state and state.state not in {"unknown", "unavailable"} else None

    async def _async_update_data(self) -> CoverData:
        # A newer state can arrive while a provider is awaiting the network.
        # Only return a snapshot that still belongs to the current source/context.
        async with self._lock:
            while True:
                generation = self._generation
                data = await self._resolve_snapshot(dict(self._state_attrs), generation)
                if generation == self._generation:
                    return data

    async def _resolve_snapshot(self, attrs: dict[str, Any], generation: int) -> CoverData:
        opts = self._options
        discord = self._sensor_state(self._sensor_discord_game)
        stash = self._sensor_state(self._sensor_stash_active)
        tv_input = self._sensor_state(self._sensor_tv_input)
        app_name = str(attrs.get("app_name") or "")
        scenario = detect_scenario(
            state_attrs=attrs, tv_input_state=tv_input.state if tv_input else None,
            discord_game_state=discord.state if discord else None,
            stash_active_state=stash.state if stash else None, channel_name=app_name, options=opts,
        ) if attrs else ScenarioContext(SCENARIO_FALLBACK)
        media_type = str(attrs.get("media_content_type") or "").lower()
        detected = _CONTENT_CATEGORIES.get(media_type)
        if detected is None and attrs.get("media_artist"):
            detected = CATEGORY_MUSIC

        category = self.category
        invalid_category = category not in {*CATEGORIES, CATEGORY_ADULT}
        if category == CATEGORY_AUTO or invalid_category:
            category = detected or _SCENARIO_CATEGORIES.get(scenario.scenario, CATEGORY_AUTO)
        if category != _SCENARIO_CATEGORIES.get(scenario.scenario):
            scenario = ScenarioContext(SCENARIO_FALLBACK)

        epg_error = False
        if category == CATEGORY_TV and (epg_sensor := epg_sensor_for_channel(opts, app_name)):
            try:
                epg = await HaEpgProvider().get_current_program(self.hass, epg_sensor)
            except (TypeError, ValueError):
                epg = None
                epg_error = True
            if epg and epg.title:
                attrs["media_title"] = epg.title
                attrs["media_subtitle"] = epg.sub_title
                if epg.channel_icon:
                    attrs["channel_icon"] = epg.channel_icon

        query = build_query(attrs, category, self.artwork_width, self.artwork_height, self._epg_full_lookup_channels)
        country = getattr(self.hass.config, "country", None)
        query.country = country.upper() if isinstance(country, str) and len(country) == 2 else None
        if epg_error:
            query.record_failure("api_error")
        if invalid_category or (category == CATEGORY_AUTO and query.title):
            query.record_failure("unknown_category")
        track_key = _build_track_key(query.artist, query.original_title or query.title, query.album)

        native_urls = tuple(dict.fromkeys(
            url for key in ("media_image_url", "entity_picture")
            if isinstance(url := attrs.get(key), str) and url.startswith(("http://", "https://"))
        ))
        badge = None if category == CATEGORY_GAMING else detect_badge_game(
            discord.state if discord else None, dict(discord.attributes) if discord else {}
        )
        source_picture = attrs.get("entity_picture")
        local_picture = isinstance(source_picture, str) and source_picture.startswith("/api/media_player_proxy/")
        content_id = attrs.get("media_content_id")
        audio_key = (track_key, native_urls, source_picture if local_picture else None, badge, query.country,
                     content_id if isinstance(content_id, str) else None)
        use_cache = category == CATEGORY_MUSIC and track_key is not None
        if use_cache and (cached := self._audio_cache.get(audio_key)):
            expires, data = cached
            if expires > monotonic():
                reasons = (*data.artwork_diagnostics, "negative_cache_hit") if data.fallback else data.artwork_diagnostics
                return replace(data, artwork_diagnostics=reasons, last_updated=dt_util.utcnow())
            self._audio_cache.pop(audio_key)

        result = None
        # A radio image is the station logo: look up the song first, keep the logo as fallback.
        radio = query.is_radio
        if category != CATEGORY_GAMING and not radio:
            result = await self._resolve_native(query, native_urls, local_picture, badge)
        if radio and not (query.artist and query.title):
            query.record_failure("missing_metadata")
        elif result is None and (query.title or scenario.scenario != SCENARIO_FALLBACK):
            for artist in radio_artist_variants(query.artist) if radio else [query.artist]:
                attempt = query if artist == query.artist else replace(query, artist=artist)
                try:
                    result = await resolve_hierarchy(
                        session=self._session, scenario=scenario, query=attempt, options=opts,
                        app_name=app_name, fallback_category=category, badge_game_title=badge,
                    )
                except Exception as err:
                    reason = artwork_failure(err)
                    query.record_failure(reason)
                    _LOGGER.debug("Artwork resolution failed (%s)", reason)
                if result is not None:
                    break
        elif result is None:
            query.record_failure("missing_metadata")

        if category == CATEGORY_GAMING and (result is None or result.provider_name == "service_logo"):
            result = await self._resolve_native(query, native_urls, local_picture, None) or result

        fallback = None
        if result is None and radio:
            if result := await self._resolve_native(query, native_urls, local_picture, badge):
                result.provider_name = result.provider_name.replace("native", FALLBACK_STATION_LOGO, 1)
                fallback = FALLBACK_STATION_LOGO
                query.record_failure("radio_station_logo")
        if result is None:
            result = await self._resolve_fallback(query, app_name)
            fallback = result.provider_name
        elif fallback is None and result.provider_name in {"service_logo", "channel_icon"}:
            fallback = result.provider_name

        data = CoverData(
            source_entity_id=self.source_entity_id, track_key=track_key, artist=query.artist,
            title=query.title, album=query.album, provider=result.provider_name,
            artwork_url=result.image_url, content_type=result.content_type, image=result.image,
            last_updated=dt_util.utcnow(), category=self.category,
            artwork_diagnostics=tuple(sorted(query.failures)), fallback=fallback,
        )
        if use_cache and generation == self._generation and data.image:
            ttl = _AUDIO_CACHE_AGE if fallback is None else _AUDIO_NEGATIVE_CACHE_AGE
            definitive_miss = query.failures - {"radio_station_logo"} == {"no_match"}
            if len(data.image) <= _MAX_CACHED_IMAGE and (not fallback or definitive_miss):
                self._audio_cache.pop(audio_key, None)
                if len(self._audio_cache) >= _MAX_AUDIO_ENTRIES:
                    self._audio_cache.pop(next(iter(self._audio_cache)))
                self._audio_cache[audio_key] = (monotonic() + ttl, data)
        if generation == self._generation:
            if fallback == FALLBACK_STATION_LOGO:
                self._schedule_radio_retry(track_key)
            else:
                self._radio_retry_key = None
        return data

    @callback
    def _schedule_radio_retry(self, track_key: str | None) -> None:
        """Retry a station-logo fallback once per track after the negative cache expires."""
        if track_key is None or track_key == self._radio_retry_key:
            return
        self._cancel_radio_retry()
        self._radio_retry_key = track_key
        self._radio_retry_unsub = async_call_later(self.hass, _RADIO_RETRY_DELAY, self._radio_retry)

    @callback
    def _radio_retry(self, _now: datetime) -> None:
        self._radio_retry_unsub = None
        self._schedule_refresh()

    @callback
    def _cancel_radio_retry(self) -> None:
        if self._radio_retry_unsub is not None:
            self._radio_retry_unsub()
            self._radio_retry_unsub = None

    async def _resolve_native(
        self, query: ArtworkQuery, urls: tuple[str, ...], local_picture: bool, badge: str | None
    ) -> ArtworkResult | None:
        result = None
        for url in urls:
            candidate = ArtworkResult("native", url)
            if await ensure_image(self._session, query, candidate):
                result = candidate
                break

        if result is None and local_picture:
            component = self.hass.data.get("entity_components", {}).get(MEDIA_PLAYER_DOMAIN)
            entity = component.get_entity(self.source_entity_id) if component else None
            if entity is not None:
                try:
                    image, content_type = await entity.async_get_media_image()
                    if image and content_type and content_type.startswith("image/"):
                        result = ArtworkResult("native", None, image=image, content_type=content_type)
                except Exception as err:
                    query.record_failure(artwork_failure(err))

        if result is not None and badge and (composed := await maybe_apply_badge_bytes(
            self._session, self._options, result.image, result.content_type, badge,
        )):
            result.image, result.content_type = composed
            result.provider_name = "native+badge"
        return result

    async def _resolve_fallback(self, query: ArtworkQuery, app_name: str) -> ArtworkResult:
        mode = self._options.get(CONF_FALLBACK_MODE, FALLBACK_PLACEHOLDER)
        if mode == FALLBACK_CUSTOM_URL_MODE:
            url = self._options.get(CONF_FALLBACK_CUSTOM_URL)
            result = ArtworkResult(FALLBACK_CUSTOM_URL_MODE, url)
            if await ensure_image(self._session, query, result):
                return result
        elif mode == FALLBACK_SERVICE_LOGO:
            if logo := await self.hass.async_add_executor_job(service_logo, app_name):
                return ArtworkResult(FALLBACK_SERVICE_LOGO, None, image=logo, content_type="image/png")
        return ArtworkResult(FALLBACK_PLACEHOLDER, None, image=FALLBACK_IMAGE, content_type="image/png")


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate config entries to the current schema version.

    Version history
    ---------------
    1  – initial release; artwork stored as a single ``artwork_size`` value.
    2  – ``artwork_size`` replaced by separate ``artwork_width`` / ``artwork_height``.
    3  – Added category, display_name, ratio, fallback_mode, auto_priority;
         providers/ subpackage replaces old flat provider list.
    4  – Renamed ratio presets to width-suffixed form (``1:1_2000`` etc.);
         added ``create_wrapper`` flag for combined-only entries.
    5  – Removed legacy ``delegate_entity`` key; introduced per-slot
         ``combined_delegate_1..N``; backfilled ``epg_sensor`` default.
    6  – Removed remaining ``delegate_entity`` artefacts; added
         ``channel_icon`` and ``channel_name`` defaults on the wrapper.
    7  – §5 Teil 2: introduce ``epg_sensor_map`` (channel_name → sensor)
         for multi-EPG-source setups; legacy single ``epg_sensor`` is
         retained as a catch-all fallback.
    """
    current_version: int = entry.version
    _LOGGER.debug("Migrating config entry %s from version %s", entry.entry_id, current_version)

    new_data = dict(entry.data)
    new_options = dict(entry.options)

    if current_version < 2:
        for store in (new_data, new_options):
            if CONF_ARTWORK_SIZE in store:
                size = int(store.pop(CONF_ARTWORK_SIZE))
                store.setdefault(CONF_ARTWORK_WIDTH, size)
                store.setdefault(CONF_ARTWORK_HEIGHT, size)
        current_version = 2
        _LOGGER.info(
            "Migrated config entry %s: v1 → v2 (artwork_size → artwork_width/artwork_height)",
            entry.entry_id,
        )

    if current_version < 3:
        # Add new v3 fields with sensible defaults
        new_options.setdefault(CONF_CATEGORY, new_data.get(CONF_CATEGORY, CATEGORY_AUTO))
        new_options.setdefault(CONF_FALLBACK_MODE, FALLBACK_PLACEHOLDER)

        # Derive display_name from source entity_id if not present
        src = new_data.get(CONF_SOURCE_ENTITY_ID, "")
        derived_name = src.split(".", 1)[-1].replace("_", " ").title() if src else ""
        new_options.setdefault("display_name", new_data.get("display_name", derived_name))
        new_options.setdefault("ratio", RATIO_1_1_2000)
        new_options.setdefault("auto_priority", True)

        # Remove legacy flat provider list (providers are now derived from category)
        new_options.pop("providers", None)
        new_data.pop("providers", None)

        current_version = 3
        _LOGGER.info(
            "Migrated config entry %s: v2 → v3 (added category/display_name/ratio/fallback_mode)",
            entry.entry_id,
        )

    if current_version < 4:
        old_ratio = str(new_options.get("ratio", new_data.get("ratio", "")))
        ratio_map = {"1:1": "1:1_2000", "4:3": "4:3_2000", "16:9": "16:9_2000"}
        if old_ratio in ratio_map:
            new_options["ratio"] = ratio_map[old_ratio]
        new_options.setdefault("ratio", "1:1_2000")
        new_options.setdefault(CONF_CREATE_WRAPPER, True)

        current_version = 4
        _LOGGER.info(
            "Migrated config entry %s: v3.0 → v3.1 (delegate_entity + ratio presets)",
            entry.entry_id,
        )

    if current_version < 5:
        # v3.1.1 cleanup
        new_options.pop("delegate_entity", None)
        new_data.pop("delegate_entity", None)
        ratio_map = {"1:1": "1:1_2000", "4:3": "4:3_1600", "16:9": "16:9_1920", "4:3_2000": "4:3_1600", "16:9_2000": "16:9_1920"}
        ratio = str(new_options.get("ratio", ""))
        if ratio in ratio_map:
            new_options["ratio"] = ratio_map[ratio]
        new_options.setdefault("ratio", "1:1_2000")
        for i in range(1, COMBINED_NUM_SOURCE_SLOTS + 1):
            new_options.setdefault(f"combined_delegate_{i}", None)
        current_version = 5

    if current_version < 6:
        # v3.2: remove delegate_entity legacy key; add channel_icon/channel_name defaults
        new_options.pop("delegate_entity", None)
        new_data.pop("delegate_entity", None)
        new_options.setdefault("channel_icon", "")
        new_options.setdefault("channel_name", "")
        current_version = 6
        _LOGGER.info(
            "Migrated config entry %s: v5 → v6 (remove delegate_entity, add channel fields)",
            entry.entry_id,
        )

    if current_version < 7:
        # §5 Teil 2 — introduce per-channel EPG sensor map. The single
        # CONF_EPG_SENSOR remains as catch-all fallback so existing entries
        # keep behaving identically until the user adds per-channel mappings.
        new_options.setdefault("epg_sensor_map", {})
        current_version = 7
        _LOGGER.info(
            "Migrated config entry %s: v6 → v7 (added per-channel epg_sensor_map)",
            entry.entry_id,
        )

    hass.config_entries.async_update_entry(
        entry, data=new_data, options=new_options, version=current_version
    )
    _LOGGER.debug("Config entry %s successfully migrated to version %s", entry.entry_id, current_version)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    create_wrapper = bool(entry.options.get(CONF_CREATE_WRAPPER, entry.data.get(CONF_CREATE_WRAPPER, True)))
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    if create_wrapper:
        coordinator = CoverCoordinator(hass, entry)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        await coordinator.async_start()
        platforms = PLATFORMS
    else:
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = None
        platforms = [Platform.MEDIA_PLAYER]

    try:
        await hass.config_entries.async_forward_entry_setups(entry, platforms)
    except BaseException:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        if coordinator is not None:
            await coordinator.async_stop()
        raise
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    create_wrapper = bool(entry.options.get(CONF_CREATE_WRAPPER, entry.data.get(CONF_CREATE_WRAPPER, True)))
    platforms = PLATFORMS if create_wrapper else [Platform.MEDIA_PLAYER]
    unload_ok = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unload_ok:
        coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
        if isinstance(coordinator, CoverCoordinator):
            await coordinator.async_stop()
    return unload_ok
