#!/usr/bin/env python3
"""Build a merged, working-channels-only Argentine IPTV playlist.

Sources:
  - https://iptv-org.github.io/iptv/countries/ar.m3u
  - https://m3u.cl/lista/AR.m3u (channels tagged "| AR" only)
  - Xuper Tigre live list and bundled snapshot (sources/tigre-argentina.m3u)
  - La Lindilla (frantdse) public Argentine playlist
  - Extra channel snapshot: sources/argentina-extra.m3u
  - Extra validated entries (commented in EXTRA_BLOCKS)

Every stream is checked in two stages:
  1. HTTP: the playlist/stream URL must answer 2xx and return valid HLS or media.
  2. ffprobe: the stream must actually open and expose at least one stream
     (this catches playlists whose variants/segments are dead or geo-blocked).
  3. HLS throughput: for HLS playlists, the latest media segment must return
     HTTP 200/206 within its own segment duration (<= 1.0x real-time), filtering
     throttled/stalling servers without touching raw MPEG-TS streams.

Duplicates are removed by normalized URL and by normalized channel name.
The result is written to ../argentina.m3u.

Requirements: python3, curl, ffprobe (ffmpeg).
"""

import argparse
import re
import subprocess
import sys
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "argentina.m3u"

SOURCES = {
    "iptv-org": "https://iptv-org.github.io/iptv/countries/ar.m3u",
    "m3u.cl": "https://m3u.cl/lista/AR.m3u",
}

# Xuper Tigre list used by the Super TV app: lista.txt points to one or more
# M3U playlists (currently rata.m3u).
TIGRE_INDEX_URL = "https://raw.githubusercontent.com/compunilla/Tigre/refs/heads/main/lista.txt"
TIGRE_BACKUP = ROOT / "sources" / "tigre-argentina.m3u"
EXTRA_BACKUP = ROOT / "sources" / "argentina-extra.m3u"

# La Lindilla (formerly "Lista M3U Vitile"), a public Argentine playlist
# announced on Reddit (r/BuenosAires, r/ArgentinaIPTV). The repository was
# renamed once, so a failed fetch is only a warning and never aborts the build.
LINDILLA_URL = (
    "https://raw.githubusercontent.com/frantdse/Lista-La-Lindilla/refs/heads/main/lista.m3u"
)

