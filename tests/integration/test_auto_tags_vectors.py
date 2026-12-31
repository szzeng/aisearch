import math

import lance
import lancedb
import pytest

from photo_search.indexing.store import LanceVectorIndex, _table_name
from photo_search.tags.scoring import LanceReader, Space


def test_real_lance_batch_validation_and_no_creation(tmp_path):
    space = Space("g", "s", "processor", 2)
    root = tmp_path / "vectors"
    root.mkdir()
    ldb, pa = LanceVectorIndex._dependencies()
    schema = LanceVectorIndex._schema(pa, 2)

    def row(i, **kw):
        return (
            dict(
                record_id=f"g:{i}",
                asset_id=i,
                generation_id="g",
                space_id="s",
                artifact_revision="embedding.v1",
                projection_revision=1,
                vector=[1.0, 0.0],
                source_ids=[],
                visible=True,
                **{},
            )
            | kw
        )

    rows = [row(i) for i in range(1, 261)]
    rows += [
        row(261, visible=False),
        row(262, projection_revision=2),
        row(263, vector=[0.0, 0.0]),
        row(264, vector=[math.nan, 0.0]),
        row(265, space_id="wrong"),
        row(266),
        row(266),
        row(267, record_id="bad"),
    ]
    lance.write_dataset(
        pa.Table.from_pylist(rows, schema=schema), str(root / (_table_name("g") + ".lance"))
    )
    reader = LanceReader(tmp_path, space)
    result = reader.read({i: 1 for i in range(1, 269)})
    assert all(result[i] == [1.0, 0.0] for i in range(1, 261))
    assert [result[i] for i in range(261, 269)] == [
        "NOT_VISIBLE",
        "REVISION_MISMATCH",
        "INVALID_VECTOR",
        "INVALID_VECTOR",
        "IDENTITY_MISMATCH",
        "DUPLICATE",
        "IDENTITY_MISMATCH",
        "MISSING",
    ]
    assert reader.read({}) == {}
    with pytest.raises(ValueError):
        reader.read({-1: 1})
    with pytest.raises(ValueError):
        LanceReader(tmp_path, Space("g", "s", "p", 3))
    with pytest.raises(FileNotFoundError):
        LanceReader(tmp_path, Space("missing", "s", "p", 2))
    assert len(lancedb.connect(str(root)).list_tables().tables) == 1


def test_incremental_positions_snapshot_change_and_cleanup(tmp_path):
    space = Space("g", "s", "processor", 2)
    root = tmp_path / "vectors"
    root.mkdir()
    _, pa = LanceVectorIndex._dependencies()
    schema = LanceVectorIndex._schema(pa, 2)
    path = root / (_table_name("g") + ".lance")

    def row(i, vector=None):
        return dict(
            record_id=f"g:{i}",
            asset_id=i,
            generation_id="g",
            space_id="s",
            artifact_revision="embedding.v1",
            projection_revision=1,
            vector=vector or [1.0, 0.0],
            source_ids=[],
            visible=True,
        )

    lance.write_dataset(
        pa.Table.from_pylist([row(i) for i in range(1, 9001)], schema=schema), str(path)
    )
    reader = LanceReader(tmp_path, space)

    class Observed:
        def __init__(self, inner):
            self.inner = inner
            self.scans = 0
            self.takes = []

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def to_batches(self, **kwargs):
            assert kwargs["columns"] == ["asset_id"]
            self.scans += 1
            return self.inner.to_batches(**kwargs)

        def take(self, indices, columns):
            self.takes.append(len(indices))
            return self.inner.take(indices, columns=columns)

    observed = Observed(reader.dataset)
    reader.dataset = observed
    assert reader.prepare_page() is False
    assert reader._offset <= 4096
    assert reader.prepare_page() is False
    assert reader._offset <= 8192
    assert reader.prepare_page() is True
    assert reader.read({1: 1, 5000: 1}) == {1: [1.0, 0.0], 5000: [1.0, 0.0]}
    assert reader.read({9000: 1}) == {9000: [1.0, 0.0]}
    assert observed.scans == 1
    assert max(observed.takes) <= 256
    lance.write_dataset(
        pa.Table.from_pylist([row(9001), row(1)], schema=schema), str(path), mode="append"
    )
    with pytest.raises(OSError):
        reader.read({9001: 1})
    assert reader._offset <= 4096
    while not reader.prepare_page():
        pass
    assert reader.read({1: 1, 9001: 1}) == {1: "DUPLICATE", 9001: [1.0, 0.0]}
    assert observed.scans == 2
    scratch = reader._temp
    assert scratch.is_dir()
    reader.close()
    assert not scratch.exists()
    with pytest.raises(ValueError):
        reader.prepare_page()


def test_prepare_failure_removes_temporary_index(tmp_path, monkeypatch):
    space = Space("g", "s", "p", 2)
    root = tmp_path / "vectors"
    root.mkdir()
    _, pa = LanceVectorIndex._dependencies()
    schema = LanceVectorIndex._schema(pa, 2)
    lance.write_dataset(
        pa.Table.from_pylist([], schema=schema), str(root / (_table_name("g") + ".lance"))
    )
    reader = LanceReader(tmp_path, space)

    class Broken:
        def __getattr__(self, name):
            return getattr(reader.dataset_original, name)

        def to_batches(self, **kwargs):
            raise OSError("broken scanner")

    reader.dataset_original = reader.dataset
    reader.dataset = Broken()
    with pytest.raises(OSError, match="broken scanner"):
        reader.prepare_page()
    assert list((tmp_path / "cache").glob("auto-tags-vector-pos-*")) == []
    reader.close()
