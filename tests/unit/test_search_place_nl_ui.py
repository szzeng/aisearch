"""Bounded natural-place parsing and live search-script state checks."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from photo_search.places.natural_search import parse_place_query

CHOICES = [
    {"kind": "province", "key": "sd", "name": "山东省", "parent": "", "aliases": ["山东"]},
    {"kind": "city", "key": "jn", "name": "济南", "parent": "山东省", "aliases": ["济南市", "Jinan"]},
    {"kind": "province", "key": "zj", "name": "浙江省", "parent": "", "aliases": []},
    {"kind": "city", "key": "hz", "name": "杭州市", "parent": "浙江省", "aliases": ["杭州"]},
    {"kind": "district", "key": "cn:west", "name": "西湖区", "parent": "浙江省 · 杭州市", "aliases": []},
    {"kind": "city", "key": "qd", "name": "青岛", "parent": "山东省", "aliases": ["青岛市"]},
]


@pytest.mark.parametrize(
    ("query", "expected_place", "expected_content"),
    [
        ("济南", "jn", ""),
        ("济南。", "jn", ""),
        ("济南，夜景", "jn", "夜景"),
        ("济南的照片", "jn", ""),
        ("在济南拍的照片", "jn", ""),
        ("找一下在济南拍摄的所有照片", "jn", ""),
        ("济南的日落", "jn", "日落"),
        ("在济南拍的日落照片", "jn", "日落"),
        ("帮我找济南拍的夜景", "jn", "夜景"),
        ("济南 夜景", "jn", "夜景"),
        ("日落照片，在济南拍的", "jn", "日落"),
        ("山东省济南市拍的照片", "jn", ""),
        ("在杭州西湖区拍的日落", "cn:west", "日落"),
        ("在 济南 拍的 日落", "jn", "日落"),
        ("Jinan 的 日落", "jn", "日落"),
    ],
)
def test_natural_place_queries_preserve_content_and_map_original_offsets(
    query: str, expected_place: str, expected_content: str
) -> None:
    result = parse_place_query(query, CHOICES)
    assert result["state"] == "recognized"
    assert result["choices"][0]["key"] == expected_place
    assert result["content_query"] == expected_content


@pytest.mark.parametrize(
    "query",
    [
        "老照片",
        "照片里的文字",
        "济南路上的夜景",
        "巴黎风格的房间",
    ],
)
def test_non_location_mentions_are_not_promoted_to_place_filters(query: str) -> None:
    result = parse_place_query(query, CHOICES)
    assert result["state"] is None
    assert result["notice"] is None


@pytest.mark.parametrize("query", ["太阳", "太阳的照片", "照片里的太阳"])
def test_common_visual_collision_word_is_not_promoted_to_a_place(query: str) -> None:
    choices = [{"kind": "city", "key": "gn:sun", "name": "太阳", "parent": "", "aliases": [], "source": "GEONAMES"}]
    result = parse_place_query(query, choices)
    assert result["state"] is None
    assert result["content_query"] is None
    assert result["notice"] is None


def test_explicit_shooting_clause_can_still_select_a_visual_collision_place() -> None:
    choices = [{"kind": "city", "key": "gn:sun", "name": "太阳", "parent": "", "aliases": [], "source": "GEONAMES"}]
    result = parse_place_query("在太阳拍的照片", choices)
    assert result["state"] == "recognized"
    assert result["choices"][0]["key"] == "gn:sun"


def test_visual_collision_in_content_does_not_hide_another_explicit_place_clause() -> None:
    choices = [
        {"kind": "city", "key": "gn:sun", "name": "太阳", "parent": "", "aliases": [], "source": "GEONAMES"},
        {"kind": "city", "key": "osm:shenzhen", "name": "深圳市", "parent": "广东省", "aliases": ["深圳"], "source": "OSM"},
    ]
    result = parse_place_query("太阳的照片，在深圳拍的", choices)
    assert result["state"] == "recognized"
    assert result["choices"][0]["key"] == "osm:shenzhen"
    assert result["content_query"] == "太阳"


@pytest.mark.parametrize("query", ["不是在济南拍的照片", "济南或青岛的照片"])
def test_negative_and_multiple_locations_are_preserved_without_a_hard_filter(query: str) -> None:
    result = parse_place_query(query, CHOICES)
    assert result["state"] == "unresolved"
    assert result["choices"] == []
    assert result["notice"]


def test_real_same_name_choices_keep_their_own_content_and_parent_context() -> None:
    choices = [
        {"kind": "city", "key": "local:1", "name": "西湖", "parent": "杭州", "aliases": []},
        {"kind": "district", "key": "cn:2", "name": "西湖", "parent": "浙江省 · 杭州市", "aliases": []},
    ]
    result = parse_place_query("西湖的日落", choices)
    assert result["state"] == "ambiguous"
    assert result["content_query"] == "日落"
    assert {choice["key"]: choice["content_query"] for choice in result["choices"]} == {
        "local:1": "日落",
        "cn:2": "日落",
    }


def test_osm_is_default_for_unqualified_same_name_place() -> None:
    choices = [
        {"kind": "city", "key": "osm:shenzhen", "name": "深圳市", "parent": "广东省", "aliases": ["深圳"], "source": "OSM"},
        {"kind": "city", "key": "gn:shenzhen-tw", "name": "深圳", "parent": "台湾", "aliases": [], "source": "GEONAMES"},
    ]
    for query, content in [("深圳", ""), ("深圳的海边", "海边")]:
        result = parse_place_query(query, choices)
        assert result["state"] == "recognized"
        assert result["choices"][0]["key"] == "osm:shenzhen"
        assert result["content_query"] == content


def test_explicit_parent_selects_only_verified_child() -> None:
    choices = [
        {"kind": "city", "key": "osm:shenzhen", "name": "深圳市", "parent": "广东省", "aliases": ["深圳"], "source": "OSM"},
        {"kind": "city", "key": "gn:shenzhen-tw", "name": "深圳", "parent": "台湾", "aliases": [], "source": "GEONAMES"},
        {"kind": "province", "key": "gn:taiwan", "name": "台湾", "parent": "", "aliases": [], "source": "GEONAMES"},
    ]
    result = parse_place_query("台湾的深圳", choices)
    assert result["state"] == "recognized"
    assert result["choices"][0]["key"] == "gn:shenzhen-tw"


def test_osm_fallback_and_distinct_osm_duplicates() -> None:
    geonames = [{"kind": "city", "key": "gn:tokyo", "name": "东京", "parent": "日本", "aliases": [], "source": "GEONAMES"}]
    result = parse_place_query("东京", geonames)
    assert result["state"] == "recognized"
    assert result["choices"][0]["key"] == "gn:tokyo"

    duplicate_osm = [
        {"kind": "city", "key": "osm:1", "name": "朝阳", "parent": "甲省", "aliases": [], "source": "OSM"},
        {"kind": "district", "key": "osm:2", "name": "朝阳", "parent": "乙省", "aliases": [], "source": "OSM"},
    ]
    result = parse_place_query("朝阳", duplicate_osm)
    assert result["state"] == "ambiguous"
    assert {choice["key"] for choice in result["choices"]} == {"osm:1", "osm:2"}


def test_same_named_verified_parent_and_child_prefers_the_broader_parent() -> None:
    choices = [
        {"kind": "country", "key": "hk-country", "name": "香港", "parent": "", "aliases": [],
         "source": "GEONAMES", "dataset_id": "geo-1"},
        {"kind": "city", "key": "hk-city", "name": "香港", "parent": "香港", "aliases": [],
         "source": "GEONAMES", "dataset_id": "geo-1", "_parent_key": "hk-country"},
    ]
    result = parse_place_query("香港的照片", choices)
    assert result["state"] == "recognized"
    assert result["choices"][0]["key"] == "hk-country"
    assert "_parent_key" not in result["choices"][0]

    unrelated = [choices[0], {**choices[1], "_parent_key": "other-country"}]
    result = parse_place_query("香港的照片", unrelated)
    assert result["state"] == "ambiguous"
    assert {choice["key"] for choice in result["choices"]} == {"hk-country", "hk-city"}

    city_parent = [
        {**choices[0], "kind": "city", "key": "parent-city"},
        {**choices[1], "_parent_key": "parent-city"},
    ]
    result = parse_place_query("香港的照片", city_parent)
    assert result["state"] == "ambiguous"


def test_unavailable_parent_data_does_not_invent_a_hierarchy() -> None:
    result = parse_place_query(
        "山东省济南市拍的日落",
        [{"kind": "city", "key": "jn", "name": "济南", "parent": "", "aliases": ["济南市"]}],
    )
    assert result["state"] == "unresolved"
    assert result["choices"] == []
    assert "无法确认" in result["notice"]


def test_missing_place_directory_keeps_an_explicit_place_phrase_as_unresolved() -> None:
    result = parse_place_query("在未知地点拍的照片", [])
    assert result["state"] == "unresolved"
    assert result["choices"] == []
    assert "没有可确认的地点" in result["notice"]


def test_place_cancel_and_ambiguous_choice_use_the_current_content() -> None:
    node = shutil.which("node")
    assert node is not None, "Node is required for the search-page interaction check"
    script = r"""