# Extra channels from other public playlists, validated like every other
# source. La Nación + (LN+) stream taken from the public list at
# https://github.com/cocojhalex/streamchannels (verified working 2026-12-30).
# Same source: missing Argentine channels from its ARGENTINA group and its
# "ARG |" sports channels (verified working 2026-12-30; the build re-checks
# every stream and drops any that stop working).
EXTRA_BLOCKS = [
    """#EXTINF:-1 tvg-id="LaNacionPlus.ar" tvg-name="La Nación +" tvg-logo="https://i.imgur.com/vJYzGt1.png" group-title="Noticias",La Nación +
https://primexclusive.day:443/1444576/5450985/13662
""",
    """#EXTINF:-1 tvg-name="Canal 10 Córdoba" tvg-logo="http://dnslivetv.online:80/images/HM3xx55KZnCUdlPuNC1k2CQmSialG6ZFMmnpVE7A3yr_bvIh6r8AdydqEoG338ZwXPT2cA0JaBpaiE9grOVWoQ.png" group-title="General",Canal 10 Córdoba
https://primexclusive.day:443/1444576/5450985/249548
""",
    """#EXTINF:-1 tvg-id="ElTreceInternacionalLatinAmerica.ar@SD" tvg-name="El Trece Internacional" tvg-logo="https://archive.org/download/LatGoABCDE/29-Trece.png" group-title="General",El Trece Internacional
https://primexclusive.day:443/1444576/5450985/26481
""",
    """#EXTINF:-1 tvg-name="RTN Neuquén" tvg-logo="http://www.rtnweb.gob.ar/wp-content/uploads/2017/04/LOGO-RTN-Web.png" group-title="General",RTN Neuquén
http://media.neuquen.gov.ar/rtn/television/chunklist_w1330236482.m3u8
""",
    """#EXTINF:-1 tvg-id="TNT SPORTS PREMIUM.ar" tvg-name="TNT Sports Premium" tvg-logo="https://i.ibb.co/LS0RJrh/tnt-sports-ar.png" group-title="Deportes",TNT Sports Premium
https://primexclusive.day:443/1444576/5450985/17170
""",
    """#EXTINF:-1 tvg-id="TYCINUH" tvg-name="TyC Sports Internacional" tvg-logo="https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcQCOlEwKbzKhfditqSS_Y0cwJzGzNyCzZKydypjAlmMuekXiLSXno-HTE83SAbh7o0LDg" group-title="Deportes",TyC Sports Internacional
https://primexclusive.day:443/1444576/5450985/17174
""",
    """#EXTINF:-1 tvg-id="DT2SPT" tvg-name="Directv Sports Plus" tvg-logo="https://upload.wikimedia.org/wikipedia/commons/thumb/b/be/DirecTV_Sports%2B_Latin_America_%282018%29.png/1200px-DirecTV_Sports%2B_Latin_America_%282018%29.png" group-title="Deportes",Directv Sports Plus
https://primexclusive.day:443/1444576/5450985/16274
""",
    """#EXTINF:-1 tvg-id="Syfy.ar" tvg-name="SyFy" tvg-logo="https://i.ibb.co/QccY2pW/syfy.png" group-title="Series",SyFy
https://primexclusive.day:443/1444576/5450985/13939
""",
    # Free-TV/IPTV Argentina list (also used by LuaTV); +Perfil verified 2026-12-30.
    """#EXTINF:-1 tvg-id="MasPerfil.ar" tvg-name="+Perfil" tvg-logo="https://i.imgur.com/3wZdPwN.png" group-title="Noticias",+Perfil
https://unlimited1-us.dps.live/perfiltv/perfiltv.smil/perfiltv/livestream2/chunks.m3u8
""",
    # Misiones province channels from official broadcaster players (verified 2026-12-30).
    """#EXTINF:-1 tvg-id="DoceMisiones.ar" tvg-name="Canal 12 Misiones" tvg-logo="https://i.imgur.com/agVTEeO.png" group-title="General",Canal 12 Misiones
https://g4.proy-hor.transport.edge-access.net/a14/ngrp:c12_live01-100129_all/c12_live01-100129_720p.m3u8
""",
    """#EXTINF:-1 tvg-name="Canal 9 Norte Misionero" tvg-logo="https://nortemisionero.com.ar/wp-content/uploads/2022/06/logonorte200.png" group-title="General",Canal 9 Norte Misionero
https://panel.host-live.com:443/hls/8076/8076.m3u8
""",
    """#EXTINF:-1 tvg-name="CVI Canal 5 Iguazú" tvg-logo="https://cvinoticias.com/wp-content/uploads/2022/11/cropped-cropped-logo-cvi-blanco-solo-1-192x192.png" group-title="General",CVI Canal 5 Iguazú
https://panel.host-live.com:443/hls/8078/8078.m3u8
""",
    # Cable / International channels from radiosargentina.com.ar/TVAR.m3u (verified 2027-01-01).
    """#EXTINF:-1 tvg-name="AMC" tvg-logo="https://radiosargentina.com.ar/png/VI---AMC.png" group-title="Cine",AMC
https://amc-amcespanol-1-us.vizio.wurl.tv/playlist.m3u8
""",
    """#EXTINF:-1 tvg-name="Bloomberg" tvg-logo="https://radiosargentina.com.ar/png/VIBLOOMB.png" group-title="Noticias",Bloomberg
https://bloomberg.com/media-manifest/streams/us.m3u8
""",
    """#EXTINF:-1 tvg-name="TVE 24h" tvg-logo="https://radiosargentina.com.ar/png/VITVE24h.png" group-title="Noticias",TVE 24h
https://ztnr.rtve.es/ztnr/1694255.m3u8
""",
    """#EXTINF:-1 tvg-name="NHK World" tvg-logo="https://radiosargentina.com.ar/png/VI---NHK.png" group-title="Noticias",NHK World
https://media-osa.hls.nhkworld.jp/hls/w/live/master.m3u8
""",
    """#EXTINF:-1 tvg-name="Galicia TV" tvg-logo="https://radiosargentina.com.ar/png/VIGALICI.png" group-title="General",Galicia TV
https://crtvg-europa.flumotion.cloud/playlist_dvr.m3u8
""",
    """#EXTINF:-1 tvg-name="Fashion TV" tvg-logo="https://radiosargentina.com.ar/png/VI---FTV.png" group-title="Estilo de vida",Fashion TV
https://edge-fast3.evrideo.tv/bfdbb576-83f7-11f0-9f89-0200170e3e04_1000028043_HLS/manifest.m3u8
""",
    """#EXTINF:-1 tvg-name="AN24 TV" tvg-logo="https://radiosargentina.com.ar/png/VIALERTN.png" group-title="Noticias",AN24 TV
https://media.cdnvid.com/public/an24tv.m3u8
""",
]

