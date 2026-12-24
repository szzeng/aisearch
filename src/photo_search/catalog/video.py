"""Shared, extension-only video location policy for ordinary photo queries."""

from __future__ import annotations

from photo_search.catalog.image_policy import image_location_sql, photo_asset_sql

__all__ = ("VIDEO_EXTENSIONS", "is_video_path", "is_supported_video_path",
           "media_asset_sql", "non_video_location_sql", "photo_asset_sql")

VIDEO_EXTENSIONS = frozenset({
    ".mp4", ".mov", ".m4v", ".avi", ".mkv", ".wmv", ".flv", ".webm",
    ".mpg", ".mpeg", ".m2v", ".mts", ".m2ts", ".ts", ".3gp", ".3g2",
    ".vob", ".asf",
})

SUPPORTED_VIDEO_EXTENSIONS = frozenset({".mp4"})


def is_supported_video_path(relative_path: str) -> bool:
    """Whether a location is eligible for the first MP4 media pipeline."""
    name = str(relative_path).replace("\\", "/").rsplit("/", 1)[-1]
    suffix = "." + name.rsplit(".", 1)[-1].casefold() if "." in name else ""
    return suffix in SUPPORTED_VIDEO_EXTENSIONS


def media_location_sql(alias: str = "l") -> str:
    """Registered image or supported MP4 location, matching ordinary media browsing."""
    return f"({image_location_sql(alias)} OR LOWER(SUBSTR({alias}.relative_path,-4))='.mp4')"


def media_asset_sql(
    *, asset_alias: str = "a", source_id: int | None = None, require_location: bool = False,
) -> tuple[str, list[int]]:
    """Qualify photos and MP4 locations with the same source rules as photos."""
    alias = "media_location"
    predicate = media_location_sql(alias)
    if source_id is not None or require_location:
        source_predicate = f"AND {alias}.source_id = ? " if source_id is not None else ""
        return (
            f"EXISTS (SELECT 1 FROM file_locations AS {alias} "
            f"INDEXED BY idx_file_locations_asset WHERE {alias}.asset_id = "
            f"{asset_alias}.asset_id {source_predicate} AND {predicate})",
            [int(source_id)] if source_id is not None else [],
        )
    return (
        f"(NOT EXISTS (SELECT 1 FROM file_locations AS any_location WHERE "
        f"any_location.asset_id = {asset_alias}.asset_id) OR EXISTS (SELECT 1 FROM "
        f"file_locations AS {alias} WHERE {alias}.asset_id = {asset_alias}.asset_id "
        f"AND {predicate}))",
        [],
    )


def is_video_asset(connection, asset_id: int) -> bool:
    """Classify a content identity without treating an MP4 alias as a photo."""
    image = image_location_sql("l")
    row = connection.execute(
        "SELECT EXISTS(SELECT 1 FROM asset_video_metadata v JOIN assets a ON a.asset_id=v.asset_id "
        "AND a.sha256=v.input_revision WHERE v.asset_id=?) OR "
        "(EXISTS(SELECT 1 FROM file_locations l WHERE l.asset_id=? "
        "AND LOWER(SUBSTR(l.relative_path,-4))='.mp4') AND NOT EXISTS(SELECT 1 FROM "
        f"file_locations l WHERE l.asset_id=? AND {image}))", (asset_id, asset_id, asset_id),
    ).fetchone()
    return bool(row and row[0])


def media_filter_sql(
    *, asset_alias: str = "a", media_type: str = "all", codec: str = "all",
    duration_min_ms: int | None = None, duration_max_ms: int | None = None,
    resolution: str = "all",
) -> tuple[str, list[int | str]]:
    """Parameterized media conditions, applied before counts, pagination and ranking."""
    if media_type not in ("all", "photo", "video") or codec not in ("all", "h264", "hevc"):
        raise ValueError("invalid media or codec filter")
    if resolution not in ("all", "sd", "hd", "fhd", "4k"):
        raise ValueError("invalid resolution filter")
    if (duration_min_ms is not None and duration_min_ms < 0
            or duration_max_ms is not None and duration_max_ms < 0
            or duration_min_ms is not None and duration_max_ms is not None
            and duration_min_ms > duration_max_ms):
        raise ValueError("invalid duration range")
    current_video = ("EXISTS (SELECT 1 FROM asset_video_metadata vm WHERE vm.asset_id="
                     f"{asset_alias}.asset_id AND vm.input_revision={asset_alias}.sha256)")
    photo, _ = photo_asset_sql(asset_alias=asset_alias, require_location=True)
    mp4 = ("EXISTS (SELECT 1 FROM file_locations vl WHERE vl.asset_id="
           f"{asset_alias}.asset_id AND LOWER(SUBSTR(vl.relative_path,-4))='.mp4')")
    is_video = f"({current_video} OR ({mp4} AND NOT ({photo})))"
    pieces: list[str] = []
    parameters: list[int | str] = []
    if media_type == "photo":
        pieces.append(f"NOT {is_video}")
    elif media_type == "video":
        pieces.append(is_video)
    video_conditions = [f"vm.asset_id={asset_alias}.asset_id", f"vm.input_revision={asset_alias}.sha256"]
    if codec != "all":
        video_conditions.append("vm.video_codec=?")
        parameters.append(codec)
    if duration_min_ms is not None:
        video_conditions.append("vm.duration_ms>=?")
        parameters.append(int(duration_min_ms))
    if duration_max_ms is not None:
        video_conditions.append("vm.duration_ms<=?")
        parameters.append(int(duration_max_ms))
    bounds = {"sd": (None, 1280), "hd": (1280, 1920), "fhd": (1920, 3840), "4k": (3840, None)}
    if resolution != "all":
        low, high = bounds[resolution]
        video_conditions.append("vm.width IS NOT NULL AND vm.height IS NOT NULL")
        if low is not None:
            video_conditions.append("MAX(vm.width,vm.height)>=?")
            parameters.append(low)
        if high is not None:
            video_conditions.append("MAX(vm.width,vm.height)<?")
            parameters.append(high)
    if len(video_conditions) > 2:
        pieces.append("EXISTS (SELECT 1 FROM asset_video_metadata vm WHERE "
                      + " AND ".join(video_conditions) + ")")
    return (" AND ".join(pieces) if pieces else "1"), parameters


def is_video_path(relative_path: str) -> bool:
    name = str(relative_path).replace("\\", "/").rsplit("/", 1)[-1]
    return "." in name and ("." + name.rsplit(".", 1)[-1].casefold()) in VIDEO_EXTENSIONS


def non_video_location_sql(alias: str = "l") -> str:
    """SQL predicate for one registered, non-video location; alias is internal SQL."""
    video_patterns = " OR ".join(
        f"LOWER({alias}.relative_path) GLOB '*." + extension[1:] + "'"
        for extension in sorted(VIDEO_EXTENSIONS)
    )
    return f"NOT ({video_patterns})"
