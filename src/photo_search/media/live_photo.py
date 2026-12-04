"""Bounded candidate discovery for JPEG Google Motion Photos.

A candidate is not playback authority: callers must validate the video track and
file identity before publishing it. HEIF and Apple are handled separately.
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

_XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
_CAMERA = "http://ns.google.com/photos/1.0/camera/"
_CONTAINER = "http://ns.google.com/photos/1.0/container/"
_ITEM = "http://ns.google.com/photos/1.0/container/item/"
_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
MAX_HEADER_BYTES = 1024 * 1024
MAX_XMP_BYTES = 65502
MAX_ITEMS = 128
# Some producers place opaque data after the encoded JPEG despite declaring zero
# padding. Only the standard video extent is used; this is not vendor parsing.
MAX_UNDECLARED_JPEG_GAP = 4096
MAX_COMPAT_JPEG_BYTES = 64 * 1024 * 1024
_JPEG_SCAN_CHUNK = 64 * 1024


@dataclass(frozen=True)
class MotionCandidate:
    offset: int
    length: int
    mime: str
    format: str
    presentation_timestamp_us: int | None


def _number(value: str | None, *, default: int | None = None) -> int | None:
    if value is None:
        return default
    if not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise ValueError("invalid integer")
    number = int(value)
    if number > 9223372036854775807:
        raise ValueError("integer exceeds supported range")
    return number


def _timestamp(value: str | None) -> int | None:
    if value == "-1":
        return -1
    return _number(value)


def _jpeg_xmp(stream: BinaryIO) -> bytes | None:
    if stream.read(2) != b"\xff\xd8":
        return None
    while stream.tell() < MAX_HEADER_BYTES:
        if stream.read(1) != b"\xff":
            return None
        marker = stream.read(1)
        while marker == b"\xff":
            marker = stream.read(1)
        if not marker or marker in (b"\xda", b"\xd9", b"\x00"):
            return None
        if marker == b"\x01" or b"\xd0" <= marker <= b"\xd7":
            continue
        raw = stream.read(2)
        if len(raw) != 2:
            return None
        length = int.from_bytes(raw, "big")
        if length < 2 or stream.tell() + length - 2 > MAX_HEADER_BYTES:
            return None
        data = stream.read(length - 2)
        if len(data) != length - 2:
            return None
        if marker == b"\xe1" and data.startswith(_XMP_HEADER):
            packet = data[len(_XMP_HEADER):]
            return packet if len(packet) <= MAX_XMP_BYTES else None
    return None


def _properties(root: ET.Element) -> dict[str, str]:
    result: dict[str, str] = {}
    for element in root.iter():
        for key, value in element.attrib.items():
            if key.startswith("{" + _CAMERA + "}"):
                if key in result:
                    raise ValueError("duplicate camera property")
                result[key] = value
        if element.tag.startswith("{" + _CAMERA + "}"):
            if element.tag in result or element.text is None:
                raise ValueError("duplicate or empty camera property")
            result[element.tag] = element.text.strip()
    return result


def _at(stream: BinaryIO, offset: int, count: int) -> bytes:
    stream.seek(offset)
    return stream.read(count)


def _jpeg_encoded_end(stream: BinaryIO, limit: int) -> int | None:
    """Find EOI by walking JPEG markers, never matching bytes inside segment payloads.

    Entropy scans accept stuffed FF00, fill bytes, restarts and multiple SOS markers.
    This reads only the bounded primary-image portion and does not decode pixels.
    """
    if limit < 4 or limit > MAX_COMPAT_JPEG_BYTES:
        return None
    stream.seek(0)
    if stream.read(2) != b"\xff\xd8":
        return None
    in_scan = False
    while stream.tell() < limit:
        if in_scan:
            pos = stream.tell()
            block = stream.read(min(_JPEG_SCAN_CHUNK, limit - pos))
            if not block:
                return None
            at = block.find(b"\xff")
            if at < 0:
                continue
            stream.seek(pos + at + 1)
        elif stream.read(1) != b"\xff":
            return None
        marker = stream.read(1)
        while marker == b"\xff" and stream.tell() < limit:
            marker = stream.read(1)
        if not marker or stream.tell() > limit:
            return None
        if in_scan and (marker == b"\x00" or b"\xd0" <= marker <= b"\xd7"):
            continue
        if marker == b"\xd9":
            return stream.tell() if in_scan else None
        if marker in (b"\x00", b"\xd8") or b"\xd0" <= marker <= b"\xd7":
            return None
        if marker == b"\x01":
            continue
        raw = stream.read(2)
        if len(raw) != 2:
            return None
        length = int.from_bytes(raw, "big")
        if length < 2 or length - 2 > limit - stream.tell():
            return None
        stream.seek(length - 2, os.SEEK_CUR)
        in_scan = marker == b"\xda" or (in_scan and marker == b"\xdc")
    return None


def _candidate_from_xmp(stream: BinaryIO, packet: bytes, *, size: int, primary_mime: str) -> MotionCandidate | None:
    if len(packet) > MAX_XMP_BYTES:
        return None
    xml = packet.decode("utf-8")
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        return None
    root = ET.fromstring(xml)
    props = _properties(root)
    key = lambda name: "{" + _CAMERA + "}" + name
    if props.get(key("MotionPhoto")) == "1":
        if _number(props.get(key("MotionPhotoVersion"))) != 1:
            return None
        timestamp = _timestamp(props.get(key("MotionPhotoPresentationTimestampUs")))
        directories = list(root.iter("{" + _CONTAINER + "}Directory"))
        if len(directories) != 1:
            return None
        seq = directories[0].find("{" + _RDF + "}Seq")
        if seq is None:
            return None
        entries = list(seq)
        if not 2 <= len(entries) <= MAX_ITEMS or any(e.tag != "{" + _RDF + "}li" for e in entries):
            return None
        items = []
        for entry in entries:
            children = list(entry.iter("{" + _CONTAINER + "}Item"))
            if len(children) != 1:
                return None
            attrs = children[0].attrib
            items.append({k: attrs.get("{" + _ITEM + "}" + k) for k in ("Semantic", "Mime", "Length", "Padding")})
        first = items[0]
        if first["Semantic"] != "Primary" or first["Mime"] != primary_mime or _number(first["Length"], default=0) != 0:
            return None
        padding = _number(first["Padding"], default=0)
        lengths = [_number(item["Length"]) for item in items[1:]]
        if (padding is None or any(length is None for length in lengths)
                or any(_number(item["Padding"], default=0) != 0 for item in items[1:])
                or sum(item["Semantic"] == "Primary" for item in items) != 1
                or sum(item["Semantic"] == "MotionPhoto" for item in items) != 1
                or any(not item["Semantic"] or not item["Mime"] for item in items)
                or items[-1]["Semantic"] != "MotionPhoto"
                or items[-1]["Mime"] not in ("video/mp4", "video/quicktime")):
            return None
        primary_end = size - sum(lengths) - padding
        position = primary_end + padding
        resources = []
        for length in lengths:
            if length:
                resources.append((position, length))
                position += length
            else:
                resources.append(resources[-1] if resources else (0, primary_end))
        offset, length = resources[-1]
        if primary_end < 2 or offset + length != size:
            return None
        if primary_mime == "image/jpeg":
            if _at(stream, primary_end - 2, 2) != b"\xff\xd9":
                if padding != 0:
                    return None
                encoded_end = _jpeg_encoded_end(stream, primary_end)
                if encoded_end is None or not 0 < primary_end - encoded_end <= MAX_UNDECLARED_JPEG_GAP:
                    return None
        else:
            if padding not in (8, 16):
                return None
            boxes = list(_boxes(stream, 0, size, [MAX_VIDEO_BOXES]))
            if not boxes or boxes[-1] != (b"mpvd", primary_end + padding, size):
                return None
            declared = int.from_bytes(_at(stream, primary_end, 4), "big")
            if padding == 8 and (declared in (0, 1) or declared != size - primary_end):
                return None
            if padding == 16 and (declared != 1 or int.from_bytes(_at(stream, primary_end + 8, 8), "big") != size - primary_end):
                return None
        return MotionCandidate(offset, length, items[-1]["Mime"], "google-1.0", timestamp)
    if key("MotionPhoto") in props or primary_mime != "image/jpeg":
        return None
    if props.get(key("MicroVideo")) == "1":
        if _number(props.get(key("MicroVideoVersion"))) != 1:
            return None
        length = _number(props.get(key("MicroVideoOffset")))
        timestamp = _timestamp(props.get(key("MicroVideoPresentationTimestampUs")))
        if length is None or length <= 0 or length > size - 2:
            return None
        offset = size - length
        if _at(stream, offset - 2, 2) != b"\xff\xd9":
            return None
        return MotionCandidate(offset, length, "video/mp4", "google-v1", timestamp)
    return None


def jpeg_motion_candidate(path: str | Path) -> MotionCandidate | None:
    """Locate a bounded XMP-described JPEG candidate; probe separately."""
    try:
        with open(path, "rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            packet = _jpeg_xmp(stream)
            return _candidate_from_xmp(stream, packet, size=size, primary_mime="image/jpeg") if packet else None
    except (OSError, ValueError, TypeError, ET.ParseError, OverflowError, UnicodeError):
        return None


def heic_motion_candidate(path: str | Path) -> MotionCandidate | None:
    """Read HEIC XMP through the existing plugin and verify the top-level mpvd."""
    from PIL import Image

    from photo_search.media.heif import ensure_heif_support

    try:
        if not ensure_heif_support():
            return None
        with Image.open(path) as image:
            if image.format != "HEIF":
                return None
            packet = image.info.get("xmp")
        if not isinstance(packet, bytes) or len(packet) > MAX_XMP_BYTES:
            return None
        with open(path, "rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            return _candidate_from_xmp(stream, packet, size=size, primary_mime="image/heic")
    except (OSError, ValueError, TypeError, ET.ParseError, OverflowError, UnicodeError, SyntaxError,
            Image.DecompressionBombError):
        return None

MAX_VIDEO_BOXES = 4096


def _boxes(stream: BinaryIO, start: int, end: int, budget: list[int]):
    """Iterate ISO BMFF boxes by seeking; never allocate their advertised payloads."""
    position = start
    while position < end:
        budget[0] -= 1
        if budget[0] < 0 or end - position < 8:
            raise ValueError("invalid box boundary")
        header = _at(stream, position, 8)
        if len(header) != 8:
            raise ValueError("truncated box")
        length = int.from_bytes(header[:4], "big")
        header_size = 8
        if length == 1:
            extended = _at(stream, position + 8, 8)
            if len(extended) != 8:
                raise ValueError("truncated extended box")
            length = int.from_bytes(extended, "big")
            header_size = 16
        elif length == 0:
            length = end - position
        if length < header_size or length > end - position:
            raise ValueError("box outside segment")
        yield header[4:8], position + header_size, position + length
        position += length


def has_video_container(path: str | Path, candidate: MotionCandidate) -> bool:
    """Check bounded BMFF structure, media payload and a declared video track.

    This checks structure only; the caller still needs decoder/probe validation
    and current file identity checks before publishing a playable pair.
    """
    try:
        with open(path, "rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if candidate.offset < 0 or candidate.length <= 0 or candidate.offset + candidate.length > size:
                return False
            budget = [MAX_VIDEO_BOXES]
            ftyp = mdat = video = False
            for typ, start, end in _boxes(stream, candidate.offset, candidate.offset + candidate.length, budget):
                if typ == b"ftyp":
                    ftyp = end - start >= 8
                elif typ == b"mdat":
                    mdat = mdat or end > start
                elif typ == b"moov":
                    for child, track_start, track_end in _boxes(stream, start, end, budget):
                        if child != b"trak":
                            continue
                        for media, media_start, media_end in _boxes(stream, track_start, track_end, budget):
                            if media != b"mdia":
                                continue
                            for atom, atom_start, atom_end in _boxes(stream, media_start, media_end, budget):
                                if atom == b"hdlr" and atom_end - atom_start >= 12:
                                    video = video or _at(stream, atom_start + 8, 4) == b"vide"
            return ftyp and mdat and video
    except (OSError, ValueError, OverflowError):
        return False


def probe_apple_motion_identifier(
    path: Path, *, ffprobe: Path, scratch_dir: Path,
    cancelled=None, timeout_seconds: float = 30,
) -> str | None:
    """Read a same-name MOV candidate's identifier with the existing bounded probe.

    The caller must first establish that this is a controlled same-name candidate,
    then verify both file observations around the probe and compare the still's
    identifier exactly before saving anything. This never registers a video asset.
    """
    import json

    from photo_search.media.video import VideoProcessError, _run_bounded

    result = _run_bounded(
        [str(ffprobe), "-v", "error", "-protocol_whitelist", "file,pipe",
         "-show_entries", "format=format_name:format_tags=com.apple.quicktime.content.identifier:stream=codec_type",
         "-of", "json", str(path.resolve())],
        scratch_dir=scratch_dir, timeout_seconds=timeout_seconds,
        max_output_bytes=1_048_576, cancelled=cancelled or (lambda: False),
    )
    try:
        payload = json.loads(result)
        container = payload["format"]
        names = str(container["format_name"]).split(",")
        tags = container.get("tags", {})
        identifier = tags.get("com.apple.quicktime.content.identifier")
        streams = payload.get("streams", [])
        if ("mov" not in names or not isinstance(identifier, str) or not identifier
                or len(identifier) > 1024 or not isinstance(streams, list)
                or not any(isinstance(item, dict) and item.get("codec_type") == "video" for item in streams)):
            return None
        return identifier
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise VideoProcessError("invalid Apple MOV probe response") from error


def probe_motion_segment(
    path: Path, candidate: MotionCandidate, *, ffprobe: Path, scratch_dir: Path,
    cancelled=None, timeout_seconds: float = 30,
) -> bool:
    """Probe a bounded logical segment without extracting the embedded video."""
    import json

    from photo_search.media.video import VideoProcessError, _run_bounded

    if not has_video_container(path, candidate):
        return False
    segment = f"subfile,,start,{candidate.offset},end,{candidate.offset + candidate.length},,:{path.resolve()}"
    result = _run_bounded(
        [str(ffprobe), "-v", "error", "-protocol_whitelist", "subfile,file",
         "-show_entries", "stream=codec_type,codec_name", "-of", "json", segment],
        scratch_dir=scratch_dir, timeout_seconds=timeout_seconds,
        max_output_bytes=1_048_576, cancelled=cancelled or (lambda: False),
    )
    try:
        streams = json.loads(result)["streams"]
        return isinstance(streams, list) and any(
            isinstance(stream, dict) and stream.get("codec_type") == "video"
            and stream.get("codec_name") in {"h264", "hevc", "av1"}
            for stream in streams
        )
    except (ValueError, TypeError, KeyError) as error:
        raise VideoProcessError("invalid motion video probe response") from error


def apple_maker_identifier(note: bytes) -> str | None:
    """Read the Apple MakerNote content-identifier entry from its bounded IFD."""
    import struct

    if len(note) > 1_048_576 or not note.startswith(b"Apple iOS\x00") or len(note) < 16:
        return None
    if note[12:14] != b"MM":
        return None
    count = int.from_bytes(note[14:16], "big")
    if count > 1024 or 16 + count * 12 + 4 > len(note):
        return None
    values = []
    for position in range(16, 16 + count * 12, 12):
        tag, kind, length, pointer = struct.unpack(">HHII", note[position:position + 12])
        if tag != 17:
            continue
        if kind != 2 or length < 2 or length > 1024:
            return None
        if length <= 4:
            data = note[position + 8:position + 8 + length]
        elif pointer > len(note) or length > len(note) - pointer:
            return None
        else:
            data = note[pointer:pointer + length]
        if not data.endswith(b"\x00") or b"\x00" in data[:-1]:
            return None
        try:
            value = data[:-1].decode("ascii")
        except UnicodeError:
            return None
        if not value or any(ord(char) < 32 or ord(char) == 127 for char in value):
            return None
        values.append(value)
    return values[0] if len(values) == 1 else None


def apple_still_identifier(path: str | Path) -> str | None:
    """Read Apple EXIF metadata through the existing Pillow/HEIF decoder."""
    from PIL import ExifTags, Image

    from photo_search.media.heif import ensure_heif_support

    try:
        ensure_heif_support()
        with Image.open(path) as image:
            exif = image.getexif()
            note = exif.get_ifd(ExifTags.IFD.Exif).get(0x927C)
            return apple_maker_identifier(note) if isinstance(note, bytes) else None
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, EOFError, Image.DecompressionBombError):
        return None