SOURCE_RANK = {
    "iptv-org": 3,
    "tigre": 2,
    "tigre-backup": 1,
    "extra-backup": 1,
    "lindilla": 1,
    "m3u.cl": 0,
    "extra": 4,
}

DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)
VLC_UA = "VLC/3.0.24 LibVLC/3.0.24"

GROUP_MAP = {
    "general": "General",
    "news": "Noticias",
    "sports": "Deportes",
    "music": "Música",
    "entertainment": "Entretenimiento",
    "movies": "Cine",
    "series": "Series",
    "animation": "Infantil",
    "kids": "Infantil",
    "religious": "Religión",
    "culture": "Cultura",
    "documentary": "Documentales",
    "lifestyle": "Estilo de vida",
    "education": "Educación",
    "cooking": "Cocina",
    "comedy": "Comedia",
    "classic": "Clásicos",
    "outdoor": "Aire libre",
    "weather": "Clima",
    "family": "Familia",
    "undefined": "General",
    # Spanish group names (Xuper Tigre list)
    "deportes": "Deportes",
    "noticias": "Noticias",
    "cine y series": "Cine",
    "series 24/7": "Series",
    "infantiles": "Infantil",
    "documentales": "Documentales",
    "música": "Música",
    "musica": "Música",
    "canales de aire": "General",
    "canales regionales y locales": "General",
    "otros canales": "General",
    # Canonical Spanish group names
    "entretenimiento": "Entretenimiento",
    "cine": "Cine",
    "infantil": "Infantil",
    "cultura": "Cultura",
    "estilo de vida": "Estilo de vida",
    "aire libre": "Aire libre",
    # La Lindilla group names
    "general/abierta": "General",
    "amigis": "General",
    "variedad": "Entretenimiento",
    "radios": "General",
}

GROUP_ORDER = [
    "General", "Noticias", "Deportes", "Música", "Entretenimiento", "Cine",
    "Series", "Infantil", "Religión", "Cultura", "Documentales", "Cocina",
    "Comedia", "Clásicos", "Estilo de vida", "Educación", "Aire libre",
    "Clima", "Familia", "Radio",
]

# Explicit overrides for channels misclassified by their highest-ranked upstream source.
GROUP_OVERRIDES = {
    "canal 13 jujuy": "General",
}

ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8-sig", "replace")


def strip_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )


def clean_name(name: str) -> str:
    s = name.strip()
    s = re.sub(r"^[^\w+(]+", "", s)
    s = re.sub(r"^P3\s*-\s*", "", s, flags=re.I)
    s = re.sub(r"^24/7\s*\|\s*", "", s)
    s = re.sub(r"\s*\|\s*[A-Z]{2}\s*$", "", s)
    s = s.replace("✪", " ")
    while True:
        new = re.sub(r"\s*(\([^)]*\)|\[[^\]]*\])\s*$", "", s)
        if new == s:
            break
        s = new
    s = re.sub(r"\s+(HD|SD|FHD|UHD|4K|OP)$", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" -")


NAME_ALIASES = {
    "ln": "la nacion",
    # P3 backup ESPN feed duplicates the main ESPN channel.
    "espn lat": "espn",
    # La Lindilla lists El Nueve as "Canal 9" and TV Pública as "Canal Siete".
    "canal 9": "el nueve",
    "canal siete": "tv publica",
}


def name_key(name: str) -> str:
    s = strip_accents(clean_name(name)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"\b(argentina)(hd|sd|fhd|uhd|4k)\b", r"\1 \2", s)
    while True:
        new = re.sub(
            r"\s+(sd|hd|full hd|fhd|uhd|4k|latin|ar|argentina|tv)$", "", s
        )
        if new == s:
            break
        s = new
    return NAME_ALIASES.get(s, s)


def map_group(group: str) -> str:
    for part in (group or "").split(";"):
        mapped = GROUP_MAP.get(part.strip().lower())
        if mapped:
            return mapped
    return "General"


def parse_m3u(text: str, source: str) -> list[dict]:
    lines = [line.rstrip("\r") for line in text.splitlines()]
    entries = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line.startswith("#EXTINF"):
            i += 1
            continue
        attrs = dict(ATTR_RE.findall(line))
        raw_name = line.rsplit(",", 1)[-1].strip() if "," in line else ""
        opts = []
        i += 1
        while i < len(lines):
            current = lines[i].strip()
            if not current:
                i += 1
                continue
            if current.startswith("#EXTVLCOPT:"):
                opts.append(current.split(":", 1)[1])
                i += 1
                continue
            if current.startswith("#"):
                i += 1
                continue
            url = current
            i += 1
            break
        else:
            continue
        if source == "m3u.cl" and not re.search(r"\|\s*AR\s*$", raw_name):
            continue
        entries.append({
            "source": source,
            "attrs": attrs,
            "raw_name": raw_name,
            "name": clean_name(raw_name),
            "group": map_group(attrs.get("group-title", "")) if source != "m3u.cl" else "General",
            "url": url,
            "opts": opts,
        })
    return entries