const fs = require("fs"), vm = require("vm"), assert = require("assert/strict");
class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.events={}; this.hidden=false; this.value=""; this.className=""; }
  set textContent(value) { this.text=String(value); this.children=[]; }
  get textContent() { return this.text || this.children.map(child=>child.textContent).join(""); }
  get firstChild() { return this.children[0] || null; }
  appendChild(child) { this.children.push(child); return child; }
  setAttribute(name, value) { this[name]=String(value); }
  removeChild(child) { this.children.splice(this.children.indexOf(child),1); }
  addEventListener(name, callback) { this.events[name]=callback; }
  fire(name) { if(this.events[name]) this.events[name]({preventDefault(){}}); }
}
const elements=new Map(), get=id=>{ if(!elements.has(id)) elements.set(id,new Element("div")); return elements.get(id); };
const sent=[], timers=new Map();let timerId=0;
function runFilterTimers(){for(const [id,t] of [...timers])if(t.delay===400){timers.delete(id);t.fn();}}
const context={URLSearchParams,encodeURIComponent,isFinite,console,setTimeout(fn,delay){const id=++timerId;timers.set(id,{fn,delay});return id;},clearTimeout(id){timers.delete(id);},
  document:{readyState:"loading",cookie:"ps_csrf=synthetic",addEventListener(){},getElementById:get,createElement:tag=>new Element(tag)},
  window:{addEventListener(){},location:{href:"/search",search:""},sessionStorage:{removeItem(){},setItem(){},getItem(){return null;}}},
  fetch:async(_url,options)=>{if(options&&options.body) sent.push(JSON.parse(options.body)); return {ok:true,status:200,headers:{get:()=>"application/json"},json:async()=>({unsupported_intent:true,notice:"test"})};}};
