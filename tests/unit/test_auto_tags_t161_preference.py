"""Offline T161 preference checks on small synthetic vectors only."""

import numpy as np
import pytest

from tools.evaluation import auto_tags_t161_preference as pref


def test_export_refuses_wrong_key_or_inconsistent_reasons():
    page = dict(key=pref.REASONS, stage=pref.reasons.STAGE, ids=["T161"], names=["美女"])
    values = [pref.PREF] * 7 + ["unsure"] * 5 + ["no_adult_woman"]
    export = dict(
        key=pref.REASONS,
        stage=page["stage"],
        topicIds=page["ids"],
        topics=page["names"],
        counts=[13, 0],
        cuts=[],
        methods=[],
        pictures=[],
        checks={},
        answers={str(i): v for i, v in enumerate(values)},
        judgments=[dict(photo=i + 1, topic="美女", reason=v) for i, v in enumerate(values)],
    )
    assert pref.reason_values(page, export) == values
    with pytest.raises(ValueError, match="wrong reason"):
        pref.reason_values(page, dict(export, key="wrong"))
    export["judgments"][0]["reason"] = "unsure"
    with pytest.raises(ValueError, match="mismatched"):
        pref.reason_values(page, export)


def test_neighbor_and_ignored_labels_never_become_references():
    # 0 held; 1 close to held; 2,3 usable; 4..6 are not aesthetic judgments.
    labels = np.array(["yes", "yes", "yes", pref.PREF, "unsure", "no_adult_woman", "other_no"])
    hist = np.eye(7)
    hist[0, 1] = hist[1, 0] = 0.93
    sim = hist.copy()
    sim[2, 4] = sim[4, 2] = 0.98
    hold = np.arange(7) == 0
    args = (np.arange(7), sim, hist, labels, hold)
    pred, active, counts = pref.fold(*args, 0.90)
    assert counts == [1, 1]
    assert np.flatnonzero(~active).tolist() == [2, 3, 4]
    assert pref.fold(*args, 0.97)[2] == [2, 1]
    labels[0] = labels[1] = pref.PREF
    sim[:, [0, 1, 4, 5, 6]] = 0.999
    np.testing.assert_array_equal(pred, pref.fold(*args, 0.90)[0])
    labels[3] = "unsure"
    with pytest.raises(ValueError, match="missing reference"):
        pref.fold(*args, 0.90)


def test_preserve_slots_and_ties():
    active = np.array([False, True, True, True, False, True])
    selected = pref.select(np.array([-3, 0, 2, 2, 10, 2]), active, 3)
    assert selected.tolist() == [True, False, True, True, False, False]
    assert pref.select(np.zeros(6), active, 3).tolist() == [True] * 3 + [False] * 3
    # With no exchangeable slot, even a perfect signal must leave the top group alone.
    for fixed in ([True, True, False, False], [False, False, True, True]):
        assert pref.select(np.arange(4), np.array(fixed), 2).tolist() == [True, True, False, False]


def synthetic():
    x = np.eye(16)
    # Leave two unlabelled candidates either side of the cutoff for every split.
    ids = np.array([0, 1, 2, 3, 8, 9, 10, 11, 12, 13])
    # Each class shares a direction but no two photos are near-duplicates.
    for i in ids[:8]:
        x[i, i % 2 + 14] = 1
    x /= np.linalg.norm(x, axis=1)[:, None]
    return (
        x,
        np.zeros(16),
        ids,
        np.array(["yes", pref.PREF] * 4 + ["unsure", "other_no"]),
        np.array([1] * 4 + [2] * 4 + [1, 2]),
    )


def test_perfect_signal_beats_tied_word_without_training_leakage():
    result = pref.evaluate(*synthetic(), budget=6)
    assert result["outside"] == {"unsure": 1, "other_no": 1}
    assert result == pref.evaluate(*synthetic(), budget=6)
    for check in result["checks"].values():
        pair = check["pairwise"]
        assert pair["pairs"] == 16 and pair["minimum_references"] == [3, 3]
        assert pair["wins"]["word"] == 8 and pair["wins"]["contrast"] == 16
        assert check["balanced"]["word"] == [[2, 2, 0, 0, 0]] * 20
        assert check["balanced"]["contrast"] == [[4, 0, 0, 0, 0]] * 20
        for row in check["rounds"]:
            assert row["references"] == [2, 2]
            for m in row["methods"].values():
                assert np.array_equal(
                    np.array(m["hits"]) - m["added"] + m["dropped"], row["methods"]["word"]["hits"]
                )


def test_invalid_vectors_duplicate_photos_and_pool_miss_stop():
    x, word, ids, labels, rounds = synthetic()
    with pytest.raises(ValueError, match="invalid"):
        pref.evaluate(x * 2, word, ids, labels, rounds, 4)
    with pytest.raises(ValueError, match="invalid"):
        pref.evaluate(x, word, ids % 9, labels, rounds, 4)
    with pytest.raises(ValueError, match="outside candidate pool"):
        pref.evaluate(x, word, ids, labels, rounds, 5)


def test_seven_fold_coverage_and_identical_partitions_across_limits(monkeypatch):
    labels = np.repeat(pref.KINDS, [60, 7, 1, 5, 8])
    seen = []

    def capture(raw, sim, hist, labels, where, hold, limit, budget):
        seen.append(hold.copy())
        return {"methods": {name: {"hits": [0] * 5} for name in pref.METHODS}}

    monkeypatch.setattr(pref, "comparison", capture)
    for limit in (0.97, 0.90):
        pref.balanced_checks(None, None, None, labels, None, limit, 216)
    partitions = np.array(seen).reshape(2, 20, 7, 81)
    np.testing.assert_array_equal(partitions[0], partitions[1])
    assert (partitions.sum(axis=2) == 1).all()
    assert (partitions[:, :, :, labels == pref.PREF].sum(axis=3) == 1).all()
    assert len(np.unique(partitions[0], axis=0)) == 20