def collect_headers(entry: dict) -> dict:
    headers = {}
    for opt in entry.get("opts", []):
        if "=" not in opt:
            continue
        key, value = opt.split("=", 1)
        kl = key.lower()
        if kl == "http-user-agent":
            headers["User-Agent"] = value
        elif kl == "http-referrer":
            headers["Referer"] = value
        elif kl == "http-header" and ":" in value:
            hk, hv = value.split(":", 1)
            headers[hk.strip()] = hv.strip()
    attrs = entry.get("attrs", {})
    if attrs.get("http-user-agent"):
        headers.setdefault("User-Agent", attrs["http-user-agent"])
    if attrs.get("http-referrer"):
        headers.setdefault("Referer", attrs["http-referrer"])
    headers.setdefault("User-Agent", DEFAULT_UA)
    return headers


def curl_header_args(entry: dict) -> list[str]:
    headers = collect_headers(entry)
    args = ["-A", headers["User-Agent"]]
    if "Referer" in headers:
        args += ["-e", headers["Referer"]]
    for key, value in headers.items():
        if key not in ("User-Agent", "Referer"):
            args += ["-H", f"{key}: {value}"]
    return args


def probe_http(
    entry: dict,
    timeout: int = 10,
    use_custom_headers: bool = True,
    user_agent: str | None = None,
) -> tuple[bool, str]:
    if user_agent is not None:
        header_args = ["-A", user_agent]
    elif use_custom_headers:
        header_args = curl_header_args(entry)
    else:
        header_args = ["-A", DEFAULT_UA]
    cmd = [
        "curl", "-sSL", "--compressed", "--max-time", str(timeout), "--connect-timeout", "6",
        "--max-filesize", "131072", "-i",
    ] + header_args + [entry["url"]]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 5)
    except subprocess.TimeoutExpired:
        return False, "timeout"
    raw = proc.stdout
    if not raw:
        return False, f"empty rc={proc.returncode}"
    matches = list(re.finditer(rb"(?m)^HTTP/\S+\s+(\d{3})", raw))
    if not matches:
        return False, "no status line"
    match = matches[-1]
    status = int(match.group(1))
    block = raw[match.start():]
    sep = b"\r\n\r\n" if b"\r\n\r\n" in block else b"\n\n"
    if sep not in block:
        return False, f"no headers http={status}"
    head, body = block.split(sep, 1)
    if status < 200 or status >= 300:
        return False, f"http {status}"
    head_txt = head.decode("latin1", "ignore")
    ct_match = re.search(r"(?im)^content-type:\s*(.+)$", head_txt)
    ct = ct_match.group(1).strip().lower() if ct_match else ""
    body = body.lstrip(b"\xef\xbb\xbf \t\r\n")
    if body.startswith(b"#EXTM3U") or b"#EXT-X-" in body[:4096]:
        if (
            b"#EXT-X-STREAM-INF" in body[:16384]
            or b"#EXTINF" in body[:16384]
            or b"#EXT-X-TARGETDURATION" in body[:16384]
        ):
            return True, f"hls {ct}"
        return False, f"hls-invalid {ct}"
    if "html" in ct or body[:200].lower().startswith((b"<!doctype", b"<html")):
        return False, f"html {ct}"
    if "video/" in ct or "mpegts" in ct or "octet-stream" in ct or len(body) > 1024:
        return True, f"direct {ct}"
    return False, f"unknown {ct} {body[:40]!r}"


def ffprobe_args(entry: dict) -> list[str]:
    headers = collect_headers(entry)
    args = ["-user_agent", headers["User-Agent"]]
    if "Referer" in headers:
        args += ["-referer", headers["Referer"]]
    extra = [f"{k}: {v}" for k, v in headers.items() if k not in ("User-Agent", "Referer")]
    if extra:
        args += ["-headers", "\r\n".join(extra) + "\r\n"]
    return args


