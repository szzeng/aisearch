from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

import pytest

from photo_search.search.intent_plan import validate_plan_shape
from photo_search.search.personal_search import PersonalSearchCoordinator
from photo_search.search.unified_intent import parse_unified_intent


def catalog() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(
        "CREATE TABLE persons(person_id INTEGER PRIMARY KEY,name TEXT,merged_into INTEGER);"
        "CREATE TABLE person_aliases(person_id INTEGER,alias TEXT);"
        "CREATE TABLE person_collections(collection_id INTEGER PRIMARY KEY,instance_token TEXT,name TEXT,revision INTEGER);"
        "CREATE TABLE source_roots(source_id INTEGER PRIMARY KEY,display_name TEXT);"
        "INSERT INTO persons VALUES(1,'张三',NULL),(2,'李四',NULL),(3,'Alice',NULL),(4,'Ann',NULL),(5,'Anna',NULL);"
        "INSERT INTO person_aliases VALUES(1,'小张'),(2,'小李');"
        "INSERT INTO person_collections VALUES(10,'0123456789abcdef0123456789abcdef','同事',3),(11,'1123456789abcdef0123456789abcdef','同事团',1);"
        "INSERT INTO source_roots VALUES(20,'手机备份图库'),(21,'手机备份图库');"
    )
    return db


PLACES = [{"kind": "city", "key": "7", "name": "济南", "parent": "山东", "aliases": [], "source": "OSM"},
          {"kind": "city", "key": "8", "name": "上海", "parent": "中国", "aliases": [], "source": "OSM"}]


def parse(text: str):
    return parse_unified_intent(text, connection=catalog(), place_choices=PLACES, today=date(2026, 10, 9))


def test_date_intent_distinguishes_default_and_explicit_capture():
    ordinary = parse("2021年照片")
    assert ordinary["time_basis"] == "effective"
    for text in ("2021年真实拍摄", "真实拍摄时间在2021年"):
        plan = parse(text)
        assert plan["time_basis"] == "capture"
        assert plan["capture_from"] == "2021-01-01"
        assert plan["content_query"] is None


def test_legacy_strict_date_plan_replays_without_allowing_range_substitution():
    db = catalog()
    class Catalog:
        connection = db
        def read_one(self, sql, params=()):
            return db.execute(sql, params).fetchone()
        def read_all(self, sql, params=()):
            return db.execute(sql, params).fetchall()
    coordinator = PersonalSearchCoordinator(Catalog(), None)
    parsed = parse_unified_intent("2021年照片", connection=db, place_choices=[])
    legacy = {**parsed, "time_basis": "capture"}
    assert coordinator.validate(legacy, original_query="2021年照片", parsed=parsed)["time_basis"] == "capture"
    with pytest.raises(ValueError):
        coordinator.validate({**legacy, "capture_from": "2020-01-01"}, original_query="2021年照片", parsed=parsed)
    with pytest.raises(ValueError):
        coordinator.validate({**parsed, "effective_from": "2020-01-01", "effective_to_exclusive": "2021-01-01"},
                             original_query="2021年照片", parsed=parsed)
    strict = parse_unified_intent("2021年真实拍摄", connection=db, place_choices=[])
    with pytest.raises(ValueError):
        coordinator.validate({**strict, "time_basis": "effective"}, original_query="2021年真实拍摄", parsed=strict)


def coverage_catalog() -> sqlite3.Connection:
    db = catalog()
    db.execute("DELETE FROM source_roots WHERE source_id=21")
    db.execute(
        "INSERT INTO person_collections VALUES(12,'2123456789abcdef0123456789abcdef','AI',1)"
    )
    return db


