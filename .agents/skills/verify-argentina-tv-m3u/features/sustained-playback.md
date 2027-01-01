# Sustained playback stability

Sustained playback verification proves that channels in `argentina.m3u` not only open, but decode continuously at real-time speed without stalls, buffering, early disconnects, or segment HTTP errors across HLS, direct MPEG-TS, and audio-only radio streams.

## Sub-features

- `playback-hls-video` decodes live HLS video+audio streams continuously for the target duration with `max_stall_s <= max_stall` and `play_ratio >= 0.85`.
- `playback-direct-stream` decodes non-HLS streams (HTTPS raw MPEG-TS and direct HTTP streams) continuously without stalls.
- `playback-radio-audio` decodes audio-only radio streams (`Radio` group) continuously without requiring a video stream.
- `playback-json-report` writes per-channel metrics (`startup_s`, `decoded_s`, `play_wall_s`, `max_stall_s`, `status`) to a JSON artifact.

## How to get to it (user POV)

- Run `python3 scripts/verify.py` against `argentina.m3u` for a full sweep.
- Run `python3 scripts/verify.py --filter "<regex>" --duration <sec>` for a targeted subset of channels.
- Run `python3 scripts/verify.py --group "<group>" --duration <sec>` for a single category such as `Deportes` or `Noticias`.

## Driving it with scripts/verify.py

Preconditions:

- Doctor check passed and `$PROOF_DIR` exists.
- Network has live access from Argentina.

- **Targeted multi-format stability check.** Exercise HLS (`America TV`, `El Trece`, `TN`), direct MPEG-TS (`La Nación +`), direct HTTP (`Telefe`), and audio-only radio (`Aspen 102.3`). Run `python3 scripts/verify.py --filter "^(America TV|El Trece|Telefe|TN|La Nación \+|Aspen 102\.3)$" --duration 15 --json "$PROOF_DIR/sustained.json"`. Each working channel prints `[OK ]` with `dec>=15.0/15s`, `wall~15s`, and `stall<=4.00s`; exit code is `0` when all checked channels are `OK` or `1` if any channel reports `STUTTER`, `VLC_UA_REJECTED`, or `FAIL`.
- **Category check.** Exercise a group filter. Run `python3 scripts/verify.py --group "Radio" --duration 10 --json "$PROOF_DIR/radio.json"`. Only `Radio` channels run and decode audio streams without requiring video codecs.
- **Proof inspection.** Confirm the JSON artifact exists and contains structured metrics. Run `python3 -c 'import json, os; d=json.load(open(os.environ["PROOF_DIR"]+"/sustained.json")); print(d["total"], d["counts"], d["startup_median_s"], d["worst_stall_s"])'`. Output prints the exact channel count, status breakdown, median startup, and worst stall.

## Gotchas

- `scripts/verify.py` decodes without `-re` and measures real playback buffer underrun (`wall_elapsed - decoded_s`) with a default `--max-stall 12.0` threshold (above HLS segment cadences up to 10-11s such as `Misiones Cuatro`). Using `-re` causes false-positive `STUTTER` reports on healthy HLS streams whose segment fetch takes ~2s (such as `Bragado TV`) because `-re` blocks segment `N+1` from downloading until segment `N` finishes playing, unlike VLC or SS IPTV prefetching.
- Live streams can have non-zero initial PTS offsets (for example `6.08s` on `El Trece`). Never replace `scripts/verify.py`'s `out_time_us` delta tracking with `ffmpeg -t`.
- Third-party IPTV streams fluctuate over time. A `STUTTER` with `ratio < 0.85x` (such as `0.80x` on a throttled sports server) is a real buffering signal, not a script bug.