let code=fs.readFileSync("src/photo_search/web/search.js","utf8");
code=code.replace('  if (document.readyState === "loading")',
 '  globalThis.ui={state,showPlaceChoices,renderIntentChips,cancelAutomaticPlace,ordinaryContentAfterPlaceCancel,sendSearch,setCommitted(value){committedQuery=value;},setElements(value){els=value;}};\n  if (document.readyState === "loading")');
vm.createContext(context); vm.runInContext(code,context);
const ui=context.ui, query=get("query-text"), grid=get("grid");
  ui.setElements({resultPlaceScope:get("scope"),queryStatus:get("status"),queryText:query,resultGrid:grid,
    resultIntentScope:get("intent"),resultNotices:get("notices"),loadMore:get("more"),candidateTimeToggle:get("candidate-time"),queryActions:get("actions"),
    querySource:get("source"),queryAvailability:get("availability"),queryPlaceState:get("place-state"),
    queryPlaceIds:get("place-ids"),queryDescendants:get("descendants"),queryCaptureFrom:get("capture-from"),
    queryCaptureTo:get("capture-to"),queryPageSize:get("page-size"),queryPersonMatch:get("person-match"),
    personEcho:get("person-echo"),captureEcho:get("capture-echo"),captureState:get("capture-state"),
    searchPreviewNav:get("preview-nav"),searchPreviewPosition:get("preview-position"),
    searchPreviewPrev:get("preview-prev"),searchPreviewNext:get("preview-next")});
  get("page-size").value="20";get("availability").value="any";get("place-state").value="any";
  get("descendants").value="true";get("person-match").value="any";
ui.state.search.loading=true;
ui.showPlaceChoices({original_query:"西湖的日落",content_query:"日落",place_choices:[
 {kind:"city",key:"local:1",name:"西湖",parent:"杭州",content_query:"日落"},
 {kind:"district",key:"cn:2",name:"西湖",parent:"浙江省 · 杭州市",content_query:"日落"}]});