@__import__("pytest").mark.parametrize(
    ("query", "expected"),
    [
        ("AI的照片", {"collection": 12, "content": None}),
        ("AI里的照片", {"collection": 12, "content": None}),
        ("AI里面的照片", {"collection": 12, "content": None}),
        ("AI中的照片", {"collection": 12, "content": None}),
        ("AI合集里的照片", {"collection": 12, "content": None}),
        ("AI的裙子", {"collection": 12, "content": "裙子"}),
        ("AI里的裙子", {"collection": 12, "content": "裙子"}),
        ("AI里面穿裙子的照片", {"collection": 12, "content": "穿裙子"}),
        ("2024年AI里的照片", {"collection": 12, "capture_from": "2024-01-01", "capture_to_exclusive": "2025-01-01", "content": None}),
        ("AI技术照片", {"collection": None, "content_contains": "AI技术"}),
        ("AI风格的照片", {"collection": None, "content_contains": "AI风格"}),
        ("AI或同事的照片", {"state": "unsupported", "collection": None}),
        ("AI和同事的照片", {"state": "unsupported", "collection": None}),
        ("张三的照片", {"person_ids": [1], "content": None}),
        ("张三或李四的照片", {"person_ids": [1, 2], "person_match": "any", "content": None}),
        ("张三和李四的合照", {"person_ids": [1, 2], "person_match": "all", "content": None}),
        ("张三与李四同框的照片", {"person_ids": [1, 2], "person_match": "all", "content": None}),
        ("张三和李四一起拍的照片", {"person_ids": [1, 2], "person_match": "all", "content": None}),
        ("张三和李四的照片", {"state": "needs_choice", "person_ids": [1, 2]}),
        ("济南的照片", {"place_key": "7", "content": None}),
        ("2024年济南的照片", {"place_key": "7", "capture_from": "2024-01-01", "capture_to_exclusive": "2025-01-01", "content": None}),
        ("去年济南的照片", {"place_key": "7", "capture_from": "2025-01-01", "capture_to_exclusive": "2026-01-01", "content": None}),
        ("2024年张三在济南拍的日落", {"place_key": "7", "capture_from": "2024-01-01", "capture_to_exclusive": "2025-01-01", "person_ids": [1], "content": "日落"}),
        ("济南路上的夜景", {"place_key": None, "content": "济南路上的夜景"}),
        ("济南或上海的照片", {"state": "unsupported", "place_key": None}),
        ("2024年10月的照片", {"capture_from": "2024-10-01", "capture_to_exclusive": "2024-11-01", "content": None}),
        ("今年10月的照片", {"capture_from": "2026-10-01", "capture_to_exclusive": "2026-11-01", "content": None}),
        ("去年8月的照片", {"capture_from": "2025-08-01", "capture_to_exclusive": "2025-09-01", "content": None}),
        ("去年夏天的照片", {"capture_from": "2025-06-01", "capture_to_exclusive": "2025-09-01", "content": None}),
        ("2024年10月到12月的照片", {"capture_from": "2024-10-01", "capture_to_exclusive": "2025-01-01", "content": None}),
        ("2024年10月到2024年12月的照片", {"capture_from": "2024-10-01", "capture_to_exclusive": "2025-01-01", "content": None}),
        ("2024年12月到10月的照片", {"state": "unsupported", "capture_from": None}),
        ("2024年10月到2025年12月的照片", {"state": "unsupported", "capture_from": None}),
        ("2024年或2025年的照片", {"state": "unsupported", "capture_from": None}),
        ("2020年入库照片", {"time_basis": "library", "library_from": "2020-01-01",
                            "library_to_exclusive": "2021-01-01", "capture_from": None, "content": None}),
        ("2020年导入的照片", {"time_basis": "library", "library_from": "2020-01-01",
                             "library_to_exclusive": "2021-01-01", "content": None}),
        ("没有拍摄日期的照片", {"capture_status": "unknown", "content": None}),
        ("拍摄日期待处理", {"capture_status": "pending", "content": None}),
        ("照片上写着2024年", {"capture_from": None, "content": "照片上写着2024年"}),
        ("手机备份图库里的照片", {"source_id": 20, "content": None}),
        ("手机备份图库的照片", {"source_id": 20, "content": None}),
        ("来自手机备份图库的照片", {"source_id": 20, "content": None}),
        ("手机备份图库里的张三照片", {"source_id": 20, "person_ids": [1], "content": None}),
        ("手机拍的照片", {"source_id": None, "content_contains": "手机拍"}),
    ],
)
def test_natural_language_coverage_contract(query: str, expected: dict[str, Any]) -> None:
    plan = parse_unified_intent(
        query, connection=coverage_catalog(), place_choices=PLACES,
        today=date(2026, 10, 10),
    )
    if "state" in expected:
        assert plan["state"] == expected["state"]
    if "collection" in expected:
        actual = plan.get("collection_scope")
        assert (actual or {}).get("collection_id") == expected["collection"]
    if "source_id" in expected:
        sources = [item["source_id"] for item in plan["candidates"] if item["type"] == "source"]
        assert sources == ([] if expected["source_id"] is None else [expected["source_id"]])
    for field in ("capture_from", "capture_to_exclusive", "place_key", "person_match",
                  "time_basis", "capture_status", "library_from", "library_to_exclusive"):
        if field in expected:
            assert plan.get(field) == expected[field]
    if "person_ids" in expected:
        assert plan["person_ids"] == expected["person_ids"]
    if "content" in expected:
        assert plan["content_query"] == expected["content"]
    if "content_contains" in expected:
        assert expected["content_contains"] in (plan["content_query"] or "")


