"""Private, data-root scoped settings for the online map provider."""
from __future__ import annotations

import stat
from pathlib import Path


class MapProviderConfigError(ValueError):
    """A map settings file is unsafe, invalid, or cannot be written."""


def _reject_reparse(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise MapProviderConfigError("map settings path must not be a reparse point")
