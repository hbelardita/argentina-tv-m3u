#!/usr/bin/env python3
"""Verify sustained playback stability for channels in an M3U playlist.

Decodes each channel with ffmpeg (`-progress pipe:1`) for a target media
duration instead of relying on `-t` (which breaks on live HLS streams with
non-zero initial PTS offsets) or single-segment probes. Detects startup
timeouts, mid-stream stalls, slow real-time ratios, HTTP segment errors, and
streams rejected under VLC's User-Agent.

Requirements: python3 (stdlib only), ffmpeg.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import selectors
import shutil
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PLAYLIST = ROOT / "argentina.m3u"

DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)
VLC_UA = "VLC/3.0.24 LibVLC/3.0.24"

ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')
STREAM_RE = re.compile(r"Stream #0:(\d+).*?:\s*(Video|Audio):\s*([a-zA-Z0-9_]+)")
RES_RE = re.compile(r"\b([1-9]\d{1,4}x[1-9]\d{1,4})\b")
MAPPING_RE = re.compile(r"Stream #0:(\d+)\s*->\s*#0:\d+")
HTTP_ERR_RE = re.compile(r"(HTTP error \d{3}[^\r\n]*|Server returned \d[^\r\n]*)", re.I)
NOISE_ERR_RE = re.compile(
    r"^(?:"
    r"Exiting normally, received signal|"
    r"Error closing progress log|"
    r"Opening '.*' for reading|"
    r"frame=\s*\d+|"
    r"size=|"
    r"PES packet size mismatch|"
    r"Packet corrupt|"
    r"corrupt input packet|"
    r"\[out#|"
    r"video:\d+|"
    r"audio:\d+"
    r")"
)


class ChannelStatus(str, Enum):
    OK = "OK"
    STUTTER = "STUTTER"
    VLC_UA_REJECTED = "VLC_UA_REJECTED"
    FAIL = "FAIL"


@dataclass(frozen=True)
class Channel:
    index: int
    name: str
    group: str
    url: str
    host: str
    opts: list[str]
    attrs: dict[str, str]


@dataclass
class ProbeResult:
    ok: bool
    startup_s: float
    decoded_s: float
    play_wall_s: float
    max_stall_s: float
    frames: int
    video_codec: str | None
    resolution: str | None
    audio_codec: str | None
    http_errors: list[str]
    error: str


@dataclass
class ChannelReport:
    index: int
    name: str
    group: str
    url: str
    host: str
    has_explicit_ua: bool
    status: ChannelStatus
    primary: ProbeResult
    browser_fallback: ProbeResult | None = None


@dataclass
class _StderrState:
    streams: dict[int, tuple[str, str, str | None]]
    mapped_indices: list[int]
    http_errors: list[str]
    last_error: str
    lock: threading.Lock

    @classmethod
    def empty(cls) -> _StderrState:
        return cls(
            streams={},
            mapped_indices=[],
            http_errors=[],
            last_error="",
            lock=threading.Lock(),
        )


def parse_playlist(path: Path) -> list[Channel]:
    """Parse an M3U file into typed Channel records."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    lines = [line.rstrip("\r") for line in text.splitlines()]
    channels: list[Channel] = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line.startswith("#EXTINF"):
            i += 1
            continue
        attrs = dict(ATTR_RE.findall(line))
        raw_name = line.rsplit(",", 1)[-1].strip() if "," in line else ""
        name = raw_name or attrs.get("tvg-name", "") or f"Channel {len(channels) + 1}"
        group = attrs.get("group-title", "").strip() or "General"
        opts: list[str] = []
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
        host = (urlparse(url).hostname or "").lower()
        channels.append(
            Channel(
                index=len(channels) + 1,
                name=name,
                group=group,
                url=url,
                host=host,
                opts=opts,
                attrs=attrs,
            )
        )
    return channels


def extract_headers(channel: Channel) -> tuple[str | None, str | None, dict[str, str]]:
    """Return (explicit_user_agent, referer, extra_headers) from channel metadata."""
    ua: str | None = None
    referer: str | None = None
    extra: dict[str, str] = {}
    for opt in channel.opts:
        if "=" not in opt:
            continue
        key, value = opt.split("=", 1)
        kl = key.strip().lower()
        if kl == "http-user-agent":
            ua = value
        elif kl == "http-referrer":
            referer = value
        elif kl == "http-header" and ":" in value:
            hk, hv = value.split(":", 1)
            extra[hk.strip()] = hv.strip()
    if ua is None and channel.attrs.get("http-user-agent"):
        ua = channel.attrs["http-user-agent"]
    if referer is None and channel.attrs.get("http-referrer"):
        referer = channel.attrs["http-referrer"]
    return ua, referer, extra


