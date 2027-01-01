# Argentina TV M3U

Merged playlist of working Argentine TV channels from the public lists used by
the Super TV app plus a public Argentine list:

- [iptv-org Argentina](https://iptv-org.github.io/iptv/countries/ar.m3u)
  (also the app's fallback `FALLBACK_M3U_URL`)
- [m3u.cl Argentina](https://m3u.cl/lista/AR.m3u) (channels tagged `| AR` only)
- [Xuper Tigre](https://raw.githubusercontent.com/compunilla/Tigre/refs/heads/main/lista.txt)
  live list resolved via `lista.txt` (the app's primary Argentina source)
- `sources/tigre-argentina.m3u` — snapshot of the app's bundled
  `catalog-backup/tigre-argentina.m3u` (includes sports, movies/series, kids,
  documentaries)
- `sources/argentina-extra.m3u` — curated snapshot of verified Argentine
  channels from public playlists
- Extra validated entries from other public lists (see `EXTRA_BLOCKS` in
  `scripts/build.py`), taken from
  [cocojhalex/streamchannels](https://github.com/cocojhalex/streamchannels):
  La Nación + (LN+), TNT Sports Premium, TyC Sports Internacional,
  Directv Sports Plus, Canal 10 Córdoba, El Trece Internacional, RTN Neuquén
  and SyFy; plus `+Perfil` from the Argentina group of
  [Free-TV/IPTV](https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8)
  (the curated list also used by LuaTV); plus the 3 Misiones channels
  (`Canal 12 Misiones`, `Canal 9 Norte Misionero`, `CVI Canal 5 Iguazú`) from
  official broadcaster players

The generated list contains only channels that passed three checks when built:

1. HTTP: the URL answers 2xx and returns a valid HLS playlist or media stream.
2. `ffprobe`: the stream actually opens and exposes at least one stream
   (this filters playlists whose variants or segments are dead/geo-blocked).
3. HLS throughput: for HLS playlists, the latest media segment downloads with
   HTTP 200/206 within its own segment duration (`<= 1.0x` real-time), filtering
   throttled or stalling servers while skipping raw MPEG-TS streams.

Duplicates are merged by normalized URL and channel name. At the time of the
last build the playlist had **274 channels** (137 General, 31 Cine, 22 Deportes,
17 Noticias, 11 Series, 10 Música, 10 Entretenimiento, 10 Infantil,
9 Documentales, 5 Religión, 5 Cultura, 2 Estilo de vida, 2 Aire libre,
1 Cocina, 1 Clásicos, 1 Educación).

The app's Magis provider (live TV catalog) is a dynamic, session-bound service
and is not a public M3U list, so it is not part of this playlist. The static
lists the app uses for Argentina (Xuper Tigre and the iptv-org fallback) are
included.

## Load on your TV

Use the raw M3U URL in your IPTV player (VLC, Tivimate, IPTV Smarters, Super TV,
etc.):

```
https://raw.githubusercontent.com/hbelardita/argentina-tv-m3u/main/argentina.m3u
```

Alternative CDN mirror (note: jsDelivr caches `@main` aggressively with
`s-maxage=43200` / `max-age=604800` and can serve an outdated playlist missing
recently added channels such as La Nación + or TN; prefer
`raw.githubusercontent.com` above, or purge the mirror after updates via
`https://purge.jsdelivr.net/gh/hbelardita/argentina-tv-m3u@main/argentina.m3u`):

```
https://cdn.jsdelivr.net/gh/hbelardita/argentina-tv-m3u@main/argentina.m3u
```

In Super TV: **Settings → Addons and sources → Add custom M3U list**, enter a
name and one of the URLs above.

In `mpv`, pass a browser `User-Agent` because `mpv` ignores per-entry
`#EXTVLCOPT` lines and CDNs such as `edge-access.net`, `joy.nx-pc.edge-apps.net`,
and `sensa.com.ar` reject `libmpv`:

```bash
mpv --user-agent="Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36" argentina.m3u
```

To make this permanent in `mpv`, add the same `user-agent="..."` line to
`~/.config/mpv/mpv.conf`.

## Refresh the list

Streams change and die over time. To rebuild locally:

```bash
python3 scripts/build.py
```

Requirements: `python3`, `curl`, `ffprobe` (from `ffmpeg`).

Then commit and push the updated `argentina.m3u`:

```bash
git add argentina.m3u
git commit -m "chore: refresh working channels"
git push
```

Tests run from the build machine's network (Argentina); channels that are
geo-blocked or temporarily down at build time are omitted. Re-running the
script from an Argentine connection refreshes the working set.

## Verify stream stability

Run `scripts/verify.py` to decode channels continuously with `ffmpeg` and detect
stalls, buffering, early disconnects, and User-Agent blocks.

Check a subset of channels for 20 seconds each:

```bash
python3 scripts/verify.py --filter "America|El Trece|Telefe|TN" --duration 20
```

Check every channel in `argentina.m3u`:

```bash
python3 scripts/verify.py
```

Simulate a browser or SS IPTV player on LG webOS (`--ua-mode browser`):

```bash
python3 scripts/verify.py --ua-mode browser
```

## Files

- `argentina.m3u` — generated playlist (274 channels at last build)
- `scripts/build.py` — fetch, validate, merge and write the playlist
- `scripts/verify.py` — verify sustained stream playback stability with `ffmpeg`
- `sources/tigre-argentina.m3u` — app bundled Tigre Argentina snapshot
- `sources/argentina-extra.m3u` — verified extra Argentine channels snapshot

## Notes

- `#EXTVLCOPT` lines and `http-user-agent`/`http-referrer` attributes are
  omitted whenever a stream responds normally without custom headers, so strict
  parsers like SS IPTV on LG webOS receive standard `#EXTINF` → URL pairs
  while keeping VLC compatibility.
- On LG webOS / SS IPTV, `La Nación +` (`primexclusive.day:443/.../13662`)
  redirects to HTTPS raw MPEG-TS (`video/mp2t`, no `.m3u8` extension) and `TN`
  (`dai.google.com/.../master.m3u8`) uses Google DAI dynamic redirects with
  `#EXT-X-DISCONTINUITY-SEQUENCE`. Both play cleanly in `ffprobe`/VLC; the
  `broker.cdn.rcs.net.ar` HLS backups for LN+ and El Trece currently time out
  after redirecting to `access.cdn.rcs.net.ar`.
- `tvg-id` and `tvg-logo` come from the original sources.
- This repository only links to publicly available third-party streams; it does
  not host or rebroadcast content. Availability and legality depend on the
  original providers.
