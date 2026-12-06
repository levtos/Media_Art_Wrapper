# Artwork behavior in Media Art Wrapper

The integration is published under the `media_art_wrapper` domain. [LASTENHEFT.md](../LASTENHEFT.md) documents the Smart Player proposal and earlier architecture decisions. This page describes the implemented artwork behavior.

## Resolution

- The source state and configured context sensors determine a lookup snapshot. Auto uses recognized content types and music metadata first, then the optional context. EPG enrichment runs for television. A Discord game can supply a badge while music retains its own artwork.
- Most sources use verified native artwork before external lookups. A native game image follows the shared IGDB, SteamGridDB, Battle.net and Steam pipeline. Scenario-specific channel and app logos remain available. When those lookups fail, the Coordinator resolves the configured fallback once for the Image, Camera and Media Player platforms.
- A completed lookup from an older source or context is discarded. An artwork-only change is sufficient to trigger an update. The Coordinator unregisters its listener and cancels its request on unload.

## Cache

Music lookup results expire after five minutes. A definitive miss expires after 30 seconds; provider errors and invalid image URLs remain retriable. Each coordinator retains at most four music entries and only caches images up to 4 MiB each. Normal playback position updates do not refresh artwork.

TVMaze reuses successful searches for one hour and empty successful searches for one minute. Failed requests can be retried immediately. The game database preserves existing URL and manual logo override fields and records new cover URLs per provider. The legacy shared failure flag is ignored so a provider miss cannot suppress another provider.

## Configuration compatibility

The config-entry version remains 7, and older entries go through the existing migration. Existing option values are retained when their controls are hidden. Clearing an advanced sensor field stores an empty assignment that takes precedence over a legacy value in entry data. Automatically supplied values saved by an older version are indistinguishable from intentionally selected values and remain editable in the options flow.

The runtime and shared game resolver use the same domain and entity identifiers as v3.2.1. The source and control contracts of the Combined Media Player and the separate Music Assistant provider remain available.