def test_five_grounded_intents_and_content_are_resolved_from_original_query() -> None:
    plan = parse("2024年小张在济南拍的日落")
    assert plan["state"] == "ready"
    assert plan["capture_from"] == "2024-01-01"
    assert plan["person_ids"] == [1]
    assert plan["place_kind"] == "city" and plan["place_key"] == "7"
    assert plan["content_query"] == "日落"

    collection = parse("同事合集里的裙子")
    assert collection["collection_scope"]["collection_id"] == 10
    assert collection["content_query"] == "裙子"

    source = parse("手机备份图库里的小张照片")
    assert source["state"] == "needs_choice"
    assert {c["source_id"] for c in source["candidates"] if c["type"] == "source"} == {20, 21}
    assert source["person_ids"] == [1]


def test_visual_word_collision_stays_content_but_explicit_place_clause_is_available() -> None:
    solar = [{"kind": "city", "key": "gn:sun", "name": "太阳", "parent": "",
              "aliases": [], "source": "GEONAMES"}]
    for query in ("太阳", "太阳的照片", "照片里的太阳"):
        plan = parse_unified_intent(query, connection=coverage_catalog(), place_choices=solar)
        assert plan["place_kind"] is None
        assert plan["place_key"] is None
        assert "太阳" in (plan["content_query"] or "")

    explicit = parse_unified_intent("在太阳拍的照片", connection=coverage_catalog(), place_choices=solar)
    assert explicit["place_kind"] == "city"
    assert explicit["place_key"] == "gn:sun"


def test_conflicts_relations_and_unsupported_phrases_do_not_guess() -> None:
    assert parse("同事团的裙子")["collection_scope"]["collection_id"] == 11
    assert parse("小张和小李的合照")["person_match"] == "all"
    assert parse("小张或小李的照片")["person_match"] == "any"
    assert parse("小张和小李的照片")["state"] == "needs_choice"
    assert parse("排除小张的照片")["state"] == "unsupported"
    assert parse("上海或济南拍的照片")["state"] == "unsupported"
    place_and_collection = parse_unified_intent(
        "同事在济南的照片", connection=catalog(), place_choices=PLACES,
        today=date(2026, 10, 9),
    )
    assert place_and_collection["place_key"] == "7"
    assert place_and_collection["collection_scope"]["collection_id"] == 10
    assert place_and_collection["content_query"] is None


def test_same_person_canonical_name_and_identical_alias_are_one_candidate() -> None:
    db = catalog()
    db.execute("INSERT INTO person_aliases VALUES(3, 'Alice')")
    plan = parse_unified_intent(
        "Alice的照片", connection=db, place_choices=[], today=date(2026, 10, 9),
    )
    people = [item for item in plan["candidates"] if item["type"] == "person"]
    assert plan["state"] == "ready"
    assert plan["person_ids"] == [3]
    assert len(people) == 1


def test_same_named_verified_place_parent_and_child_resolve_to_broader_scope() -> None:
    plan = parse_unified_intent(
        "香港的照片", connection=catalog(), today=date(2026, 10, 9), place_choices=[
            {"kind": "country", "key": "hk-country", "name": "香港", "parent": "", "aliases": [],
             "source": "GEONAMES", "dataset_id": "geo-1"},
            {"kind": "city", "key": "hk-city", "name": "香港", "parent": "香港", "aliases": [],
             "source": "GEONAMES", "dataset_id": "geo-1", "_parent_key": "hk-country"},
        ],
    )
    assert plan["state"] == "ready"
    assert plan["place_kind"] == "country"
    assert plan["place_key"] == "hk-country"


def test_visual_text_and_old_years_are_preserved_or_parsed_with_context() -> None:
    assert parse("照片上写着2024年")["content_query"] == "照片上写着2024年"
    old = parse("1905年的照片")
    assert old["capture_from"] == "1905-01-01"
    assert old["capture_to_exclusive"] == "1906-01-01"
    assert parse("去年夏天的海边")["capture_from"] == "2025-06-01"
    assert parse("Alice夜景")["person_ids"] == [3]
    names = parse("Anna和Ann的合照")
    assert {c["person_id"] for c in names["candidates"] if c["type"] == "person"} == {4, 5}


