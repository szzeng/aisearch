from p2_dataset_fixtures import build_package, mini_spec
from p2_search_api_fixtures import build_search_env
from p2_search_fixtures import assign_place, write_jpeg

from photo_search.places import albums, datasets, search_picker, timeline


def test_region_city_albums_reuse_country_membership_and_preserve_old_links(tmp_path, monkeypatch):
    env = build_search_env(tmp_path)
    try:
        places = []
        for code, names in (("hk", ("九龙", "新界")), ("mo", ("澳门半岛", "氹仔")), ("cn", ("深圳",))):
            country = f"geonames-country-{code}"
            places.append(dict(dataset_place_id=country, kind="country", display_name=code,
                               country_code=code.upper(), latitude=22.0, longitude=114.0))
            for n, name in enumerate(names):
                places.append(dict(dataset_place_id=f"{code}-city-{n}", kind="city", display_name=name,
                                   country_code=code.upper(), latitude=22.0, longitude=114.0,
                                   parent_dataset_place_id=country))
        spec = mini_spec(dataset_id="region-test", places=tuple(places), aliases=())
        spec["source"]["provider"] = "GeoNames"
        package = tmp_path / "region-package"
        build_package(package, spec=spec)
        staged = datasets.stage_package(env.catalog, package)
        datasets.validate_dataset(env.catalog, staged["dataset_id"])
        datasets.activate_dataset(env.catalog, staged["dataset_id"])
        for i in range(3):
            write_jpeg(env.library.root / f"extra-{i}.jpg", index=70+i)
        env.library.service.run_scan(env.library.source_id)
        ids = [int(r["asset_id"]) for r in env.catalog.read_all("SELECT asset_id FROM assets ORDER BY asset_id")]
        refs = {r["external_id"]: int(r["place_id"]) for r in env.catalog.read_all(
            "SELECT external_id,place_id FROM geo_dataset_place_refs WHERE dataset_id=?", (staged["dataset_id"],))}
        for asset, target in zip(ids, ("hk-city-0", "hk-city-1", "mo-city-0", "mo-city-1", "cn-city-0", "geonames-country-hk")):
            assign_place(env.catalog, asset_id=asset, place_id=refs[target], request_id=f"region-{asset}")
        # An MP4 and a second file location still contribute one asset each.
        with env.catalog.write() as connection:
            connection.execute("UPDATE file_locations SET relative_path='synthetic.mp4', path_key='synthetic.mp4' WHERE asset_id=?", (ids[1],))
            connection.execute("INSERT INTO file_locations(source_id,relative_path,path_key,asset_id,size,mtime_ns,last_seen_scan_id,availability) SELECT source_id,'copy.jpg','copy.jpg',asset_id,size,mtime_ns,last_seen_scan_id,availability FROM file_locations WHERE asset_id=? LIMIT 1", (ids[0],))
        result = albums.albums(env.catalog, env.data_root, kind="city")["albums"]
        assert {(x["name"], x["kind"], x["total"]) for x in result} == {
            ("香港", "country", 3), ("澳门", "country", 2), ("深圳", "city", 1)}
        assert [x["name"] for x in albums.albums(env.catalog, env.data_root, kind="city", name="香港")["albums"]] == ["香港"]
        observed = []
        original_rows = albums._album_rows

        def count_rows(*args, **kwargs):
            rows, revision = original_rows(*args, **kwargs)
            observed.append((kwargs.get("selected_kind"), len(rows)))
            return rows, revision

        monkeypatch.setattr(albums, "_album_rows", count_rows)
        for code, expected in (("hk", {ids[0], ids[1], ids[5]}), ("mo", {ids[2], ids[3]})):
            key = str(refs[f"geonames-country-{code}"])
            old_ids, old_collection = albums.album_member_ids(env.catalog, env.data_root, kind="country", key=key)
            no_ids, focused = albums.album_member_ids(env.catalog, env.data_root, kind="country", key=key, include_ids=False)
            old_album = next(item for item in old_collection["albums"] if item["key"] == key)
            assert no_ids == [] and set(old_ids) == expected
            assert focused["albums"] == [old_album]
            assert observed[-1] == ("country", len(expected))
            assert any(kind is None and count > len(expected) for kind, count in observed)
            picker = search_picker.search_page(env.catalog, name=code, source="geo", kind="country", limit=10, cursor=None)
            assert any(item["kind"] == "country" and item["key"] == key for item in picker["places"])
            pages, cursor = set(), None
            while True:
                page = albums.album_assets(env.catalog, env.data_root, kind="country", key=key, limit=1, cursor=cursor)
                pages.update(x["asset_id"] for x in page["assets"])
                cursor = page["next_cursor"]
                if cursor is None:
                    break
            sql, params, _ = timeline.selected_members_sql(env.catalog, env.data_root, kind="country", key=key)
            scoped = {int(r["asset_id"]) for r in env.catalog.read_all(f"SELECT a.asset_id FROM assets a WHERE {sql}", params)}
            assert pages == scoped == expected
        old = albums.albums(env.catalog, env.data_root, kind="city", include_covered=True)["albums"]
        assert any(x["key"] == str(refs["hk-city-0"]) for x in old)
        assert albums.album_member_ids(env.catalog, env.data_root, kind="city", key=str(refs["hk-city-0"]))[0] == [ids[0]]
        # No active package identity means no city is hidden or guessed from its name.
        with env.catalog.write() as connection:
            connection.execute("DELETE FROM geo_dataset_place_refs WHERE dataset_id=? AND external_id='geonames-country-hk'", (staged["dataset_id"],))
        fallback = albums.albums(env.catalog, env.data_root, kind="city")["albums"]
        assert {"九龙", "新界"}.issubset({x["name"] for x in fallback})
    finally:
        env.context.close()
        env.library.close()
