# Playlist build and refresh

Playlist build refreshes `argentina.m3u` from all configured public Argentine IPTV sources (iptv-org, m3u.cl, Xuper Tigre, La Lindilla, bundled snapshots, and `EXTRA_BLOCKS`), keeping only streams that pass HTTP, `ffprobe`, and HLS throughput checks, deduplicating by URL and channel name, and applying minimal VLC User-Agent overrides.

## Sub-features

- `build-fetch-and-merge` fetches all upstream playlists (tolerating a warning if La Lindilla or Tigre is unreachable) and merges duplicates by `stream_key` and `name_key`.
- `build-three-stage-filter` filters candidates through `probe_http`, `probe_ffprobe`, and `probe_hls_throughput`.
- `build-header-hygiene` strips unneeded custom headers (`strip_unneeded_headers`) and restores `#EXTVLCOPT:http-user-agent` only where `VLC_UA` fails on playlist or HLS `.ts` segment (`ensure_vlc_user_agent`).

## How to get to it (user POV)

- Run `python3 scripts/build.py` from the repository root to regenerate `argentina.m3u`.
- Run `python3 scripts/build.py --help` to inspect worker and timeout tuning flags.

## Driving it with scripts/build.py

Preconditions:

- Doctor check passed and `$PROOF_DIR` exists.
- Working tree is clean (or you are intentionally refreshing `argentina.m3u`), because `scripts/build.py` overwrites `argentina.m3u` in place.

- **Full rebuild.** Run `python3 scripts/build.py 2>&1 | tee "$PROOF_DIR/build.log"`. Output prints fetch counts per source (including `fetched lindilla`), `http check`, `ffprobe check`, `hls throughput check`, `merged`, header strip/add counts, and `wrote .../argentina.m3u`, exiting `0`.
- **Diff and count check.** Inspect what changed. Run `git diff --stat argentina.m3u && grep -c '^#EXTINF' argentina.m3u`. `argentina.m3u` starts with `#EXTM3U` and contains valid `#EXTINF` entries.
- **Post-build real-decode proof.** Verify the generated playlist with `scripts/verify.py`. Run `python3 scripts/verify.py --filter "^(America TV|El Trece|Telefe|TN|La Nación \+|Aspen 102\.3)$" --duration 15 --json "$PROOF_DIR/post-build.json"`. Output proves regenerated entries actually decode continuously in real time.

## Gotchas

- `scripts/build.py` overwrites `argentina.m3u` directly; never run it if you only need a read-only check (use `scripts/verify.py` instead).
- A full `scripts/build.py` run fetches live third-party playlists and probes hundreds of streams, taking several minutes.
- `probe_hls_throughput` in `scripts/build.py` checks only the lowest-bandwidth HLS variant's latest segment and skips non-HLS streams; always follow a build with `scripts/verify.py` to catch mid-stream stalls or non-HLS regressions.
