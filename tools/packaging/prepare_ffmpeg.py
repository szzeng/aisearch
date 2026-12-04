"""Prepare the pinned FFmpeg runtime from the separately downloaded release archive."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


def prepare(archive: Path, destination: Path) -> None:
    manifest = json.loads(Path(__file__).with_name("ffmpeg-runtime.json").read_text(encoding="utf-8"))
    if hashlib.sha256(archive.read_bytes()).hexdigest() != manifest["archive_sha256"]:
        raise ValueError("FFmpeg archive SHA-256 does not match the pinned release")
    prefix = archive.name.removesuffix(".zip")
    destination.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive) as source:
        for name, digest in manifest["files"].items():
            if Path(name).name != name:
                raise ValueError("invalid runtime filename")
            entry = f"{prefix}/{name}" if name == "LICENSE.txt" else f"{prefix}/bin/{name}"
            payload = source.read(entry)
            if hashlib.sha256(payload).hexdigest() != digest:
                raise ValueError(f"FFmpeg runtime checksum mismatch: {name}")
            target = destination / name
            if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError(f"different runtime file already exists: {name}")
            target.write_bytes(payload)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--destination", type=Path, default=Path("runtime/ffmpeg"))
    arguments = parser.parse_args()
    prepare(arguments.archive, arguments.destination)


if __name__ == "__main__":
    main()
