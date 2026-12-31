"""Bounded, read-only image vector scoring for explicit tag jobs."""

from __future__ import annotations

import math
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from photo_search.config import vectors_dir
from photo_search.indexing.store import _table_name


@dataclass(frozen=True)
class Space:
    generation_id: str
    space_id: str
    processor_id: str
    dimension: int


class LanceReader:
    """Read a generation snapshot with a bounded, disposable scalar position index."""

    def __init__(self, data_root: Path, space: Space) -> None:
        self.space = space
        self._cache_root = Path(data_root) / "cache"
        self._temp = None
        self._positions = None
        self._batches = None
        self._offset = 0
        self._total = 0
        self._ready = False
        self._closed = False
        self.invalidations = 0
        path = vectors_dir(data_root) / (_table_name(space.generation_id) + ".lance")
        if not path.is_dir():
            raise FileNotFoundError(f"Vector generation does not exist: {path}")
        import lance

        self.dataset = lance.dataset(str(path))
        self._check_schema()

    def _check_schema(self) -> None:
        vector_type = self.dataset.schema.field("vector").type
        if getattr(vector_type, "list_size", None) != self.space.dimension:
            raise ValueError("Lance vector dimension mismatch")

    def _discard_positions(self) -> None:
        self._batches = None
        if self._positions is not None:
            self._positions.close()
            self._positions = None
        if self._temp is not None:
            shutil.rmtree(self._temp)
            self._temp = None
        self._offset = 0
        self._total = 0
        self._ready = False

    def close(self) -> None:
        if not self._closed:
            self._discard_positions()
            self._closed = True

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _refresh(self) -> bool:
        if self._closed:
            raise ValueError("Lance reader is closed")
        if self.dataset.version == self.dataset.latest_version:
            return False
        self.invalidations += 1
        self._discard_positions()
        self.dataset.checkout_latest()
        self._check_schema()
        return True

    def prepare_page(self) -> bool:
        """Index at most 4096 asset IDs; return whether this snapshot is ready."""
        try:
            self._refresh()
            if self._ready:
                return True
            if self._positions is None:
                self._cache_root.mkdir(parents=True, exist_ok=True)
                self._temp = Path(
                    tempfile.mkdtemp(prefix="auto-tags-vector-pos-", dir=self._cache_root)
                )
                self._positions = sqlite3.connect(self._temp / "positions.db")
                self._positions.execute(
                    "CREATE TABLE positions (asset_id INTEGER PRIMARY KEY, pos INTEGER NOT NULL, n INTEGER NOT NULL)"
                )
                self._total = self.dataset.count_rows()
                self._batches = iter(
                    self.dataset.to_batches(
                        columns=["asset_id"],
                        batch_size=4096,
                        batch_readahead=1,
                        fragment_readahead=1,
                        scan_in_order=True,
                        strict_batch_size=True,
                    )
                )
            batch = next(self._batches, None)
            if batch is None:
                if self._offset != self._total:
                    raise ValueError("incomplete Lance metadata scan")
                self._ready = True
                self._batches = None
            else:
                ids = batch.column("asset_id").to_pylist()
                if len(ids) > 4096:
                    raise ValueError("Lance exceeded metadata batch bound")
                if any(type(asset) is not int or asset <= 0 for asset in ids):
                    raise ValueError("Lance contains an invalid asset id")
                self._positions.executemany(
                    "INSERT INTO positions VALUES (?,?,1) ON CONFLICT(asset_id) DO UPDATE SET n=n+1",
                    ((asset, self._offset + i) for i, asset in enumerate(ids)),
                )
                self._positions.commit()
                self._offset += len(ids)
                if self._offset == self._total:
                    self._ready = True
                    self._batches = None
                elif self._offset > self._total:
                    raise ValueError("Lance metadata count changed")
            if self._refresh():
                return False
            return self._ready
        except BaseException:
            self._discard_positions()
            raise

    def read(self, expected: dict[int, int]) -> dict[int, list[float] | str]:
        if any(
            type(i) is not int or i <= 0 or type(rev) is not int or rev < 0
            for i, rev in expected.items()
        ):
            raise ValueError("invalid asset id or projection revision")
        if not expected:
            self._refresh()
            return {}
        if not self.prepare_page():
            raise OSError("Lance position index is not ready; retry after preparation")
        result: dict[int, list[float] | str] = {i: "MISSING" for i in expected}
        ids = sorted(expected)
        fields = [
            "asset_id",
            "visible",
            "space_id",
            "generation_id",
            "record_id",
            "artifact_revision",
            "projection_revision",
            "vector",
        ]
        for start in range(0, len(ids), 256):
            batch_ids = ids[start : start + 256]
            placeholders = ",".join("?" for _ in batch_ids)
            positions = list(
                self._positions.execute(
                    f"SELECT asset_id,pos,n FROM positions WHERE asset_id IN ({placeholders})",
                    batch_ids,
                )
            )
            single = []
            for asset, pos, count in positions:
                if count != 1:
                    result[asset] = "DUPLICATE"
                else:
                    single.append((asset, pos))
            if not single:
                continue
            rows = self.dataset.take([pos for _, pos in single], columns=fields).to_pylist()
            for (asset_id, _), row in zip(single, rows, strict=True):
                if row["asset_id"] != asset_id:
                    raise OSError("Lance physical position changed; retry")
                if (
                    row["generation_id"] != self.space.generation_id
                    or row["space_id"] != self.space.space_id
                    or row["record_id"] != f"{self.space.generation_id}:{asset_id}"
                    or row["artifact_revision"] != "embedding.v1"
                ):
                    result[asset_id] = "IDENTITY_MISMATCH"
                elif row["visible"] is not True:
                    result[asset_id] = "NOT_VISIBLE"
                elif row["projection_revision"] != expected[asset_id]:
                    result[asset_id] = "REVISION_MISMATCH"
                else:
                    try:
                        vector = _unit(row["vector"], self.space.dimension, require_unit=True)
                    except (ValueError, TypeError):
                        result[asset_id] = "INVALID_VECTOR"
                    else:
                        result[asset_id] = vector.tolist()
        if self._refresh():
            raise OSError("Lance snapshot changed during read; retry")
        return result


