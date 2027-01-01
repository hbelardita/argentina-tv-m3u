---
name: verify-argentina-tv-m3u
description: "Verify live IPTV streams, sustained playback stability, and SS IPTV / VLC / mpv compatibility in argentina-tv-m3u. Use after changing scripts/build.py, scripts/verify.py, sources/, or argentina.m3u to prove streams actually decode without stalls or User-Agent rejections."
---

# Verify argentina-tv-m3u

Use this skill to prove changes in `argentina-tv-m3u` against real live streams before reporting done or committing. The primary user-facing artifact is `argentina.m3u`, consumed primarily in SS IPTV (LG webOS) and also in VLC and mpv.

Read [features/README.md](./features/README.md) before driving a check, then follow the matching feature recipe.

## Launch

This repo has no long-running server. Create an isolated proof directory for the run:

```bash
export RUN_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$"
export PROOF_DIR="/tmp/argentina-tv-m3u-verify-$RUN_ID"
mkdir -p "$PROOF_DIR"
```

Working directory must be the repository root containing `argentina.m3u`, `scripts/build.py`, and `scripts/verify.py`.

## Doctor

Run this read-only check first before any verification run:

```bash
python3 --version && curl --version | head -n 1 && ffprobe -version | head -n 1 && ffmpeg -version | head -n 1 && test -s argentina.m3u && test -x scripts/verify.py && test -x scripts/build.py && printf "channels=%s extvlcopt=%s\n" "$(grep -c '^#EXTINF' argentina.m3u)" "$(grep -c '^#EXTVLCOPT:' argentina.m3u)"
```

Expected: exit code `0`, all four tools present on `PATH`, `argentina.m3u` non-empty, `scripts/verify.py` and `scripts/build.py` executable, and non-zero channel count.

## Drive

Drive the repo through its CLI scripts from the repo root:

- **Sustained playback stability (targeted):**
  ```bash
  python3 scripts/verify.py --filter "^(America TV|El Trece|Telefe|TN|La Nación \+|Aspen 102\.3)$" --duration 15 --json "$PROOF_DIR/sustained.json"
  ```
- **SS IPTV / browser User-Agent simulation:**
  ```bash
  python3 scripts/verify.py --ua-mode browser --filter "^(America TV|El Trece|Telefe|TN)$" --duration 15 --json "$PROOF_DIR/browser.json"
  ```
- **Full playlist sweep (avoid running two sweeps concurrently from the same IP to prevent CDN rate-limiting on `joy.nx-pc.edge-apps.net` and `primexclusive.day`):**
  ```bash
  python3 scripts/verify.py --duration 15 --json "$PROOF_DIR/full.json"
  ```
- **VLC User-Agent HLS segment detection check (read-only against `scripts/build.py`):**
  ```bash
  python3 -c '
  import sys; sys.path.insert(0, "scripts"); import build
  entries = [
      {"name": "America TV", "url": "https://prepublish.f.qaotic.net/a07/americahls-100056/playlist_720p.m3u8", "opts": [], "attrs": {}},
      {"name": "El Trece", "url": "https://livetrx01.vodgc.net/eltrecetv/index.m3u8", "opts": [], "attrs": {}},
  ]
  added = build.ensure_vlc_user_agent(entries, timeout=10, workers=2)
  for e in entries:
      print(e["name"], e["opts"])
  assert added == 1 and len(entries[0]["opts"]) == 1 and len(entries[1]["opts"]) == 0
  print("PASS")
  '
  ```

## Evidence

Store all proof artifacts under `$PROOF_DIR` (`/tmp/argentina-tv-m3u-verify-$RUN_ID/`), outside the repository so `git status` remains clean.

Proof standards:
- Capture the exact command, stdout/stderr, exit code, and JSON report (`--json "$PROOF_DIR/<name>.json"`).
- Verify real media decoding (`decoded_s >= duration * 0.9`, `max_stall_s <= max_stall`, `play_ratio >= 0.85`). HTTP 200 on `.m3u8` or `ffprobe` metadata alone is not proof of playback.
- When verifying player compatibility, check both `m3u` mode (VLC behavior honoring `#EXTVLCOPT`) and `browser` mode (SS IPTV / `mpv --user-agent` behavior), and confirm `#EXTVLCOPT` count did not regress onto channels that work with plain `#EXTINF` -> URL pairs.
- If a check mutates `argentina.m3u` (such as `python3 scripts/build.py`), capture `git diff --stat` and `grep -c '^#EXTINF' argentina.m3u` alongside the post-build `verify.py` proof.
- Network note: streams are geo-targeted to Argentina and live third-party CDNs have transient variance. Record the exact run counts (`OK`, `STUTTER`, `VLC_UA_REJECTED`, `FAIL`) and never hide intermittent failures.

## Cleanup

`scripts/verify.py` terminates every `ffmpeg` child process it spawns (`SIGTERM`, then `SIGKILL` after 2s). No background daemon is started.

If you created temporary scratch files inside the repo, remove only those scratch files and never delete `$PROOF_DIR`:

```bash
git status -s
ls -la "$PROOF_DIR"
```

Confirm `$PROOF_DIR` still holds the JSON/log proof artifacts after cleanup.

## Helpers

All executable helpers live in `scripts/` and require no extra wrapper:
- `scripts/verify.py`: sustained playback stability and buffer-underrun checker with `--duration`, `--startup-timeout`, `--max-stall` (default `12.0s`), `--workers`, `--filter`, `--group`, `--ua-mode`, and `--json`.
- `scripts/build.py`: upstream playlist fetcher, validator (HTTP, `ffprobe`, HLS throughput, VLC UA segment check), deduplicator, and `argentina.m3u` writer.