def probe_ffprobe(entry: dict, timeout: int = 12) -> tuple[bool, bool, str]:
    cmd = [
        "ffprobe", "-v", "error", "-rw_timeout", str(timeout * 1000000),
        "-show_entries", "stream=codec_type", "-of", "csv=p=0",
    ] + ffprobe_args(entry) + [entry["url"]]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 6)
    except subprocess.TimeoutExpired:
        return False, False, "timeout"
    types = [
        line.strip().lower()
        for line in proc.stdout.decode("utf-8", "replace").splitlines()
        if line.strip()
    ]
    if proc.returncode == 0 and types:
        return True, ("video" in types), ",".join(types)
    err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
    return False, False, (err[-1] if err else f"rc={proc.returncode}")


def fetch_playlist(
    entry: dict, url: str, timeout: int = 10, user_agent: str | None = None
) -> tuple[int, str, str]:
    marker = b"\n__EFFECTIVE_URL__:"
    header_args = (
        ["-A", user_agent] if user_agent is not None else curl_header_args(entry)
    )
    cmd = [
        "curl", "-sSL", "--compressed", "--max-time", str(timeout),
        "--connect-timeout", "6", "--max-filesize", "262144",
    ] + header_args + [
        "-w", "\n__EFFECTIVE_URL__:%{http_code} %{url_effective}",
        url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 4)
    except subprocess.TimeoutExpired:
        return 0, url, ""
    out = proc.stdout
    if marker not in out:
        return 0, url, ""
    body, tail = out.rsplit(marker, 1)
    parts = tail.decode("utf-8", "replace").strip().split(" ", 1)
    code = int(parts[0]) if parts[0].isdigit() else 0
    eff = parts[1] if len(parts) > 1 else url
    return code, eff, body.decode("utf-8", "replace")


def parse_lowest_variant_url(pl_text: str, base_url: str) -> str | None:
    lines = [line.strip() for line in pl_text.splitlines() if line.strip()]
    variants = []
    cur_bw = None
    for line in lines:
        if line.startswith("#EXT-X-STREAM-INF:"):
            m = re.search(r"BANDWIDTH=(\d+)", line)
            cur_bw = int(m.group(1)) if m else 10**12
        elif line.startswith("#"):
            continue
        elif cur_bw is not None:
            variants.append((cur_bw, urljoin(base_url, line)))
            cur_bw = None
    if not variants:
        return None
    variants.sort(key=lambda x: x[0])
    return variants[0][1]


def parse_latest_segment(pl_text: str) -> tuple[float, str] | None:
    lines = [line.strip() for line in pl_text.splitlines() if line.strip()]
    segs = []
    cur_dur = None
    for line in lines:
        if line.startswith("#EXTINF:"):
            m = re.match(r"#EXTINF:([0-9.]+)", line)
            cur_dur = float(m.group(1)) if m else None
        elif line.startswith("#"):
            continue
        elif cur_dur is not None:
            segs.append((cur_dur, line))
            cur_dur = None
    return segs[-1] if segs else None


def probe_hls_throughput(entry: dict, timeout: int = 12) -> tuple[bool, str]:
    """Reject HLS streams whose latest media segment cannot download in <= 1.0x real-time."""
    if not entry.get("_is_hls", True):
        return True, "non-hls"
    code, eff, text = fetch_playlist(entry, entry["url"], timeout=timeout)
    if code < 200 or code >= 300:
        return False, f"pl http {code}"
    stripped = text.lstrip("\ufeff \t\r\n")
    if not (stripped.startswith("#EXTM3U") or "#EXT-X-" in stripped[:4096]):
        return True, "non-hls"
    if "#EXT-X-STREAM-INF" in stripped:
        variant_url = parse_lowest_variant_url(stripped, eff)
        if not variant_url:
            return False, "no variant"
        code, eff, text = fetch_playlist(entry, variant_url, timeout=timeout)
        if code < 200 or code >= 300:
            return False, f"variant http {code}"
        stripped = text.lstrip("\ufeff \t\r\n")
    seg = parse_latest_segment(stripped)
    if not seg:
        return True, "no segments"
    dur, seg_uri = seg
    if dur <= 0:
        return True, "invalid duration"
    seg_url = urljoin(eff, seg_uri)
    cap = max(2.0, min(float(timeout), dur * 1.25 + 1.0))
    cmd = [
        "curl", "-sSL", "-o", "/dev/null",
        "--max-time", f"{cap:.2f}", "--connect-timeout", "5",
    ] + curl_header_args(entry) + [
        "-w", "%{http_code} %{time_total} %{size_download}",
        seg_url,
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=cap + 4)
    except subprocess.TimeoutExpired:
        return False, f"seg timeout dur={dur:.2f}s"
    wall = time.monotonic() - t0
    parts = proc.stdout.decode("utf-8", "replace").strip().split()
    if len(parts) != 3:
        return False, f"seg err rc={proc.returncode}"
    sc, t_total, size = int(parts[0]), float(parts[1]), int(parts[2])
    if sc not in (200, 206) or size <= 0:
        return False, f"seg http={sc} size={size} rc={proc.returncode}"
    elapsed = max(t_total, wall) if proc.returncode != 0 else t_total
    ratio = elapsed / dur
    ok = (proc.returncode == 0) and (elapsed <= dur)
    return ok, f"http={sc} size={size} t={elapsed:.2f}s dur={dur:.2f}s ratio={ratio:.2f}x"


