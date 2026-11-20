import httpx

from second_brain import __version__
from second_brain.config import Settings
from second_brain.main import create_app


async def test_health_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "version": __version__}


async def test_health_reports_unreachable_database() -> None:
    # Port 1 refuses connections immediately, so this fails fast.
    app = create_app(Settings(database_url="postgresql+psycopg://u:p@127.0.0.1:1/none"))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        response = await client.get("/health")

    assert response.status_code == 503
    assert response.json()["database"] == "unavailable"
