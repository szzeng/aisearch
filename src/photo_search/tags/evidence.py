"""Explicit OCR corroboration of visual scores; never starts OCR or reads images."""

from __future__ import annotations

from photo_search.search.tokens import TOKENIZER_VERSION


def read_ocr(db, ids):
    result = {i: None for i in ids}
    if not result:
        return result
    marks = ",".join("?" for _ in result)
    rows = db.execute(
        f"""SELECT o.asset_id,o.ocr_document_id,o.input_revision,o.text_revision,
        o.processor_id,o.spec_revision,o.model_fingerprint,o.artifact_id,o.search_text,o.tokenizer_version
        FROM asset_ocr_text o JOIN assets a ON a.asset_id=o.asset_id AND a.sha256=o.input_revision
        WHERE o.tokenizer_version=? AND o.asset_id IN ({marks})""",
        (TOKENIZER_VERSION, *result),
    )
    for row in rows:
        result[row[0]] = tuple(row[1:])
    return result


def evaluate(recipe, score, evidence):
    mode = recipe.get("ocr_mode", "none")
    if mode == "none":
        return score > recipe["threshold"], "READY"
    if mode not in ("required", "optional"):
        raise ValueError("unknown OCR mode")
    if evidence is None and mode == "required":
        return False, "WAITING"
    text = evidence[-2].casefold() if evidence is not None else ""
    # OCR stores index_text, including spaces between adjacent CJK tokens.
    # Recipe terms use the same tokenizer. Do not match "art" inside "artist".
    padded = f" {text} "
    found = any(f" {term} " in padded for term in recipe["ocr_terms"])
    baseline = mode == "optional" and score > recipe["visual_threshold"]
    return bool(baseline or (found and score > recipe["threshold"])), "READY"
