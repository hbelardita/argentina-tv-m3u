# argentina-tv-m3u verification map

This directory is the maintained source for verifying the user-facing behavior of `argentina-tv-m3u`. Read this index before running checks, then follow the matching feature recipe.

## Baseline preconditions

- Run from the repository root containing `argentina.m3u`, `scripts/build.py`, and `scripts/verify.py`.
- Set `RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"` and `PROOF_DIR="/tmp/argentina-tv-m3u-verify-$RUN_ID"` and create `$PROOF_DIR`.
- Run the Doctor check from `SKILL.md` and require exit code `0` with `python3`, `curl`, `ffprobe`, and `ffmpeg` available.
- Run from an Argentine network connection; streams geo-blocked outside Argentina will fail regardless of playlist correctness.
- Do not run two full-list `scripts/verify.py` or `scripts/build.py` sweeps concurrently from the same IP.

## Driving conventions

- Treat every command as literal. Keep quoted regexes and flags unchanged.
- Always pass `--json "$PROOF_DIR/<feature>.json"` on `scripts/verify.py` runs so structured metrics survive the terminal scrollback.
- Keep `scripts/verify.py` runs read-only; never edit `argentina.m3u` to force a passing run without fixing the underlying cause in `scripts/build.py` or documenting the removal.
- Retain `$PROOF_DIR` artifacts after cleanup.

## Proof and skip reporting

- Record the exact command, stdout, stderr, exit code, and JSON path for each verified feature.
- Report exact counts (`OK`, `STUTTER`, `VLC_UA_REJECTED`, `FAIL`), startup median/p95, and worst stall observed.
- Never treat HTTP 200 on `.m3u8` or `ffprobe` metadata as proof of sustained playback.
- If a channel fails due to transient third-party CDN outage or geo-blocking, report the exact channel, URL, and error rather than silently dropping it from the report.
- Do not report a skipped feature or entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with <harness>` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [Sustained playback stability](./sustained-playback.md) covers continuous real-time decoding (`ffmpeg -re`), stall detection, throughput ratio, and JSON reporting across HLS, direct MPEG-TS, and audio-only radio streams.
- [Player compatibility (SS IPTV, VLC, mpv)](./player-compatibility.md) covers plain `#EXTINF` -> URL formatting for SS IPTV, minimal `#EXTVLCOPT:http-user-agent` overrides for CDNs rejecting VLC on playlists or `.ts` segments, and browser UA mode.
- [Playlist build and refresh](./playlist-build.md) covers regenerating `argentina.m3u` with `scripts/build.py` from all upstream sources (including La Lindilla), deduplication, and post-build verification.