def test_alias_place_name_is_removed_without_losing_the_photo_tail() -> None:
    plan = parse_unified_intent(
        "在杭州拍的照片", connection=catalog(),
        place_choices=[{"kind": "city", "key": "cn:2", "name": "杭州市", "aliases": ["杭州"]}],
    )
    assert plan["place_key"] == "cn:2"
    assert plan["content_query"] is None


def test_plan_validation_is_bounded_and_bound_to_original_text() -> None:
    plan = {"plan_version": 1, "original_query": "小张的照片", "content_query": None,
            "person_ids": [1], "person_match": "any", "candidates": []}
    assert validate_plan_shape(plan, original_query="小张的照片") is plan
    try:
        validate_plan_shape(plan, original_query="别的查询")
    except ValueError as error:
        assert "不一致" in str(error)
    else:
        raise AssertionError("a plan must be bound to the submitted original query")


def test_coordinator_rejects_client_plan_changes_outside_original_candidates() -> None:
    db = catalog()

    class Catalog:
        connection = db

        @staticmethod
        def read_one(sql: str, params: tuple[Any, ...] = ()):
            return db.execute(sql, params).fetchone()

        @staticmethod
        def read_all(sql: str, params: tuple[Any, ...] = ()):
            return db.execute(sql, params).fetchall()

    coordinator = PersonalSearchCoordinator(Catalog(), None)
    parsed = parse_unified_intent(
        "手机备份图库里的小张照片", connection=db, place_choices=[], today=date(2026, 10, 9),
    )
    valid = {**parsed, "source_id": 20}
    assert coordinator.validate(valid, original_query=parsed["original_query"], parsed=parsed)["source_id"] == 20

    for key, changed in (("content_query", "任意内容词"), ("source_id", 999), ("person_ids", [3])):
        tampered = dict(valid)
        tampered[key] = changed
        try:
            coordinator.validate(tampered, original_query=parsed["original_query"], parsed=parsed)
        except ValueError:
            pass
        else:
            raise AssertionError(f"tampered {key} must be rejected")


def test_source_candidate_spans_map_nfc_matches_back_to_decomposed_original() -> None:
    db = catalog()
    decomposed = "cafe\u0301图库里的日落"
    db.execute("UPDATE source_roots SET display_name='café图库'")
    plan = parse_unified_intent(decomposed, connection=db, place_choices=[])
    source = next(candidate for candidate in plan["candidates"] if candidate["type"] == "source")
    assert decomposed[source["start"]:source["end"]] == "cafe\u0301图库里的"
    assert plan["content_query"] == "日落"


def test_person_match_choice_keeps_capture_status_filter() -> None:
    plan = parse("张三和李四的照片没有拍摄日期")
    assert plan["state"] == "needs_choice"
    assert plan["choice_kind"] == "person_match"
    assert plan["capture_status"] == "unknown"
    assert plan["capture_from"] is None
    assert plan["capture_to_exclusive"] is None

@pytest.mark.parametrize("query", ["日落的照片", "日落的图片", "日落的视频", "在海边拍的照片", "美女的照片"])
def test_ordinary_content_reaches_unified_search_without_a_place(query: str) -> None:
    plan = parse(query)
    assert plan["state"] == "none"
    assert plan["place_key"] is None
    assert plan["content_query"] == query


def test_unknown_explicit_place_is_not_dropped_when_another_condition_matches() -> None:
    plan = parse("张三在未知地点拍的照片")
    assert plan["state"] == "unsupported"
    assert plan["notice"] and "改写查询" in plan["notice"]


def test_unknown_explicit_place_is_not_dropped_by_person_choice() -> None:
    plan = parse("张三和李四在未知地点拍的照片")
    assert plan["state"] == "unsupported"

@pytest.mark.parametrize("query", ["海报上写着不在火星区拍的视频", "海报上写着不在火星区拍的照片"])
def test_quoted_negative_location_does_not_block_search(query: str) -> None:
    assert parse(query)["state"] == "none"

@pytest.mark.parametrize("query", ["在火星区或月球市拍的视频", "在火星区或者月球市拍的照片"])
def test_unknown_multi_place_stops_before_search(query: str) -> None:
    plan = parse(query)
    assert plan["state"] == "unsupported"
    assert plan["notice"]
