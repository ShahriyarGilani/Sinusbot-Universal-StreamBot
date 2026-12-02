# Changelog

## 0.5.8.2-alpha

- Telegram bitrate-aware candidate ranking, preferring the lower adequate source quality after identity matching.
- Short delay between search and transfer to avoid overlapping socket workers.
- Source snapshot includes the v0.5.8 plugin, Telegram worker and metadata resolvers.
- Public packaging: remove operator-specific default channel names; use synthetic channel fixtures; exclude credentials, runtime data and optional third-party code pending license review.

## 0.5.8.1-alpha

- Optional source-level catalog approvals and configurable search order.

## 0.5.8-alpha

- Apple Music metadata lookup and independent provider commands.
- Optional Deezer and Telegram catalog search; provider fallback.

## Earlier alpha releases

- v0.5.7: search improvements and independent SoundCloud/YouTube commands.
- v0.5.6: Telegram direct post worker.
- v0.5.5: Spotify metadata input.
- v0.5.4: seek, loop and volume controls.
- v0.5.2: dedicated engine account and egress isolation.
