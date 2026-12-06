# Media Art Wrapper

A Home Assistant custom integration that fetches cover art for any `media_player` entity and exposes it as **Image**, **Camera**, **Media Player wrapper**, and **Sensor** entities.

Designed for use-cases where the source player provides no artwork — most notably internet radio streams, but equally useful for games and TV.

## Artwork resolution

| Provider | Use-case | API key |
|---|---|---|
| **iTunes** (Apple Search API) | Music — tracks, singles, albums | None |
| **MusicBrainz + Cover Art Archive** | Music — open-source fallback | None |
| **TVMaze, iTunes TV and Wikimedia** | TV programmes and channel logos | None |
| **TMDb** | Films, episodes and series | API key |
| **Fanart.tv** | TV artwork and logos | API key |
| **IGDB** | Game database — canonical covers for PC, console and Blizzard games | Twitch credentials |
| **SteamGridDB** | Community game artwork and logos | API key |
| **Battle.net** | Blizzard games such as Hearthstone, Overwatch, WoW and Diablo | None |
| **Steam** | Last-resort Steam game artwork | None |
| **Local Stash, StashDB, ThePornDB and AEBN** | Stash scene artwork | Provider-specific credentials |

A usable native image takes precedence for most media. Games try IGDB → SteamGridDB → Battle.net → Steam before native artwork. The resolver evaluates candidates in provider order and can replace a weaker match with a stronger one. For music, it compares normalized titles and artist credits, prefers matching versions and looks up the configured country before trying the US storefront.

See [resolution and configuration compatibility](docs/artwork-resolution.md) for details on cache lifetimes and how the integration handles older configuration entries.

## Entities

For each configured source player the following entities are created:

| Entity | Type | Description |
|---|---|---|
| `image.<name>_cover` | Image | Cover art, updates on every track change |
| `camera.<name>_cover` | Camera | Same image via camera platform (for Picture Glance cards) |
| `media_player.<name>_cover` | Media Player | Full proxy of the source player with cover art overridden |
| `sensor.<name>_cover_status` | Sensor | `ready` / `not_found` / `idle` + diagnostics attributes |

## Features

- **Artwork sizes** include 2000 × 2000, 3000 × 3000, 1600 × 1200, 1920 × 1080 and custom dimensions. The result depends on the sizes offered by the provider.
- **Fallbacks** include the default PNG placeholder, a service logo and a custom HTTP(S) image.
- **Music caching** reuses recent matching artwork and briefly remembers a completed lookup with no match. Provider outages and invalid images remain retriable.
- **Game caching** retains successful cover URLs and existing local logo overrides. An expired cover URL can be refreshed.
- **Shared game resolver** — external integrations can call `async_resolve_game_artwork()` and reuse the configured gaming provider chain

## Installation

The integration requires **Home Assistant Core 2024.12.0 or later**. The Coordinator uses Core's explicit config-entry argument.

### Marketplace or HACS

1. In Marketplace or standalone HACS, open *Custom repositories* and add this repository as an integration.
2. Install *Media Art Wrapper*
3. Restart Home Assistant

### Manual

Copy `custom_components/media_art_wrapper/` to `<config>/custom_components/media_art_wrapper/` and restart.

## Setup

**Settings → Devices & Services → Add Integration → Media Art Wrapper**

1. Select the source `media_player` entity and choose an artwork size.
2. Keep **Auto** for detection from media metadata, or explicitly choose a category.
3. Enable **Advanced artwork settings** to configure optional TV input, EPG, Discord and Stash sensors, channel mappings and provider credentials. Clear an entity selector and save to remove the sensor assignment.

The default placeholder works without further configuration. The custom fallback requires a full image URL only when selected. Existing installations can edit these settings through **Configure**. The optional Combined Media Player and its Image entity use source priority and support per-source transport delegates. The [Music Assistant provider](music_assistant_provider/README.md) is available separately.

## Lovelace

```yaml
type: picture-entity
entity: image.my_player_cover
```

Or for the full media player card with controls:

```yaml
type: media-control
entity: media_player.my_player_cover
```

## Troubleshooting

Enable debug logging:

```yaml
logger:
  logs:
    custom_components.media_art_wrapper: debug
```

The sensor entity (`sensor.*_cover_status`) exposes `provider`, `track_key`, `last_error`, `artwork_diagnostics` and `fallback`. The diagnostic attributes distinguish missing metadata, unknown category, no match, provider connection or API errors, rate limits, invalid URLs and cached misses. Some providers currently report a miss when their own request fails.

## Known limitations

- Radio streams with very generic or misspelled metadata can still produce wrong matches.
- The TV provider works best for German-speaking public broadcasting channels; other regions may see reduced match rates.
- IGDB and SteamGridDB require their configured credentials; Battle.net covers known Blizzard titles without a key, and Steam remains the final gaming fallback.
