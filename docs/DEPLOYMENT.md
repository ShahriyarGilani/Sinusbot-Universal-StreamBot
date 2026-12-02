# Deployment notes (alpha)

The reference deployment used Ubuntu 24.04, Python 3.12, FFmpeg/ffprobe, a dedicated yt-dlp Python environment, Deno, SinusBot and a dedicated `usb-engine` service account. Telegram optionally uses Telethon 1.45.0 in a separate environment. This snapshot preserves the application source, not a complete VPS image. A fresh installation and its security isolation must be qualified before enabling playback.

## Reference paths

| Component | Local path |
| --- | --- |
| Engine | `/opt/universal-streambot/engine.py` |
| yt-dlp | `/opt/universal-streambot/venv/bin/yt-dlp` |
| Deno | `/opt/universal-streambot/bin/deno` |
| Engine cache | `/var/cache/universal-streambot` |
| Engine credential | `/opt/universal-streambot/secret` |
| Optional YouTube cookie file | `/opt/universal-streambot/cookies.txt` |
| Source policy | `/opt/universal-streambot/approved-media.json` |
| Optional Deezer credential | `/opt/universal-streambot/deezer.arl` |
| Telegram worker and probe | `/opt/universal-streambot/telegram-preflight/` |
| Telegram worker state | `/var/lib/universal-streambot-telegram/` |
| Telegram socket | `/run/usb-telegram.sock` |
| SinusBot scripts | `/opt/sinusbot/scripts/` |

Create secrets locally, outside the checkout. The engine expects a 64-character lowercase hex secret shared with the plugin. Render the template using `tools/render_plugin.py` on a trusted local machine; the generated plugin is sensitive and must not enter Git. Grant access only to the engine and SinusBot service accounts as appropriate. Set explicit authorized TeamSpeak UIDs in the plugin configuration. An empty UID setting permits everyone.

The engine listens on loopback TCP 18765. The reference deployment has an `usb-egress.service` firewall guard and systemd sandboxing, including blocking local/private/reserved networks from the engine UID, allowing only necessary DNS and outbound web traffic. The Telegram socket unit and worker depend on that guard; do not remove their dependencies just to make the service start. The actual interface, UID and resolver configuration must be adapted and tested for each host. Do not deploy the supplied unit templates as a substitute for the missing egress policy.

The sample policy disables additional catalogs and uses no Telegram channel defaults. If authorized, copy the example to the engine's local policy path and populate your own source settings. The optional Deezer adapter expects a compatible locally provided executable at `/opt/godeez-test/godeez`; no executable is bundled, and availability/rights to full audio are not guaranteed. Spotify and Apple Music are metadata-only input sources. Keep credentials and session databases outside the repository. Never send or publish logs containing authentication paths or playback tickets.

## Local synthetic tests

From the repository root, with Python 3, Node.js, FFmpeg and ffprobe installed:

```sh
python3 test_quality.py
python3 test_multisource.py
PYTHONPATH=new python3 test_probe.py
node test_plugin.js
python3 test_telegram.py
python3 test_engine.py
```

Tests use fake credentials, fake provider responses and generated tones. A pass does not prove access to a real catalog or correct isolation on a fresh host. Some integration tests require local sockets and take time. The optional third-party display integration is not included in this snapshot.

## Restore notes

A complete restore requires local service definitions, host-specific firewall policy, dependencies, and separately protected operator credentials. Do not use the Git repository as a secret backup. For existing deployments, stop playback, verify the installed source version and back up configuration locally before applying changes. A generic upgrade/rollback installer is not part of this source-only snapshot.

## Snapshot qualification

On the source-export environment, Python compilation, JavaScript syntax, the plugin mock suite, Telegram preflight unit tests, Telegram socket/FFmpeg integration, source-policy/fallback tests and the bitrate selection test passed. The full HTTP regression run passed the metadata and fallback stages but reached the execution time limit before completion. Fresh-server deployment, real provider credentials, firewall setup and full rollback are not independently validated by this snapshot.