def _unit(
    vector: object, dimension: int | None = None, *, require_unit: bool = False
) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    if array.ndim != 1 or not array.size or (dimension is not None and array.size != dimension):
        raise ValueError("invalid vector dimension")
    if not np.isfinite(array).all():
        raise ValueError("non-finite vector")
    length = float(np.linalg.norm(array))
    if not math.isfinite(length) or length <= 1e-8:
        raise ValueError("invalid vector norm")
    if require_unit and abs(length - 1.0) > 0.002:
        raise ValueError("vector is not normalized")
    return array / length


def score(
    images: dict[int, list[float]], prototypes: dict[int, list[list[float]]]
) -> dict[int, dict[int, float]]:
    result: dict[int, dict[int, float]] = {image: {} for image in images}
    dimension: int | None = None
    image_rows = []
    for vector in images.values():
        row = _unit(vector, dimension)
        dimension = len(row)
        image_rows.append(row)
    vectors: list[tuple[int, np.ndarray]] = []
    for tag, values in prototypes.items():
        if not values:
            raise ValueError("tag has no prototypes")
        for value in values:
            row = _unit(value, dimension)
            dimension = len(row)
            vectors.append((tag, row))
    if not image_rows:
        return result
    matrix = np.stack(image_rows)
    for start in range(0, len(vectors), 32):
        group = vectors[start : start + 32]
        # The contraction order must not depend on the number of other prompts
        # in the block: that could flip an exact threshold tie.
        similarities = np.einsum(
            "ik,jk->ij", matrix, np.stack([row for _, row in group]), optimize=False
        )
        np.clip(similarities, -1.0, 1.0, out=similarities)
        for col, (tag, _) in enumerate(group):
            for pos, image in enumerate(images):
                value = float(similarities[pos, col])
                current = result[image].get(tag)
                if current is None or value > current:
                    result[image][tag] = value
    return result


class QwenTextEncoder:
    def __init__(self, data_root: Path, space: Space) -> None:
        self.data_root = Path(data_root)
        self.space = space
        self.cancelled = lambda: False

    def encode(self, texts: list[str]) -> dict[str, list[float] | None]:
        if len(texts) > 32 or any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ValueError("expected at most 32 nonempty prompt strings")
        if not texts:
            return {}
        from photo_search.models.embedding.base import QWEN_ADAPTER
        from photo_search.models.embedding.factory import build_adapter
        from photo_search.models.embedding.registry import registry_for
        from photo_search.runtime.background_slot import (
            BackgroundSlotBusy,
            background_model_slot,
            foreground_model_waiting,
        )

        registry = registry_for(self.data_root)
        entry = registry.for_processor(self.space.processor_id)
        if (
            entry.adapter != QWEN_ADAPTER
            or entry.identity.space_id != self.space.space_id
            or entry.identity.dimension != self.space.dimension
            or not entry.installed
        ):
            raise ValueError("installed Qwen model does not match vector space")
        with background_model_slot(timeout=0):
            if self.cancelled():
                raise BackgroundSlotBusy("tag job interrupted before loading")
            adapter = build_adapter(
                entry.model_dir, entry.manifest_path, device_policy="gpu_required"
            )
            try:
                adapter.load()
                result = {}
                for prompt in dict.fromkeys(texts):
                    if foreground_model_waiting() or self.cancelled():
                        raise BackgroundSlotBusy(
                            "foreground search is waiting; retry text encoding"
                        )
                    output = adapter.encode_text(prompt)
                    try:
                        result[prompt] = _unit(output, self.space.dimension).tolist()
                    except (TypeError, ValueError):
                        # Only dependent rules fail. Model/driver exceptions still
                        # propagate to the shared retry or blocked state.
                        result[prompt] = None
                return result
            finally:
                adapter.close()
