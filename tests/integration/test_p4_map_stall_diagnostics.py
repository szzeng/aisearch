import asyncio
import logging


def test_map_diagnostics_report_timing_without_query_arguments(api_env, monkeypatch, caplog):
    from photo_search.api import map_api

    class Request:
        async def receive(self):
            await asyncio.Event().wait()

    def sample_query(db, *, private_path):
        return {"ok": True}

    monkeypatch.setattr(map_api, "_read", lambda request: api_env.service.catalog)
    monkeypatch.setattr(map_api, "_MAP_SLOW_SECONDS", 0)
    caplog.set_level(logging.WARNING, logger=map_api.__name__)
    result = asyncio.run(map_api._disconnectable_read(Request(), sample_query, private_path="secret/photo.jpg"))
    assert result == {"ok": True}
    assert "queue_ms=" in caplog.text and "execution_ms=" in caplog.text
    assert "secret/photo.jpg" not in caplog.text