def preferred_groups(entries: list[dict]) -> dict[str, str]:
    """Choose the authoritative group for each channel name across all sources.

    Ignores m3u.cl because it has no category metadata and maps everything to General.
    """
    best: dict[str, tuple[int, str]] = {}
    for entry in entries:
        if entry.get("source") == "m3u.cl":
            continue
        nk = name_key(entry["name"])
        rank = SOURCE_RANK.get(entry["source"], 0)
        if nk not in best or rank > best[nk][0]:
            best[nk] = (rank, entry["group"])
    groups = {nk: group for nk, (_, group) in best.items()}
    groups.update(GROUP_OVERRIDES)
    return groups


def canonical_url(url: str) -> str:
    url = re.sub(r"\?PlaylistM3UCL$", "", url)
    return re.sub(r"\?DVR=$", "?DVR", url)


def stream_key(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.endswith("bufaloweb.com"):
        m = re.match(
            r"^/(bufalo\d+)/(?:tracks-[^/]+/mono\.ts\.m3u8|index\.m3u8)$",
            parsed.path,
        )
        if m:
            return f"bufaloweb:{m.group(1)}"
    m = re.search(r"(/[^?]*smil:[^/?]+/playlist\.m3u8)", parsed.path, re.I)
    if m:
        return f"smil:{m.group(1).lower()}"
    return canonical_url(url)


def resolution(entry: dict) -> int:
    m = re.search(r"\((\d{3,4})[pi]\)", entry.get("raw_name", ""))
    return int(m.group(1)) if m else 0


def pick_best(candidates: list[dict]) -> dict:
    return max(
        candidates,
        key=lambda e: (
            SOURCE_RANK.get(e["source"], 0),
            e["url"].startswith("https://"),
            resolution(e),
            -len(e.get("opts", [])),
        ),
    )


def fetch_tigre_live() -> list[str]:
    """Resolve Xuper Tigre lista.txt (a list of M3U URLs) into M3U texts."""
    try:
        index_text = fetch(TIGRE_INDEX_URL)
    except Exception as exc:
        print(f"warning: could not fetch Xuper Tigre index: {exc}", file=sys.stderr)
        return []
    urls = [
        line.strip()
        for line in index_text.splitlines()
        if line.strip().startswith(("http://", "https://"))
    ]
    texts = []
    for url in urls:
        try:
            text = fetch(url)
        except Exception as exc:
            print(f"warning: could not fetch Xuper Tigre playlist {url}: {exc}", file=sys.stderr)
            continue
        if "#EXTINF" in text:
            texts.append(text)
    return texts


def dedupe(entries: list[dict]) -> list[dict]:
    by_url: dict[str, list[dict]] = {}
    for entry in entries:
        by_url.setdefault(stream_key(entry["url"]), []).append(entry)
    unique_urls = [pick_best(group) for group in by_url.values()]

    by_name: dict[str, list[dict]] = {}
    for entry in unique_urls:
        by_name.setdefault(name_key(entry["name"]), []).append(entry)
    return [pick_best(group) for group in by_name.values()]


def attr_escape(value: str) -> str:
    return str(value).replace('"', "'")


def has_custom_headers(entry: dict) -> bool:
    attrs = entry.get("attrs", {})
    return bool(
        entry.get("opts")
        or attrs.get("http-user-agent")
        or attrs.get("http-referrer")
    )


def strip_unneeded_headers(entries: list[dict], timeout: int = 10) -> int:
    """Drop #EXTVLCOPT and http-* attrs when a stream plays without them.

    Strict IPTV players such as SS IPTV on LG webOS ignore #EXTVLCOPT and can
    skip entries with non-standard directives between #EXTINF and the URL.
    """
    stripped = 0
    for entry in entries:
        if not has_custom_headers(entry):
            continue
        ok, _ = probe_http(entry, timeout, use_custom_headers=False)
        if ok:
            entry["opts"] = []
            entry["attrs"].pop("http-user-agent", None)
            entry["attrs"].pop("http-referrer", None)
            stripped += 1
    return stripped


def probe_segment_status(url: str, timeout: int, user_agent: str) -> int:
    cmd = [
        "curl", "-sSL", "-o", "/dev/null",
        "--max-time", str(timeout), "--connect-timeout", "5",
        "-r", "0-1023", "-A", user_agent, "-w", "%{http_code}", url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 4)
    except subprocess.TimeoutExpired:
        return 0
    raw = proc.stdout.decode("utf-8", "replace").strip()
    return int(raw) if raw.isdigit() else 0


def hls_needs_default_ua(entry: dict, timeout: int) -> bool:
    """Return True if an HLS variant or latest segment rejects VLC_UA but accepts DEFAULT_UA."""
    code, eff, text = fetch_playlist(entry, entry["url"], timeout=timeout, user_agent=VLC_UA)
    if code < 200 or code >= 300:
        def_code, _, _ = fetch_playlist(entry, entry["url"], timeout=timeout, user_agent=DEFAULT_UA)
        return 200 <= def_code < 300
    stripped = text.lstrip("\ufeff \t\r\n")
    if "#EXT-X-STREAM-INF" in stripped:
        variant_url = parse_lowest_variant_url(stripped, eff)
        if not variant_url:
            return False
        code, eff, text = fetch_playlist(entry, variant_url, timeout=timeout, user_agent=VLC_UA)
        if code < 200 or code >= 300:
            def_code, _, _ = fetch_playlist(entry, variant_url, timeout=timeout, user_agent=DEFAULT_UA)
            return 200 <= def_code < 300
        stripped = text.lstrip("\ufeff \t\r\n")
    seg = parse_latest_segment(stripped)
    if not seg:
        return False
    seg_url = urljoin(eff, seg[1])
    if probe_segment_status(seg_url, timeout, VLC_UA) in (200, 206):
        return False
    return probe_segment_status(seg_url, timeout, DEFAULT_UA) in (200, 206)


def ensure_vlc_user_agent(
    entries: list[dict], timeout: int = 10, workers: int = 16
) -> int:
    """Add #EXTVLCOPT:http-user-agent only when a CDN rejects VLC's User-Agent.

    Some CDNs (e.g. edge-access.net, sensa.com.ar) return HTTP 401/403/503 to
    VLC/3.x while serving 200 to browser/SmartTV User-Agents. Keeping this opt
    only on rejected streams preserves plain #EXTINF -> URL pairs everywhere else
    for strict players like SS IPTV on LG webOS.
    """
    candidates = [
        e for e in entries
        if not any(o.lower().startswith("http-user-agent=") for o in e.get("opts", []))
    ]
    by_host: dict[str, list[dict]] = {}
    for entry in candidates:
        host = (urlparse(entry["url"]).hostname or "").lower()
        by_host.setdefault(host, []).append(entry)

    def check_batch(batch: list[dict]) -> int:
        count = 0
        for item in batch:
            ok_vlc, info_vlc = probe_http(item, timeout, user_agent=VLC_UA)
            if ok_vlc:
                if info_vlc.startswith("hls ") and hls_needs_default_ua(item, timeout):
                    item.setdefault("opts", []).append(f"http-user-agent={DEFAULT_UA}")
                    count += 1
                continue
            ok_default, _ = probe_http(item, timeout, user_agent=DEFAULT_UA)
            if ok_default:
                item.setdefault("opts", []).append(f"http-user-agent={DEFAULT_UA}")
                count += 1
        return count

    added = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(check_batch, batch) for batch in by_host.values()]
        for future in as_completed(futures):
            added += future.result()
    return added