def select_primary_ua(channel: Channel, ua_mode: str) -> tuple[str, bool]:
    """Resolve (primary_user_agent, has_explicit_ua) for the requested UA mode."""
    explicit_ua, _, _ = extract_headers(channel)
    has_explicit_ua = explicit_ua is not None
    if ua_mode == "browser":
        return DEFAULT_UA, has_explicit_ua
    return (explicit_ua if explicit_ua is not None else VLC_UA), has_explicit_ua


def build_ffmpeg_command(
    channel: Channel,
    user_agent: str,
    startup_timeout: float,
) -> list[str]:
    """Build the ffmpeg command for sustained null-muxed decoding."""
    _, referer, extra = extract_headers(channel)
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "info",
        "-progress",
        "pipe:1",
        "-rw_timeout",
        str(int(max(1.0, startup_timeout) * 1_000_000)),
        "-user_agent",
        user_agent,
    ]
    if referer:
        cmd.extend(["-referer", referer])
    if extra:
        header_blob = "\r\n".join(f"{k}: {v}" for k, v in extra.items()) + "\r\n"
        cmd.extend(["-headers", header_blob])
    cmd.extend(["-i", channel.url, "-f", "null", "-"])
    return cmd


def _strip_ffmpeg_prefix(line: str) -> str:
    return re.sub(r"^\[[^\]]+\]\s*", "", line).strip()


def _parse_stderr_line(line: str, state: _StderrState) -> None:
    stripped = line.strip()
    if not stripped:
        return

    with state.lock:
        stream_match = STREAM_RE.search(stripped)
        if stream_match:
            idx = int(stream_match.group(1))
            kind = stream_match.group(2)
            codec = stream_match.group(3)
            res: str | None = None
            if kind == "Video":
                after_codec = stripped[stream_match.end():]
                res_match = RES_RE.search(after_codec)
                if res_match:
                    res = res_match.group(1)
            state.streams.setdefault(idx, (kind, codec, res))
            return

        map_match = MAPPING_RE.search(stripped)
        if map_match:
            idx = int(map_match.group(1))
            if idx not in state.mapped_indices:
                state.mapped_indices.append(idx)
            return

        http_match = HTTP_ERR_RE.search(stripped)
        if http_match:
            msg = http_match.group(1).strip()
            if msg not in state.http_errors:
                state.http_errors.append(msg)
            state.last_error = msg
            return

        clean = _strip_ffmpeg_prefix(stripped)
        if not clean or NOISE_ERR_RE.search(clean):
            return
        if any(
            token in clean.lower()
            for token in (
                "error",
                "failed",
                "invalid",
                "timed out",
                "timeout",
                "refused",
                "unreachable",
                "forbidden",
                "denied",
                "unable",
                "could not",
                "no route",
                "not found",
            )
        ):
            state.last_error = clean


def _drain_stderr(pipe: object, state: _StderrState) -> None:
    """Drain ffmpeg stderr continuously so its pipe buffer never blocks."""
    buf = ""
    try:
        while True:
            chunk = pipe.read(4096)  # type: ignore[attr-defined]
            if not chunk:
                break
            text = chunk.decode("utf-8", "replace")
            buf += text
            parts = re.split(r"[\r\n]+", buf)
            buf = parts.pop()
            for part in parts:
                _parse_stderr_line(part, state)
        if buf:
            _parse_stderr_line(buf, state)
    except OSError:
        pass


def _resolve_stream_info(state: _StderrState) -> tuple[str | None, str | None, str | None]:
    """Extract (video_codec, resolution, audio_codec) from parsed stderr metadata."""
    with state.lock:
        streams = dict(state.streams)
        mapped = list(state.mapped_indices)

    video_codec: str | None = None
    resolution: str | None = None
    audio_codec: str | None = None

    ordered_indices = mapped + [idx for idx in streams if idx not in mapped]
    for idx in ordered_indices:
        entry = streams.get(idx)
        if not entry:
            continue
        kind, codec, res = entry
        if kind == "Video" and video_codec is None:
            video_codec = codec
            resolution = res
        elif kind == "Audio" and audio_codec is None:
            audio_codec = codec
        if video_codec is not None and audio_codec is not None:
            break

    return video_codec, resolution, audio_codec


