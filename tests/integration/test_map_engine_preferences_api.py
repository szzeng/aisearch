from __future__ import annotations


def test_preferences_are_private_validated_and_csrf_protected(api_env):
    async def scenario(client):
        assert (await client.get("/api/v1/map/engine-preferences")).status_code == 401
        csrf = await api_env.authenticate(client)
        read = await client.get("/api/v1/map/engine-preferences")
        assert read.json() == {"engine": "maplibre", "views": {}}  # New catalog has creation provenance.
        assert read.headers["cache-control"] == "no-store, private"
        assert (await client.put("/api/v1/map/engine-preferences", json={"engine": "baidu"})).status_code == 403
        headers = {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1"}
        result = await client.put("/api/v1/map/engine-preferences", headers=headers,
                                  json={"engine": "baidu", "view_engine": "maplibre", "view": {"center": [113, 22], "zoom": 12}})
        assert result.status_code == 200
        assert (await client.get("/api/v1/map/engine-preferences")).json() == result.json()
        for invalid in ({"view": {}}, {"engine": None}, {"view_engine": None, "view": {}}, {"engine": "other"}):
            assert (await client.put("/api/v1/map/engine-preferences", headers=headers, json=invalid)).status_code == 422
        assert (await client.get("/api/v1/map/engine-preferences")).json() == result.json()
    api_env.scenario(scenario)


def test_preference_init_failure_is_visible_and_can_be_repaired(api_env):
    api_env.context.map_preferences_init_failed = True
    async def scenario(client):
        csrf = await api_env.authenticate(client)
        assert (await client.get("/api/v1/map/engine-preferences")).status_code == 503
        headers = {"X-CSRF-Token": csrf, "Origin": "http://127.0.0.1"}
        partial = await client.put("/api/v1/map/engine-preferences", headers=headers, json={"view_engine": "maplibre", "view": {"center": [0, 0], "zoom": 3}})
        assert partial.status_code == 422
        assert (await client.get("/api/v1/map/engine-preferences")).status_code == 503
        response = await client.put("/api/v1/map/engine-preferences", headers=headers, json={"engine": "maplibre"})
        assert response.status_code == 200
        assert (await client.get("/api/v1/map/engine-preferences")).json()["engine"] == "maplibre"
    api_env.scenario(scenario)
