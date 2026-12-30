# Argentina TV M3U

Merged playlist of working Argentine TV channels from two public sources:

- [iptv-org Argentina](https://iptv-org.github.io/iptv/countries/ar.m3u)
- [m3u.cl Argentina](https://m3u.cl/lista/AR.m3u) (channels tagged `| AR` only)

The generated list contains only channels that passed two checks when built:

1. HTTP: the URL answers 2xx and returns a valid HLS playlist or media stream.
2. `ffprobe`: the stream actually opens and exposes at least one stream
   (this filters playlists whose variants or segments are dead/geo-blocked).

Duplicates are merged by normalized URL and channel name. At the time of the
last build the playlist had **174 channels** (121 General, plus News, Sports,
Music, Kids, Movies, Religion, etc.).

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

- `argentina.m3u` — generated playlist (174 channels at last build)
- `scripts/build.py` — fetch, validate, merge and write the playlist

## Notes

- Some entries keep `#EXTVLCOPT` headers (`http-user-agent`, `http-referrer`)
  and matching `EXTINF` attributes when the source requires them.
- `tvg-id` and `tvg-logo` come from the original sources.
- This repository only links to publicly available third-party streams; it does
  not host or rebroadcast content. Availability and legality depend on the
  original providers.