def _stop_process(proc: subprocess.Popen[bytes]) -> int:
    """Terminate ffmpeg cleanly, escalating to kill after 2s if needed."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                return -9
    return proc.returncode if proc.returncode is not None else 0


def _parse_int(value: str | None) -> int | None:
    if not value or value == "N/A":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def probe_stream(
    channel: Channel,
    user_agent: str,
    duration: float,
    startup_timeout: float,
    max_stall: float,
    stop_event: threading.Event | None = None,
) -> ProbeResult:
    """Run sustained ffmpeg null-decode on a single stream and classify stability."""
    cmd = build_ffmpeg_command(channel, user_agent, startup_timeout)
    t0 = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
        start_new_session=True,
    )
    assert proc.stdout is not None
    assert proc.stderr is not None

    stderr_state = _StderrState.empty()
    stderr_thread = threading.Thread(
        target=_drain_stderr,
        args=(proc.stderr, stderr_state),
        daemon=True,
    )
    stderr_thread.start()

    first_wall: float | None = None
    first_media_s = 0.0
    startup_s = 0.0
    last_advance_wall = t0
    last_wall: float | None = None
    last_media_s = 0.0
    last_frame = 0
    max_stall_s = 0.0
    tick: dict[str, str] = {}
    abort_error = ""
    completed = False

    sel = selectors.DefaultSelector()
    stdout_fd = proc.stdout.fileno()
    os.set_blocking(stdout_fd, False)
    sel.register(stdout_fd, selectors.EVENT_READ)

    buf = b""
    eof = False
    stall_abort_limit = max(max_stall * 2.0, 12.0)
    play_wall_limit = duration * 1.6 + 10.0

    try:
        while not eof and not completed and not abort_error:
            if stop_event is not None and stop_event.is_set():
                abort_error = "interrupted"
                break
            events = sel.select(timeout=0.25)
            now = time.monotonic()

            for key, _ in events:
                try:
                    chunk = os.read(key.fd, 4096)
                except BlockingIOError:
                    continue
                except OSError:
                    eof = True
                    break
                if not chunk:
                    eof = True
                    break
                buf += chunk
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    tick[k] = v
                    if k != "progress":
                        continue

                    out_us = _parse_int(tick.get("out_time_us"))
                    frame_val = _parse_int(tick.get("frame"))
                    frame = frame_val if frame_val is not None and frame_val >= 0 else last_frame
                    has_media = (out_us is not None and out_us > 0) or (frame > 0)

                    if first_wall is None:
                        if has_media:
                            first_wall = now
                            first_media_s = max(0.0, out_us / 1e6) if (out_us is not None and out_us > 0) else 0.0
                            startup_s = first_wall - t0
                            last_advance_wall = first_wall
                            last_wall = first_wall
                            last_media_s = first_media_s
                            last_frame = frame
                            max_stall_s = 0.0
                    else:
                        media_s = (
                            out_us / 1e6
                            if (out_us is not None and out_us >= 0)
                            else last_media_s
                        )
                        last_wall = now
                        decoded_now = max(0.0, last_media_s - first_media_s)
                        underrun = (now - first_wall) - decoded_now
                        if underrun > max_stall_s:
                            max_stall_s = underrun
                        if media_s > last_media_s + 0.01 or frame > last_frame:
                            last_advance_wall = now
                            last_media_s = media_s
                            last_frame = frame
                        if last_media_s - first_media_s >= duration:
                            completed = True
                            tick.clear()
                            break

                    tick.clear()

            if completed or eof:
                break

            now = time.monotonic()
            if first_wall is None:
                if now - t0 > startup_timeout:
                    abort_error = f"startup timeout ({startup_timeout:g}s)"
            else:
                decoded_now = max(0.0, last_media_s - first_media_s)
                underrun = (now - first_wall) - decoded_now
                if underrun > max_stall_s:
                    max_stall_s = underrun
                stall_elapsed = now - last_advance_wall
                if underrun > stall_abort_limit or stall_elapsed > max(stall_abort_limit, 15.0):
                    last_wall = now
                    abort_error = f"stalled for {max(underrun, stall_elapsed):.1f}s"
                elif now - first_wall > play_wall_limit:
                    last_wall = now
                    abort_error = f"playback wall timeout ({now - first_wall:.1f}s)"
    finally:
        sel.close()
        rc = _stop_process(proc)
        try:
            proc.stdout.close()
        except OSError:
            pass
        stderr_thread.join(timeout=2.0)
        try:
            proc.stderr.close()
        except OSError:
            pass

    video_codec, resolution, audio_codec = _resolve_stream_info(stderr_state)
    with stderr_state.lock:
        http_errors = list(stderr_state.http_errors)
        last_err = stderr_state.last_error

    if first_wall is None:
        err = abort_error or (http_errors[0] if http_errors else "") or last_err or f"ffmpeg rc={rc}"
        return ProbeResult(
            ok=False,
            startup_s=round(time.monotonic() - t0, 2),
            decoded_s=0.0,
            play_wall_s=0.0,
            max_stall_s=0.0,
            frames=0,
            video_codec=video_codec,
            resolution=resolution,
            audio_codec=audio_codec,
            http_errors=http_errors,
            error=err,
        )

    end_wall = last_wall if last_wall is not None else time.monotonic()
    play_wall_s = max(0.01, end_wall - first_wall)
    decoded_s = max(0.0, last_media_s - first_media_s)
    play_ratio = decoded_s / play_wall_s

    reasons: list[str] = []
    if decoded_s < duration * 0.9:
        reasons.append(f"short={decoded_s:.1f}s/{duration:g}s")
    if max_stall_s > max_stall:
        reasons.append(f"stall={max_stall_s:.1f}s")
    if play_ratio < 0.85:
        reasons.append(f"ratio={play_ratio:.2f}x")
    if http_errors:
        reasons.append(f"http_errors={len(http_errors)}")
    if abort_error and not reasons:
        reasons.append(abort_error)
    if eof and not completed and not reasons:
        reasons.append(last_err or f"early EOF rc={rc}")

    ok = not reasons
    return ProbeResult(
        ok=ok,
        startup_s=round(startup_s, 2),
        decoded_s=round(decoded_s, 2),
        play_wall_s=round(play_wall_s, 2),
        max_stall_s=round(max_stall_s, 2),
        frames=last_frame,
        video_codec=video_codec,
        resolution=resolution,
        audio_codec=audio_codec,
        http_errors=http_errors,
        error=", ".join(reasons),
    )


def verify_channel(
    channel: Channel,
    duration: float,
    startup_timeout: float,
    max_stall: float,
    ua_mode: str,
    stop_event: threading.Event | None = None,
) -> ChannelReport:
    """Verify one channel, running browser UA fallback when m3u mode fails under VLC UA."""
    primary_ua, has_explicit_ua = select_primary_ua(channel, ua_mode)
    primary = probe_stream(
        channel, primary_ua, duration, startup_timeout, max_stall, stop_event=stop_event
    )

    primary_decoded = primary.decoded_s > 0.0 or primary.frames > 0
    if primary.ok:
        return ChannelReport(
            index=channel.index,
            name=channel.name,
            group=channel.group,
            url=channel.url,
            host=channel.host,
            has_explicit_ua=has_explicit_ua,
            status=ChannelStatus.OK,
            primary=primary,
            browser_fallback=None,
        )

    if primary_decoded:
        return ChannelReport(
            index=channel.index,
            name=channel.name,
            group=channel.group,
            url=channel.url,
            host=channel.host,
            has_explicit_ua=has_explicit_ua,
            status=ChannelStatus.STUTTER,
            primary=primary,
            browser_fallback=None,
        )

    fallback: ProbeResult | None = None
    status = ChannelStatus.FAIL
    if ua_mode == "m3u" and not has_explicit_ua and not (stop_event and stop_event.is_set()):
        fallback = probe_stream(
            channel, DEFAULT_UA, duration, startup_timeout, max_stall, stop_event=stop_event
        )
        if fallback.ok:
            status = ChannelStatus.VLC_UA_REJECTED

    return ChannelReport(
        index=channel.index,
        name=channel.name,
        group=channel.group,
        url=channel.url,
        host=channel.host,
        has_explicit_ua=has_explicit_ua,
        status=status,
        primary=primary,
        browser_fallback=fallback,
    )


def _format_streams(probe: ProbeResult) -> str:
    parts: list[str] = []
    if probe.video_codec:
        v = probe.video_codec
        if probe.resolution:
            v = f"{v} {probe.resolution}"
        parts.append(v)
    if probe.audio_codec:
        parts.append(probe.audio_codec)
    return "+".join(parts) if parts else "-"


def _format_channel_line(report: ChannelReport, duration: float) -> str:
    probe = (
        report.browser_fallback
        if report.status == ChannelStatus.VLC_UA_REJECTED and report.browser_fallback
        else report.primary
    )
    streams = _format_streams(probe)
    base = (
        f"[{report.status.value:<15}] {report.name} ({report.group}) "
        f"| start={probe.startup_s:.2f}s dec={probe.decoded_s:.1f}/{duration:g}s "
        f"wall={probe.play_wall_s:.2f}s stall={probe.max_stall_s:.2f}s [{streams}]"
    )
    if report.status == ChannelStatus.VLC_UA_REJECTED:
        return f"{base} | vlc_err={report.primary.error}"
    if report.status != ChannelStatus.OK and probe.error:
        return f"{base} | {probe.error}"
    return base


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def filter_channels(
    channels: list[Channel],
    name_regex: str | None,
    group_filter: str | None,
) -> list[Channel]:
    """Filter channels by case-insensitive name regex and group-title."""
    compiled = re.compile(name_regex, re.I) if name_regex else None
    group_norm = group_filter.strip().lower() if group_filter else None
    selected: list[Channel] = []
    for ch in channels:
        if compiled and not compiled.search(ch.name):
            continue
        if group_norm and ch.group.lower() != group_norm:
            continue
        selected.append(ch)
    return selected


def build_json_payload(reports: list[ChannelReport], args: argparse.Namespace) -> dict[str, object]:
    counts = {status.value: 0 for status in ChannelStatus}
    for r in reports:
        counts[r.status.value] += 1
    decoded_startups = [
        r.primary.startup_s
        for r in reports
        if r.primary.decoded_s > 0 or r.primary.frames > 0
    ]
    stalls = [
        (r.browser_fallback.max_stall_s if r.status == ChannelStatus.VLC_UA_REJECTED and r.browser_fallback else r.primary.max_stall_s)
        for r in reports
    ]
    return {
        "playlist": str(args.playlist),
        "ua_mode": args.ua_mode,
        "duration_s": args.duration,
        "startup_timeout_s": args.startup_timeout,
        "max_stall_s": args.max_stall,
        "total": len(reports),
        "counts": counts,
        "startup_median_s": round(statistics.median(decoded_startups), 2) if decoded_startups else 0.0,
        "startup_p95_s": round(_percentile(decoded_startups, 95.0), 2) if decoded_startups else 0.0,
        "worst_stall_s": round(max(stalls), 2) if stalls else 0.0,
        "channels": [
            {
                **dataclasses.asdict(r),
                "status": r.status.value,
            }
            for r in reports
        ],
    }


def print_summary(reports: list[ChannelReport], duration: float) -> None:
    counts = {status: 0 for status in ChannelStatus}
    for r in reports:
        counts[r.status] += 1

    decoded_startups = [
        r.primary.startup_s
        for r in reports
        if r.primary.decoded_s > 0 or r.primary.frames > 0
    ]
    all_stalls = [r.primary.max_stall_s for r in reports]

    median_start = statistics.median(decoded_startups) if decoded_startups else 0.0
    p95_start = _percentile(decoded_startups, 95.0)
    worst_stall = max(all_stalls) if all_stalls else 0.0

    print("\n=== Verification Summary ===")
    print(
        f"Checked: {len(reports)} | "
        f"OK: {counts[ChannelStatus.OK]} | "
        f"STUTTER: {counts[ChannelStatus.STUTTER]} | "
        f"VLC_UA_REJECTED: {counts[ChannelStatus.VLC_UA_REJECTED]} | "
        f"FAIL: {counts[ChannelStatus.FAIL]}"
    )
    print(
        f"Startup median: {median_start:.2f}s | p95: {p95_start:.2f}s | "
        f"Max stall observed: {worst_stall:.2f}s"
    )

    non_ok = [r for r in reports if r.status != ChannelStatus.OK]
    if non_ok:
        print("\nNon-OK channels:")
        for r in non_ok:
            print(f"  - {_format_channel_line(r, duration)}")
            if r.status == ChannelStatus.FAIL and r.browser_fallback is not None:
                fb = r.browser_fallback
                print(
                    f"      browser fallback: ok={fb.ok} dec={fb.decoded_s:.1f}s "
                    f"stall={fb.max_stall_s:.2f}s err={fb.error or '-'}"
                )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify sustained stream playback stability on an M3U playlist."
    )
    parser.add_argument(
        "playlist",
        nargs="?",
        type=Path,
        default=DEFAULT_PLAYLIST,
        help=f"Path to M3U playlist (default: {DEFAULT_PLAYLIST})",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=20.0,
        help="Seconds of continuous media to decode per channel (default: 20.0)",
    )
    parser.add_argument(
        "--startup-timeout",
        type=float,
        default=15.0,
        help="Max seconds to wait for first decoded media (default: 15.0)",
    )
    parser.add_argument(
        "--max-stall",
        type=float,
        default=12.0,
        help="Max buffer underrun seconds before flagging STUTTER (default: 12.0)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=12,
        help="Max concurrent host worker threads (default: 12)",
    )
    parser.add_argument(
        "--filter",
        dest="name_filter",
        default=None,
        help="Case-insensitive regex matched against channel name",
    )
    parser.add_argument(
        "--group",
        default=None,
        help="Case-insensitive exact match against group-title",
    )
    parser.add_argument(
        "--ua-mode",
        choices=("m3u", "browser", "vlc"),
        default="m3u",
        help="User-Agent selection mode (default: m3u)",
    )
    parser.add_argument(
        "--json",
        dest="json_out",
        type=Path,
        default=None,
        help="Optional output path for full JSON report",
    )
    args = parser.parse_args(argv)

    if shutil.which("ffmpeg") is None:
        print("error: ffmpeg not found on PATH", file=sys.stderr)
        return 1
    if not args.playlist.exists():
        print(f"error: playlist not found: {args.playlist}", file=sys.stderr)
        return 1

    all_channels = parse_playlist(args.playlist)
    channels = filter_channels(all_channels, args.name_filter, args.group)
    if not channels:
        print("No channels matched the given filters.")
        return 1

    by_host: dict[str, list[Channel]] = {}
    for ch in channels:
        by_host.setdefault(ch.host, []).append(ch)

    verbose = len(channels) <= 25
    print(
        f"Verifying {len(channels)} channels across {len(by_host)} hosts "
        f"(duration={args.duration:g}s, startup_timeout={args.startup_timeout:g}s, "
        f"max_stall={args.max_stall:g}s, ua_mode={args.ua_mode}, workers={args.workers})"
    )

    print_lock = threading.Lock()
    stop_event = threading.Event()
    done_count = 0
    total_count = len(channels)
    reports: list[ChannelReport] = []

    def run_host_batch(batch: list[Channel]) -> list[ChannelReport]:
        nonlocal done_count
        batch_reports: list[ChannelReport] = []
        for ch in batch:
            if stop_event.is_set():
                break
            report = verify_channel(
                ch,
                duration=args.duration,
                startup_timeout=args.startup_timeout,
                max_stall=args.max_stall,
                ua_mode=args.ua_mode,
                stop_event=stop_event,
            )
            if stop_event.is_set():
                break
            batch_reports.append(report)
            with print_lock:
                done_count += 1
                if verbose:
                    print(_format_channel_line(report, args.duration), flush=True)
                else:
                    if report.status != ChannelStatus.OK:
                        print(
                            f"[{done_count}/{total_count}] {_format_channel_line(report, args.duration)}",
                            flush=True,
                        )
                    elif done_count % 20 == 0 or done_count == total_count:
                        print(f"[{done_count}/{total_count}] verified...", flush=True)
        return batch_reports

    worker_count = max(1, min(args.workers, len(by_host)))
    interrupted = False
    pool = ThreadPoolExecutor(max_workers=worker_count)
    try:
        futures = [pool.submit(run_host_batch, batch) for batch in by_host.values()]
        for future in as_completed(futures):
            reports.extend(future.result())
    except KeyboardInterrupt:
        interrupted = True
        stop_event.set()
        print("\nInterrupted; stopping active ffmpeg workers...", file=sys.stderr, flush=True)
        pool.shutdown(wait=True, cancel_futures=True)
    else:
        pool.shutdown(wait=True)

    if interrupted:
        return 130

    reports.sort(key=lambda r: r.index)
    print_summary(reports, args.duration)

    if args.json_out is not None:
        payload = build_json_payload(reports, args)
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote JSON report to {args.json_out}")

    return 0 if all(r.status == ChannelStatus.OK for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
