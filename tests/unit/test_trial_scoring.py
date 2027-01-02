import json

import numpy as np
import pytest

from photo_search.tags import trial_scoring
from photo_search.tags.runs import Rule, _combine


def recipe(key, cues=(), old_cut=0.4, threshold=0.5):
    return Rule(
        key,
        tuple(f"p{i}" for i in range(6 + 3 * len(cues))),
        threshold,
        trial={"version": 1, "old_cut": old_cut, "cues": cues},
    )


def test_binding_and_sunset_restrictions():
    rule = recipe("T036")
    assert json.loads(rule.serialize())["trial"]["version"] == 1
    with pytest.raises(ValueError):
        Rule("T036", ("ordinary",), 0.2).serialize()
    with pytest.raises(ValueError):
        recipe("T123").serialize()
    with pytest.raises(ValueError):
        recipe("T152").serialize()
    with pytest.raises(ValueError):
        Rule(
            "T036", ("a",) * 6, 0.1, trial={"version": 1, "old_cut": float("nan"), "cues": ()}
        ).serialize()


def test_each_three_prompts_form_own_mean():
    rule = json.loads(recipe("T036").serialize())
    cache = {f"p{i}": np.array([1.0, 0.0] if i < 3 else [0.0, 1.0]) for i in range(6)}
    assert _combine({1: rule}, cache)[1] == [[1.0, 0.0], [0.0, 1.0]]


def test_sunset_requires_both_scores_and_period(monkeypatch):
    rule = json.loads(recipe("T036").serialize())
    monkeypatch.setattr(
        trial_scoring,
        "score",
        lambda images, _: {i: {(1, 0): old, (1, 1): fresh} for i, (old, fresh) in images.items()},
    )
    images = {1: (0.41, 0.51), 2: (0.4, 0.51), 3: (0.41, 0.5), 4: (0.41, 0.51)}
    result = trial_scoring.score_rules(
        images, {1: [[], []]}, {1: rule}, {i: (False, i != 4) for i in images}
    )
    assert [result[i][1][1] for i in images] == [True, False, False, False]


@pytest.mark.parametrize(
    "key,cues,old,fresh,context,expected",
    [
        ("T030", (0.8,) * 5, 0.41, 0.1, (False, False), True),
        ("T063", (), 0.41, 0.1, (False, False), True),
        ("T151", (), 0.4, 0.9, (False, False), True),
        ("T152", (0.8,) * 3, 0.49, 0.49, (True, False), True),
        ("T061", (), 0.41, 0.1, (False, False), True),
        ("T083", (), 0.41, 0.8, (False, False), True),
        ("T083", (), 0.41, 0.2, (False, False), False),
        ("T083", (), 0.4, 0.9, (False, False), False),
    ],
)
def test_trial_branches(monkeypatch, key, cues, old, fresh, context, expected):
    rule = json.loads(recipe(key, cues).serialize())
    values = [old, fresh, *([0.1] * len(cues))]
    monkeypatch.setattr(
        trial_scoring, "score", lambda images, _: {1: {(1, i): v for i, v in enumerate(values)}}
    )
    result = trial_scoring.score_rules({1: [1.0]}, {1: [[]] * len(values)}, {1: rule}, {1: context})
    assert result[1][1][1] is expected
