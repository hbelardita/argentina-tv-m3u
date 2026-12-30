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
  La Nación + (LN+), TNT Sports, TyC Sports Internacional, Directv Sports Plus,
  Canal 10 Córdoba, El Trece Internacional, RTN Neuquén, Canal 7 Catamarca and
  SyFy

The generated list contains only channels that passed two checks when built:

1. HTTP: the URL answers 2xx and returns a valid HLS playlist or media stream.
2. `ffprobe`: the stream actually opens and exposes at least one stream
   (this filters playlists whose variants or segments are dead/geo-blocked).

Duplicates are merged by normalized URL and channel name. At the time of the
last build the playlist had **281 channels** (135 General, 33 Cine, 23 Deportes,
16 Noticias, 14 Infantil, 11 Música, 11 Documentales, 10 Series,
9 Entretenimiento, 6 Religión, 5 Cultura, 2 Estilo de vida, 2 Aire libre).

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

Alternative CDN mirror:

```
https://cdn.jsdelivr.net/gh/hbelardita/argentina-tv-m3u@main/argentina.m3u
```

In Super TV: **Settings → Addons and sources → Add custom M3U list**, enter a
name and one of the URLs above.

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

## Files

- `argentina.m3u` — generated playlist (281 channels at last build)
- `scripts/build.py` — fetch, validate, merge and write the playlist
- `sources/tigre-argentina.m3u` — app bundled Tigre Argentina snapshot
- `sources/argentina-extra.m3u` — verified extra Argentine channels snapshot

## Notes

- Some entries keep `#EXTVLCOPT` headers (`http-user-agent`, `http-referrer`)
  and matching `EXTINF` attributes when the source requires them.
- `tvg-id` and `tvg-logo` come from the original sources.
- This repository only links to publicly available third-party streams; it does
  not host or rebroadcast content. Availability and legality depend on the
  original providers.
