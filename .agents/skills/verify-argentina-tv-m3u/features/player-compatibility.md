# Player compatibility (SS IPTV, VLC, mpv)

Player compatibility ensures `argentina.m3u` works primarily in SS IPTV on LG webOS (which prefers plain `#EXTINF` followed directly by the stream URL) while preserving VLC playback on CDNs that reject VLC's User-Agent and documenting the `--user-agent` flag for mpv.

## Sub-features

- `compat-ssiptv-plain-pairs` keeps `#EXTVLCOPT:http-user-agent` off channels that work with `VLC_UA`, preserving plain `#EXTINF` -> URL pairs for SS IPTV.
- `compat-vlc-segment-ua` adds `#EXTVLCOPT:http-user-agent` when a CDN accepts `VLC_UA` on `.m3u8` but rejects `VLC_UA` (for example HTTP 403) on `.ts` media segments.
- `compat-browser-mode` verifies channels under a browser User-Agent (`--ua-mode browser`), matching SS IPTV / webOS and `mpv --user-agent`.

## How to get to it (user POV)

- Load `argentina.m3u` directly in SS IPTV on LG webOS.
- Open `argentina.m3u` in VLC (which sends `VLC/3.0.24 LibVLC/3.0.24` unless `#EXTVLCOPT:http-user-agent` is present).
- Open `argentina.m3u` in `mpv` with `--user-agent="Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"`.

## Driving it with scripts/verify.py and scripts/build.py

Preconditions:

- Doctor check passed and `$PROOF_DIR` exists.
- `argentina.m3u` contains both `America TV` (segment-level VLC UA block) and `El Trece` (plain `#EXTINF` -> URL control).

- **VLC mode (`m3u`) check.** Verify `#EXTVLCOPT` entries work under VLC UA behavior and no channel falls into `VLC_UA_REJECTED`. Run `python3 scripts/verify.py --ua-mode m3u --filter "^(America TV|El Trece)$" --duration 10 --json "$PROOF_DIR/compat-m3u.json"`. Both channels report `OK` and `counts["VLC_UA_REJECTED"] == 0`.
- **SS IPTV / browser mode check.** Verify the same channels under browser UA. Run `python3 scripts/verify.py --ua-mode browser --filter "^(America TV|El Trece)$" --duration 10 --json "$PROOF_DIR/compat-browser.json"`. Both channels report `OK`.
- **Builder segment-UA unit check.** Prove `ensure_vlc_user_agent()` in `scripts/build.py` adds `#EXTVLCOPT` to `America TV` (403 on `.ts` with `VLC_UA`) and does NOT add it to `El Trece`. Run `python3 -c 'import sys; sys.path.insert(0, "scripts"); import build; e=[{"name":"America TV","url":"https://prepublish.f.qaotic.net/a07/americahls-100056/playlist_720p.m3u8","opts":[],"attrs":{}},{"name":"El Trece","url":"https://livetrx01.vodgc.net/eltrecetv/index.m3u8","opts":[],"attrs":{}}]; n=build.ensure_vlc_user_agent(e, timeout=10, workers=2); print("added=", n, [(x["name"], len(x["opts"])) for x in e]); assert n==1 and len(e[0]["opts"])==1 and len(e[1]["opts"])==0'`. Output prints `added= 1 [('America TV', 1), ('El Trece', 0)]` and exits `0`.
- **Proof of minimal `#EXTVLCOPT` footprint.** Count overrides in `argentina.m3u`. Run `printf "channels=%s extvlcopt=%s\n" "$(grep -c '^#EXTINF' argentina.m3u)" "$(grep -c '^#EXTVLCOPT:' argentina.m3u)" | tee "$PROOF_DIR/compat-counts.txt"`. Most channels remain plain `#EXTINF` -> URL pairs.

## Gotchas

- `mpv` ignores per-entry `#EXTVLCOPT` lines; always pass `--user-agent` when testing `mpv` directly.
- Non-`.m3u8` URLs (such as `primexclusive.day` raw MPEG-TS streams for `La Nación +`, `TNT Sports Premium`, `Canal 10 Córdoba`, `SyFy`) decode cleanly in `ffmpeg`/VLC, but SS IPTV on LG webOS depends on the TV's native player accepting raw MPEG-TS over HTTPS.
- Never add `#EXTVLCOPT:http-user-agent` globally to all entries; strict SS IPTV parsers can skip entries with non-standard directives between `#EXTINF` and the URL.
