"""Bounded structured-place picker and search identity integration."""

from typing import Any

from httpx import AsyncClient
from p4_cn_fixtures import install

from photo_search.places import revision


def test_picker_without_active_dataset_returns_empty_page(api_env: Any) -> None:
    async def scenario(client: AsyncClient) -> None:
        await api_env.authenticate(client)
        response = await client.get('/api/v1/places/search-picker', params={'name': '测试', 'source': 'cn', 'limit': 1})
        assert response.status_code == 200, response.text
        assert response.json()['places'] == []

    api_env.scenario(scenario)


def test_picker_pages_distinct_china_identities_and_rejects_changed_query(api_env: Any, monkeypatch: Any) -> None:
    install(api_env.service.catalog, api_env.tmp_path / "picker", duplicate=True)

    async def scenario(client: AsyncClient) -> None:
        csrf = await api_env.authenticate(client)
        first = await client.get('/api/v1/places/search-picker', params={
            'name': '西湖', 'source': 'cn', 'kind': 'district', 'limit': 1})
        assert first.status_code == 200, first.text
        page = first.json()
        assert len(page['places']) == 1 and page['has_more'] and page['next_cursor']
        second = await client.get('/api/v1/places/search-picker', params={
            'name': '西湖', 'source': 'cn', 'kind': 'district', 'limit': 1,
            'cursor': page['next_cursor']})
        assert second.status_code == 200, second.text
        other = second.json()['places'][0]
        assert other['key'] != page['places'][0]['key']
        assert other['parent'] != page['places'][0]['parent']
        stale = await client.get('/api/v1/places/search-picker', params={
            'name': '杭州', 'source': 'cn', 'kind': 'district', 'limit': 1,
            'cursor': page['next_cursor']})
        assert stale.status_code == 409
        chosen = page['places'][0]
        result = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-test', 'original_query': '', 'search_scope': {
                'kind': 'place', 'place_kind': chosen['kind'], 'place_key': chosen['key']},
        })
        assert result.status_code == 200, result.text
        assert result.json()['search_scope']['place_key'] == chosen['key']
        override = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-override', 'original_query': '杭州',
            'place_kind': chosen['kind'], 'place_key': chosen['key'], 'manual_place_override': True,
        })
        assert override.status_code == 200, override.text
        assert override.json()['place_scope']['key'] == chosen['key']
        ambiguous_override = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-ambiguous', 'original_query': '西湖区',
            'place_kind': chosen['kind'], 'place_key': chosen['key'], 'manual_place_override': True,
        })
        assert ambiguous_override.status_code == 200, ambiguous_override.text
        assert not ambiguous_override.json().get('needs_scope_choice')
        assert ambiguous_override.json()['place_scope']['key'] == chosen['key']
        geo = await client.get('/api/v1/places/search-picker', params={
            'name': '中国', 'source': 'geo', 'kind': 'country', 'limit': 1})
        assert geo.status_code == 200, geo.text
        country = geo.json()['places'][0]
        assert country['kind'] == 'country' and country['name'] == '中国'
        country_result = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-country', 'original_query': '', 'search_scope': {
                'kind': 'place', 'place_kind': country['kind'], 'place_key': country['key']},
        })
        assert country_result.status_code == 200, country_result.text
        assert country_result.json()['search_scope']['place_key'] == country['key']
        revision_before = page['selection_revision']
        assert revision_before
        with api_env.service.catalog.write() as connection:
            connection.execute("UPDATE map_member_revision SET revision=revision+1 WHERE singleton=1")
        still_valid = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-member-update', 'original_query': '', 'manual_place_override': True,
            'place_kind': chosen['kind'], 'place_key': chosen['key'], 'manual_place_revision': revision_before,
        })
        assert still_valid.status_code == 200, still_valid.text
        from photo_search.places import timeline

        original_selection = timeline.selected_members_sql

        def changed_package(*args, **kwargs):
            sql, params, versions = original_selection(*args, **kwargs)
            return sql, params, {**versions, 'package_revision': 'other-package:hash:2:1'}

        with monkeypatch.context() as scoped_patch:
            scoped_patch.setattr(timeline, 'selected_members_sql', changed_package)
            raced = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
                'request_id': 'picker-raced-package', 'original_query': '', 'manual_place_override': True,
                'place_kind': chosen['kind'], 'place_key': chosen['key'], 'manual_place_revision': revision_before,
            })
        assert raced.status_code == 409, raced.text
        with api_env.service.catalog.write() as connection:
            connection.execute("UPDATE active_geo_dataset SET revision=revision+1 WHERE singleton=1")
        stale_button = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-stale-button', 'original_query': '', 'manual_place_override': True,
            'place_kind': chosen['kind'], 'place_key': chosen['key'], 'manual_place_revision': revision_before,
        })
        assert stale_button.status_code == 409, stale_button.text
        with api_env.service.catalog.write() as connection:
            connection.execute("DELETE FROM geo_dataset_place_refs WHERE place_id=?", (int(country['key']),))
        stale_country = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-stale-country', 'original_query': '',
            'place_kind': country['kind'], 'place_key': country['key'], 'manual_place_override': True,
        })
        assert stale_country.status_code == 409, stale_country.text
        legacy_country = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-legacy-country', 'original_query': '',
            'place_kind': country['kind'], 'place_key': country['key'],
        })
        assert legacy_country.status_code == 200, legacy_country.text
        oversized_key = await client.post('/api/v1/search/place-aware', headers=api_env.post_headers(csrf), json={
            'request_id': 'picker-large-key', 'original_query': '', 'manual_place_override': True,
            'place_kind': 'city', 'place_key': '9' * 50,
        })
        assert oversized_key.status_code == 422, oversized_key.text
        with api_env.service.catalog.write() as connection:
            revision.bump_filter_revision(connection, cause='PLACE_NAME_CHANGED', now_ms=1)
        changed = await client.get('/api/v1/places/search-picker', params={
            'name': '西湖', 'source': 'cn', 'kind': 'district', 'limit': 1,
            'cursor': page['next_cursor']})
        assert changed.status_code == 409

    api_env.scenario(scenario)
