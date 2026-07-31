import asyncio

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from quant.api.main import create_app
from quant.config import Settings


def get(app: FastAPI, path: str) -> Response:
    async def request() -> Response:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get(path)

    return asyncio.run(request())


def test_liveness_reports_version() -> None:
    response = get(create_app(Settings(environment="test")), "/api/v1/system/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


def test_readiness_reports_environment() -> None:
    response = get(create_app(Settings(environment="test")), "/api/v1/system/health/ready")

    assert response.status_code == 200
    assert response.json()["environment"] == "test"
