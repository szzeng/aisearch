"""Frozen V3-R2 trial recipes, evaluated on already cached text prototypes."""

import math

from photo_search.tags.scoring import score

_CUES = {"T030": 5, "T152": 3, "T063": 0, "T151": 0, "T061": 0, "T036": 0, "T083": 0}


def validate(key, prompts, method, ocr_mode, trial):
    if key == "T123":
        raise ValueError("sunrise requires corroborating evidence")
    if trial is None:
        if key == "T036":
            raise ValueError("sunset requires corroborating evidence")
        return
    if (
        key not in _CUES
        or not isinstance(trial, dict)
        or set(trial) != {"version", "old_cut", "cues"}
        or type(trial["version"]) is not int
        or trial["version"] != 1
        or type(trial["old_cut"]) not in (int, float)
        or not math.isfinite(trial["old_cut"])
        or not -1 <= trial["old_cut"] <= 1
        or not isinstance(trial["cues"], (tuple, list))
        or len(trial["cues"]) != _CUES[key]
        or any(
            type(x) not in (int, float) or not math.isfinite(x) or not -1 <= x <= 1
            for x in trial["cues"]
        )
        or len(prompts) != 3 * (2 + _CUES[key])
        or method != "mean"
        or ocr_mode != "none"
    ):
        raise ValueError("invalid trial recipe")


def dependent(rule):
    return bool(rule.get("trial") and rule["key"] in {"T152", "T036"})


def score_rules(images, prototypes, recipes, context, *, scorer=None):
    flat = {}
    for tag, groups in prototypes.items():
        if recipes[tag].get("trial"):
            for i, group in enumerate(groups):
                flat[(tag, i)] = [group]
        else:
            flat[(tag, 0)] = groups
    raw = (scorer or score)(images, flat)
    output = {}
    for asset, scores in raw.items():
        output[asset] = {}
        for tag in prototypes:
            rule = recipes[tag]
            if not rule.get("trial"):
                output[asset][tag] = (scores[(tag, 0)], None)
                continue
            values = [round(scores[(tag, i)] * 100000) for i in range(len(prototypes[tag]))]
            old, fresh, *cues = values
            trial = rule["trial"]
            old_cut = round(trial["old_cut"] * 100000)
            cut = round(rule["threshold"] * 100000)
            key = rule["key"]
            if key == "T036":
                result = fresh
                hit = bool(context.get(asset, (False, False))[1] and old > old_cut and fresh > cut)
            else:
                result = round(0.4 * old + 0.6 * fresh)
                if key == "T152" and context.get(asset, (False, False))[0]:
                    result += 2500
                result = max(-100000, min(100000, result))
                if key in {"T030", "T152"} and any(
                    v > round(c * 100000) for v, c in zip(cues, trial["cues"])
                ):
                    result = min(100000, result + (5000 if key == "T030" else 3000))
                if key == "T061":
                    result = min(100000, max(result, old - old_cut + cut))
                hit = result > cut
                if key == "T083":
                    hit = hit and old > old_cut
                if key in {"T030", "T063"}:
                    hit = hit or old > old_cut
            output[asset][tag] = (result / 100000, hit)
    return output
