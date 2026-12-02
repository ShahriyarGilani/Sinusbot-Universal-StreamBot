# SinusBot Universal StreamBot

Alpha source snapshot of a multi-platform audio streaming and queue manager for SinusBot and TeamSpeak. Baseline: v0.5.8.2 engine, v0.5.8 plugin. The project is intended for media you are authorized to download, stream and rebroadcast.

## Features

- Queue, skip, stop, seek, volume, loop, pause/resume, automatic link detection and optional auto-join.
- Direct supported media URLs, text search and separate provider commands.
- Spotify and Apple Music song metadata resolution (not direct audio from those services).
- Optional approved Deezer and Telegram sources, with approximate title/artist/version matching and fallback to SoundCloud and YouTube.
- Telegram public-channel search, source bitrate estimation, 100 MB input and 30-minute playback limits.
- Local HTTP transport, a separate Telegram worker and dedicated egress isolation on the reference deployment.

## Commands

`!p` / `!play`, `!add`, `!q` / `!queue`, `!s` / `!skip`, `!stop`, `!clear`, `!np`, `!seek`, `!v`, `!loop`, `!pause`, `!resume`, `!streamhelp`, `!uid`, `!pd`, `!pt`, `!ps`, `!py`, `!pym`.

Provider support depends on credentials, access rights, upstream services and local configuration. Matching is approximate, not an audio fingerprint. The source does not contain media or user credentials. New source catalogs are disabled by default; configure only authorized content. Do not expose the HTTP engine to the internet.

## Source layout

- `new/`: engine, SinusBot plugin template, Telegram worker and login/preflight helper.
- `config/`: empty sample source policy.
- `deploy/systemd/`: service templates from the reference deployment (not a complete installer).
- `docs/`: deployment notes and security limitations.
- `tools/`: local-only plugin rendering helper.
- `test_*.py`, `test_plugin.js`: synthetic regression tests.

## Status

This is an alpha source snapshot, not a validated fresh-server installer. See `docs/DEPLOYMENT.md`. Local operator credentials, the actual firewall configuration, music files, logs and the optional third-party display plugin are not included. No redistribution license has yet been selected; public visibility alone is not an open-source license.
