"""Validated MP4 container facts, independent of catalog and subprocess policy.

Only explicit, timezone-bearing container times and fixed ISO 6709 positions are
accepted.  A parser result is not by itself authority to publish facts: the caller
must still verify the source content identity and the owning task's lease.
"""

from __future__ import annotations

import io
import json
import math
import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping

from PIL import Image, ImageStat

from photo_search.taken_time.contract import civil_key

POSTER_PROCESSOR_ID = "video-poster@1"
SUPPORTED_CODECS = frozenset({"h264", "hevc"})
_GPS = re.compile(r"^([+-]\d{2}(?:\.\d+)?)([+-]\d{3}(?:\.\d+)?)(?:[+-]\d+(?:\.\d+)?)?/$")


class VideoProcessError(RuntimeError):
    """A bounded probe or frame extraction could not complete."""


class VideoProcessCancelled(VideoProcessError):
    """The owner requested cancellation before publication."""


def _run_bounded(
    arguments: list[str], *, scratch_dir: Path, timeout_seconds: float,
    max_output_bytes: int, cancelled: Callable[[], bool],
) -> bytes:
    """Run one local-media subprocess; always reap it, including on cancellation."""
    if timeout_seconds <= 0 or max_output_bytes <= 0:
        raise ValueError("timeout and output limit must be positive")
    process = subprocess.Popen(
        arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    output = bytearray()
    exceeded = threading.Event()

    def read_output() -> None:
        assert process.stdout is not None
        while True:
            chunk = process.stdout.read1(min(65536, max_output_bytes + 1 - len(output)))
            if not chunk:
                return
            output.extend(chunk)
            if len(output) > max_output_bytes:
                exceeded.set()
                return

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout_seconds
    try:
        while True:
            if cancelled():
                raise VideoProcessCancelled("video process cancelled")
            if exceeded.is_set():
                raise VideoProcessError("video process output exceeds limit")
            if process.poll() is not None:
                break
            if time.monotonic() >= deadline:
                raise VideoProcessError("video process timed out")
            time.sleep(0.05)
        reader.join()
        if exceeded.is_set():
            raise VideoProcessError("video process output exceeds limit")
        if process.returncode != 0:
            raise VideoProcessError("video process failed")
        return bytes(output)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        reader.join()
        if process.stdout is not None:
            process.stdout.close()


def probe_video(
    path: Path, *, ffprobe: Path, scratch_dir: Path,
    cancelled: Callable[[], bool] = lambda: False, timeout_seconds: float = 30,
) -> VideoFacts:
    """Probe local container facts without invoking a shell or remote protocols."""
    result = _run_bounded(
        [str(ffprobe), "-v", "error", "-protocol_whitelist", "file,pipe",
         "-show_streams", "-show_format", "-of", "json", str(path.resolve())],
        scratch_dir=scratch_dir, timeout_seconds=timeout_seconds,
        max_output_bytes=1_048_576, cancelled=cancelled,
    )
    try:
        payload = json.loads(result)
    except (UnicodeDecodeError, ValueError) as error:
        raise VideoProcessError("invalid probe response") from error
    if not isinstance(payload, dict):
        raise VideoProcessError("invalid probe response")
    container = payload.get("format")
    names = str(container.get("format_name") or "").split(",") if isinstance(container, dict) else []
    if "mp4" not in names:
        raise VideoProcessError("input is not an MP4 container")
    return parse_probe(payload)


def extract_poster(
    path: Path, *, ffmpeg: Path, scratch_dir: Path,
    cancelled: Callable[[], bool] = lambda: False, timeout_seconds: float = 30,
    stream_index: int | None = None, preferred_time_ms: int | None = None,
    long_edge: int = 320, duration_ms: int | None = None,
) -> tuple[bytes, int]:
    """Extract one recorded frame on recovery, or try the initial three positions."""
    if preferred_time_ms is not None and preferred_time_ms not in (1000, 2000, 3000) and not 0 <= preferred_time_ms < 1000:
        raise VideoProcessError("recorded poster time is not supported")
    if long_edge not in (320, 1280):
        raise ValueError("unsupported video frame size")
    if preferred_time_ms is not None:
        positions = (preferred_time_ms,)
    elif duration_ms is not None and 0 < duration_ms < 1000:
        positions = tuple(dict.fromkeys((duration_ms // 2, 0, duration_ms // 4)))
    else:
        positions = (1000, 2000, 3000)
    for position in positions:
        try:
            result = _run_bounded(
                [str(ffmpeg), "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe",
                 "-ss", f"{position / 1000:g}", "-i", str(path.resolve()),
                 *( ["-map", f"0:{stream_index}"] if stream_index is not None else [] ),
                 "-frames:v", "1", "-vf",
                 f"scale=w='min({long_edge},iw)':h='min({long_edge},ih)':force_original_aspect_ratio=decrease",
                 "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"],
                scratch_dir=scratch_dir, timeout_seconds=timeout_seconds,
                max_output_bytes=4_194_304, cancelled=cancelled,
            )
            with Image.open(io.BytesIO(result)) as frame:
                if frame.format != "JPEG" or max(frame.size) > long_edge:
                    continue
                if max(ImageStat.Stat(frame.convert("RGB")).mean) < 12:
                    continue
            return result, position
        except VideoProcessCancelled:
            raise
        except (VideoProcessError, OSError, ValueError):
            continue
    raise VideoProcessError("no usable poster frame")


def extract_face_frame(
    path: Path, *, ffmpeg: Path, scratch_dir: Path, poster_time_ms: int,
    stream_index: int | None = None, cancelled: Callable[[], bool] = lambda: False,
    timeout_seconds: float = 30,
) -> bytes:
    """Decode the recorded poster frame at up to 1280px, without persisting it."""
    payload, _ = extract_poster(
        path, ffmpeg=ffmpeg, scratch_dir=scratch_dir, cancelled=cancelled,
        timeout_seconds=timeout_seconds, stream_index=stream_index,
        preferred_time_ms=poster_time_ms, long_edge=1280,
    )
    return payload


@dataclass(frozen=True)
class VideoFacts:
    codec: str | None
    duration_ms: int | None
    width: int | None
    height: int | None
    fps_num: int | None
    fps_den: int | None
    rotation: int | None
    capture_time_raw: str | None
    capture_time_sort: int | None
    timezone_offset: int | None
    camera: str | None
    gps_raw: str | None
    latitude: float | None
    longitude: float | None
    stream_index: int | None = None

    @property
    def supported_codec(self) -> bool:
        return self.codec in SUPPORTED_CODECS


def _positive_int(value: Any) -> int | None:
    try:
        number = int(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if number > 0 else None


def _duration_ms(value: Any) -> int | None:
    try:
        seconds = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    if not math.isfinite(seconds) or seconds < 0 or seconds > 2**53 / 1000:
        return None
    return round(seconds * 1000)


def _fps(value: Any) -> tuple[int | None, int | None]:
    try:
        fraction = Fraction(str(value))
    except (ValueError, ZeroDivisionError, TypeError):
        return None, None
    if fraction <= 0 or fraction.numerator > 2**31 - 1 or fraction.denominator > 2**31 - 1:
        return None, None
    return fraction.numerator, fraction.denominator


def _time(value: Any) -> tuple[str | None, int | None, int | None]:
    if not isinstance(value, str) or not value.strip():
        return None, None, None
    raw = value.strip()
    # fromisoformat normalizes invalid offset minutes and accepts fractional seconds
    # in offsets. Neither is reliable evidence of the recorded camera timezone.
    match = re.search(r"(?<=\d)(Z|[+-]\d{2}(?::?\d{2})?)$", raw)
    if match is None:
        return None, None, None
    zone = match.group(1)
    if zone != "Z":
        digits = zone[1:].replace(":", "")
        hours, minutes = int(digits[:2]), int(digits[2:] or "0")
        if minutes >= 60 or (zone.startswith("-") and hours == 0 and minutes == 0):
            return None, None, None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        offset = parsed.utcoffset()
        if offset is None:
            return None, None, None
        offset_seconds = offset.total_seconds()
        if offset_seconds % 60 or not -720 <= offset_seconds // 60 <= 840:
            return None, None, None
    except (ValueError, OverflowError):
        return None, None, None
    original_offset = int(offset_seconds // 60)
    try:
        # Avoid overflowing an intermediate UTC year if Beijing is representable.
        beijing = parsed.replace(tzinfo=None) + timedelta(minutes=480 - original_offset)
        key = civil_key(beijing.year, beijing.month, beijing.day, beijing.hour, beijing.minute,
                        beijing.second, beijing.microsecond // 1000)
        return raw, key, original_offset
    except (ValueError, OverflowError):
        # Keep the valid raw observation even when this catalog cannot represent
        # the Beijing year. It is not a trusted capture key.
        return raw, None, original_offset


def recorded_capture_time_valid(raw: Any, sort_time: Any, zone: Any) -> bool:
    """Check a persisted trusted time against the current strict parser."""
    parsed_raw, parsed_sort, parsed_zone = _time(raw)
    return (parsed_raw is not None and parsed_sort is not None
            and parsed_sort == sort_time and parsed_zone == zone)


def legacy_capture_time_valid(raw: Any, sort_time: Any, zone: Any) -> bool:
    """Recognize the previous civil-time encoding while its migration is pending."""
    parsed_raw, _, parsed_zone = _time(raw)
    if parsed_raw is None or parsed_zone != zone:
        return False
    try:
        value = datetime.fromisoformat(parsed_raw.replace("Z", "+00:00"))
        return civil_key(value.year, value.month, value.day, value.hour, value.minute,
                         value.second, value.microsecond // 1000) == sort_time
    except (ValueError, OverflowError):
        return False


def _gps(value: Any) -> tuple[str | None, float | None, float | None]:
    if not isinstance(value, str) or not value.strip():
        return None, None, None
    raw = value.strip()
    match = _GPS.fullmatch(raw)
    if not match:
        return raw, None, None
    latitude, longitude = (float(part) for part in match.groups())
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return raw, None, None
    return raw, latitude, longitude


def parse_probe(payload: Mapping[str, Any]) -> VideoFacts:
    """Parse a bounded ffprobe JSON response; do not infer missing timezone or datum."""
    streams = payload.get("streams")
    streams = streams if isinstance(streams, list) else []
    stream = next((item for item in streams if isinstance(item, dict)
                   and item.get("codec_type") == "video"
                   and not (isinstance(item.get("disposition"), dict)
                            and item["disposition"].get("attached_pic"))), {})
    container = payload.get("format")
    container = container if isinstance(container, dict) else {}
    raw_tags = container.get("tags")
    tags = {str(k).casefold(): v for k, v in raw_tags.items()} if isinstance(raw_tags, dict) else {}
    stream_tags = stream.get("tags")
    stream_tags = {str(k).casefold(): v for k, v in stream_tags.items()} if isinstance(stream_tags, dict) else {}
    fps_num, fps_den = _fps(stream.get("avg_frame_rate"))
    if fps_num is None:
        fps_num, fps_den = _fps(stream.get("r_frame_rate"))
    raw_time = sort_time = zone = None
    unrepresentable_raw = None
    for candidate in (tags.get("com.apple.quicktime.creationdate"), tags.get("creation_time"),
                      stream_tags.get("creation_time")):
        candidate_raw, candidate_sort, candidate_zone = _time(candidate)
        if candidate_sort is not None:
            raw_time, sort_time, zone = candidate_raw, candidate_sort, candidate_zone
            break
        if candidate_raw is not None and unrepresentable_raw is None:
            unrepresentable_raw = candidate_raw
    if sort_time is None:
        # FILE_MTIME rows must retain a NULL offset under the catalog CHECK.
        raw_time = unrepresentable_raw
    gps_raw, latitude, longitude = _gps(tags.get("com.apple.quicktime.location.iso6709")
                                         or tags.get("location"))
    duration = _duration_ms(container.get("duration"))
    if duration is None:
        duration = _duration_ms(stream.get("duration"))
    rotation = stream_tags.get("rotate")
    side_data = stream.get("side_data_list")
    if isinstance(side_data, list):
        rotation = next((item.get("rotation") for item in side_data if isinstance(item, dict)
                         and item.get("rotation") is not None), rotation)
    try:
        rotation = int(rotation) % 360 if rotation is not None else None
    except (TypeError, ValueError, OverflowError):
        rotation = None
    codec = stream.get("codec_name")
    camera = tags.get("com.apple.quicktime.model") or tags.get("model")
    try:
        stream_index = int(stream["index"]) if "index" in stream and int(stream["index"]) >= 0 else None
    except (ValueError, TypeError, OverflowError):
        stream_index = None
    return VideoFacts(codec.casefold() if isinstance(codec, str) else None, duration,
                      _positive_int(stream.get("width")), _positive_int(stream.get("height")),
                      fps_num, fps_den, rotation, raw_time, sort_time, zone,
                      camera.strip() if isinstance(camera, str) and camera.strip() else None,
                      gps_raw, latitude, longitude, stream_index)