def render(entries: list[dict]) -> str:
    order = {name: idx for idx, name in enumerate(GROUP_ORDER)}
    entries.sort(
        key=lambda e: (
            order.get(e["group"], len(order)),
            strip_accents(e["name"]).lower(),
        )
    )
    lines = ["#EXTM3U"]
    for entry in entries:
        attrs = dict(entry.get("attrs", {}))
        attrs["tvg-name"] = entry["name"]
        attrs["group-title"] = entry["group"]
        ordered_keys = ["tvg-id", "tvg-name", "tvg-logo", "group-title"]
        keys = [k for k in ordered_keys if attrs.get(k)]
        keys += [
            k for k in attrs
            if k not in ordered_keys and k not in ("http-user-agent", "http-referrer")
        ]
        keys += [k for k in ("http-referrer", "http-user-agent") if attrs.get(k)]
        attr_text = " ".join(f'{k}="{attr_escape(attrs[k])}"' for k in keys)
        lines.append(f'#EXTINF:-1 {attr_text},{entry["name"]}')
        for opt in entry.get("opts", []):
            lines.append(f"#EXTVLCOPT:{opt}")
        lines.append(entry["url"])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=24)
    parser.add_argument("--http-timeout", type=int, default=10)
    parser.add_argument("--ffprobe-timeout", type=int, default=12)
    parser.add_argument("--throughput-timeout", type=int, default=12)
    parser.add_argument("--skip-ffprobe", action="store_true")
    parser.add_argument("--skip-throughput", action="store_true")
    args = parser.parse_args()

    parsed = []
    for source, url in SOURCES.items():
        text = fetch(url)
        entries = parse_m3u(text, source)
        print(f"fetched {source}: {len(entries)} entries")
        parsed += entries

    tigre_entries = 0
    for text in fetch_tigre_live():
        entries = parse_m3u(text, "tigre")
        tigre_entries += len(entries)
        parsed += entries
    print(f"fetched tigre (live): {tigre_entries} entries")

    try:
        lindilla_text = fetch(LINDILLA_URL)
    except Exception as exc:
        print(f"warning: could not fetch La Lindilla playlist: {exc}", file=sys.stderr)
    else:
        entries = parse_m3u(lindilla_text, "lindilla")
        print(f"fetched lindilla: {len(entries)} entries")
        parsed += entries

    if TIGRE_BACKUP.exists():
        entries = parse_m3u(TIGRE_BACKUP.read_text(encoding="utf-8-sig"), "tigre-backup")
        print(f"loaded tigre-backup: {len(entries)} entries")
        parsed += entries

    if EXTRA_BACKUP.exists():
        entries = parse_m3u(EXTRA_BACKUP.read_text(encoding="utf-8-sig"), "extra-backup")
        print(f"loaded extra-backup: {len(entries)} entries")
        parsed += entries

    for block in EXTRA_BLOCKS:
        entries = parse_m3u(block, "extra")
        print(f"loaded extra: {len(entries)} entries")
        parsed += entries

    authoritative_groups = preferred_groups(parsed)

    http_ok = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(probe_http, e, args.http_timeout): e for e in parsed}
        for future in as_completed(futures):
            entry = futures[future]
            try:
                ok, info = future.result()
            except Exception:
                ok, info = False, ""
            if ok:
                entry["_is_hls"] = info.startswith("hls ")
                http_ok.append(entry)
    print(f"http check: {len(http_ok)}/{len(parsed)} playable candidates")

    final = http_ok
    if not args.skip_ffprobe:
        working = []
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(probe_ffprobe, e, args.ffprobe_timeout): e for e in http_ok}
            for future in as_completed(futures):
                entry = futures[future]
                try:
                    ok, has_video, _ = future.result()
                except Exception:
                    ok, has_video = False, False
                if ok:
                    if not has_video and entry["group"] == "General":
                        entry["group"] = "Radio"
                    working.append(entry)
        final = working
        print(f"ffprobe check: {len(final)}/{len(http_ok)} actually streaming")

    if not args.skip_throughput:
        # Group by hostname so rate-limited CDNs (e.g. joy.nx-pc.edge-apps.net)
        # are probed sequentially instead of triggering concurrent 401 responses.
        by_host: dict[str, list[dict]] = {}
        for entry in final:
            host = (urlparse(entry["url"]).hostname or "").lower()
            by_host.setdefault(host, []).append(entry)

        def probe_host_batch(batch: list[dict]) -> list[dict]:
            passed = []
            for item in batch:
                try:
                    ok, _ = probe_hls_throughput(item, args.throughput_timeout)
                except Exception:
                    ok = False
                if ok:
                    passed.append(item)
            return passed

        fast = []
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(probe_host_batch, batch) for batch in by_host.values()]
            for future in as_completed(futures):
                fast.extend(future.result())
        print(f"hls throughput check: {len(fast)}/{len(final)} real-time")
        final = fast

    merged = dedupe(final)
    for entry in merged:
        nk = name_key(entry["name"])
        if nk in authoritative_groups and entry["group"] != "Radio":
            entry["group"] = authoritative_groups[nk]
    print(f"merged: {len(merged)} unique channels")

    stripped = strip_unneeded_headers(merged, args.http_timeout)
    if stripped:
        print(f"stripped unneeded custom headers from {stripped} channels")

    ua_added = ensure_vlc_user_agent(merged, args.http_timeout, args.workers)
    if ua_added:
        print(f"added VLC http-user-agent override to {ua_added} channels")

    OUT.write_text(render(merged), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