assert.equal(get("scope").children.length,3);
get("scope").children[1].fire("click");
assert.equal(ui.state.search.placeAware.content_query,"日落");
assert.equal(ui.state.search.placeAware.place_key,"local:1");
query.value="在济南拍的照片";ui.setCommitted(query.value);
ui.state.search.sessionId="old-session"; ui.state.search.cursor="old-cursor"; ui.state.search.binding="old-binding";
ui.state.search.intentPlan={original_query:query.value,content_query:"",place_kind:"city",place_key:"jn",place_name:"济南",place_selection:{kind:"city",key:"jn",source:"OSM"},person_ids:[]};
ui.state.search.placeAware={original_query:query.value,content_query:"",place_kind:"city",place_key:"jn",place_name:"济南"};
get("scope").textContent="";
ui.renderIntentChips(ui.state.search.intentPlan);
assert.equal(get("intent").children.length,2,"plan and place echo render as one cancelable chip");
assert.equal(get("scope").children.length,0,"confirmed place echo is not rendered in a second container");
get("intent").children[1].fire("click");runFilterTimers();
assert.equal(query.value,"");
assert.equal(ui.state.search.placeAware.place_cancelled,true);
assert.equal(ui.state.search.sessionId,null); assert.equal(ui.state.search.cursor,null); assert.notEqual(ui.state.search.binding,"old-binding");
assert.equal(ui.state.search.intentPlan,null,"a pure place plan is not retained after cancellation");
assert.match(get("status").textContent,/正在搜索|正在更新筛选/);
assert.equal(ui.ordinaryContentAfterPlaceCancel({original_query:"太阳的照片",place_name:"太阳"}),"太阳");
assert.equal(ui.ordinaryContentAfterPlaceCancel({original_query:"在深圳拍的照片",place_name:"深圳"}),"");
query.value="太阳";ui.setCommitted(query.value);
ui.state.search.placeAware={original_query:"太阳的照片",content_query:"",place_kind:"city",place_key:"gn:sun",place_name:"太阳"};
ui.state.search.sessionId="stale-session";ui.state.search.cursor="stale-cursor";ui.state.search.binding="stale-binding";
ui.cancelAutomaticPlace(ui.state.search.placeAware,null);runFilterTimers();
assert.equal(query.value,"太阳","cancelling a colliding place keeps the name as ordinary content");
assert.equal(ui.state.search.placeAware.place_cancelled,true);
assert.equal(ui.state.search.sessionId,null);assert.equal(ui.state.search.cursor,null);assert.notEqual(ui.state.search.binding,"stale-binding");
const cancelled=sent.find(body=>body.place_cancelled && body.text === "太阳");
assert.ok(cancelled,"the retry payload carries the place-cancelled tombstone");
assert.equal(cancelled.content_query,"太阳");assert.equal(cancelled.text,"太阳");
;(async()=>{
  let resolveFetch;
  context.fetch=(_url,options)=>{
    if(options&&options.body) sent.push(JSON.parse(options.body));
    return new Promise(resolve=>{resolveFetch=resolve;});
  };
  query.value="在济南拍的照片";
  ui.state.search.placeAware={original_query:query.value,content_query:"",place_kind:"city",place_key:"jn",place_name:"济南"};
  ui.state.search.intentPlan={original_query:query.value,content_query:"",place_kind:"city",place_key:"jn",place_name:"济南",person_ids:[]};
  const oldResponse=ui.sendSearch(false);
  assert.equal(typeof resolveFetch,"function","the old request is held in flight");
  ui.cancelAutomaticPlace(ui.state.search.placeAware,ui.state.search.intentPlan);
  const cancelStatus=get("status").textContent;
  resolveFetch({ok:true,status:200,headers:{get:()=>"application/json"},
    json:async()=>({unsupported_intent:true,notice:"stale response must not replace cancellation state"})});
  await oldResponse;
  assert.equal(ui.state.search.placeAware.place_cancelled,true,"late response cannot restore the cancelled place");
  assert.equal(ui.state.search.intentPlan,null,"late response cannot restore the old intent plan");
  assert.equal(get("status").textContent,cancelStatus,"late success cannot replace the cancellation notice");
  assert.equal(ui.state.search.sessionId,null);assert.equal(ui.state.search.cursor,null);
  assert.equal(ui.state.search.hits.length,0);assert.equal(get("grid").children.length,0);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [node, "-e", script], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=10
    )
    assert result.returncode == 0, result.stderr

@pytest.mark.parametrize("query", [
    "日落", "日落照片", "日落的照片", "日落的图片", "日落视频", "日落的视频",
    "晚霞的图片", "小狗的照片", "美食的照片", "海边的照片", "红色的照片",
    "黑白风格的照片", "森林的风景", "城市夜景", "在海边拍的照片", "在家里拍的照片",
])
def test_ordinary_content_does_not_infer_unknown_place(query: str) -> None:
    result = parse_place_query(query, CHOICES)
    assert result["state"] is None
    assert result["notice"] is None

@pytest.mark.parametrize("query", ["和平风格的照片", "长城脚下的日落"])
def test_place_name_substrings_do_not_force_a_filter(query: str) -> None:
    choices = [
        {"kind": "district", "key": "peace", "name": "和平", "parent": "甲市", "aliases": []},
        {"kind": "city", "key": "wall", "name": "长城", "parent": "乙省", "aliases": []},
    ]
    assert parse_place_query(query, choices)["state"] is None

@pytest.mark.parametrize("query", ["商业区的照片", "未来城市的照片", "在工业区拍的照片"])
def test_generic_scene_with_geographic_suffix_is_content(query: str) -> None:
    assert parse_place_query(query, CHOICES)["state"] is None


def test_explicit_unknown_location_survives_an_unrelated_place_hit() -> None:
    result = parse_place_query("在未知地点拍的济南日落", CHOICES)
    assert result["state"] == "unresolved"

@pytest.mark.parametrize("query", ["在热门旅游地点拍的照片", "海报上写着在指定地点拍的照片"])
def test_generic_or_quoted_location_words_are_content(query: str) -> None:
    assert parse_place_query(query, CHOICES)["state"] is None


@pytest.mark.parametrize("query", ["不在火星区拍的照片", "不在火星区拍的视频"])
def test_unknown_negative_shooting_clause_is_not_silently_dropped(query: str) -> None:
    assert parse_place_query(query, CHOICES)["state"] == "unresolved"

@pytest.mark.parametrize("query", ["海报上写着不在火星区拍的视频", "海报上写着不在火星区拍的照片"])
def test_quoted_negative_location_is_content(query: str) -> None:
    assert parse_place_query(query, CHOICES)["state"] is None


def test_earlier_text_reference_does_not_mask_later_unknown_location() -> None:
    assert parse_place_query("文字标识，在未知地点拍的照片", CHOICES)["state"] == "unresolved"

@pytest.mark.parametrize("query", ["海报上写着在济南拍的视频", "海报上写着不在济南拍的视频"])
def test_quoted_known_place_does_not_become_filter(query: str) -> None:
    assert parse_place_query(query, CHOICES)["state"] is None


def test_quoted_negative_does_not_mask_later_negative() -> None:
    query = "海报上写着不在火星区拍的视频，不在月球市拍的视频"
    assert parse_place_query(query, CHOICES)["state"] == "unresolved"

@pytest.mark.parametrize("query", [
    "在火星区或月球市拍的视频", "在火星区或者月球市拍的照片",
    "在济南或月球市拍的照片", "在火星区或济南拍的视频",
])
def test_multiple_location_clauses_do_not_select_or_drop_unknown_places(query: str) -> None:
    result = parse_place_query(query, CHOICES)
    assert result["state"] == "unresolved"
    assert not result["choices"]


@pytest.mark.parametrize("query", [
    "在家里或海边拍的照片", "在商业区或工业区拍的视频",
    "海报上写着在火星区或月球市拍的视频",
])
def test_ordinary_or_quoted_scene_alternatives_remain_content(query: str) -> None:
    assert parse_place_query(query, CHOICES)["state"] is None

@pytest.mark.parametrize("query", ["在夜市或商业区拍的视频", "在集市和美食区拍的照片"])
def test_common_scene_pairs_with_city_suffix_are_content(query: str) -> None:
    assert parse_place_query(query, [])['state'] is None


@pytest.mark.parametrize("query", [
    "在火星区或在月球市拍的视频", "在火星区、月球市拍的视频", "在火星市与月球市拍的视频",
])
def test_unknown_administrative_place_joiner_variants_are_refused(query: str) -> None:
    assert parse_place_query(query, [])['state'] == 'unresolved'

@pytest.mark.parametrize("query", ["在农贸集市或商业区拍的视频", "在地下夜市或商业区拍的视频"])
def test_modified_common_market_scenes_remain_content(query: str) -> None:
    assert parse_place_query(query, [])['state'] is None
