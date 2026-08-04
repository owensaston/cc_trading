import asyncio

from httpx import ASGITransport, AsyncClient

from quant.api.main import create_app
from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.control.security import hash_password

SOURCE = """\
def on_after_close(context, parameters):
    return TargetPortfolio()
"""


def test_authenticated_strategy_and_idempotent_backtest_flow() -> None:
    async def scenario() -> None:
        repository = InMemoryControlRepository()
        repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            unauthenticated = await client.get("/api/v1/strategies")
            assert unauthenticated.status_code == 401
            login = await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            assert login.status_code == 200
            csrf = client.cookies.get("quant_csrf")
            headers = {"X-CSRF-Token": csrf or ""}
            strategy = await client.post("/api/v1/strategies", headers=headers,
                                         json={"name": "SMA", "description": "fixture"})
            assert strategy.status_code == 201
            duplicate_strategy = await client.post(
                "/api/v1/strategies", headers=headers, json={"name": "SMA"}
            )
            assert duplicate_strategy.status_code == 409
            assert (await client.get("/api/v1/strategies/missing")).status_code == 404
            version = await client.post(
                f"/api/v1/strategies/{strategy.json()['strategy_id']}/versions",
                headers=headers,
                json={"source": SOURCE, "parameter_schema": {"type": "object"},
                      "default_parameters": {}},
            )
            assert version.status_code == 201
            payload = {
                "strategy_version_id": version.json()["strategy_version_id"],
                "data_snapshot_id": "fixture-snapshot", "universe": ["instrument-1"],
                "benchmark_instrument_id": "instrument-1", "start_date": "2024-01-02",
                "end_date": "2024-01-31", "parameters": {}, "initial_cash": "200000.0000",
                "max_participation_rate": "0.1000000000",
            }
            request_headers = {**headers, "Idempotency-Key": "same-request-123"}
            first = await client.post("/api/v1/backtests", headers=request_headers, json=payload)
            repeated = await client.post("/api/v1/backtests", headers=request_headers, json=payload)
            assert first.status_code == 202
            assert repeated.json()["reused"] is True
            assert repeated.json()["task_id"] == first.json()["task_id"]
            task_id = first.json()["task_id"]
            assert (await client.get(f"/api/v1/tasks/{task_id}")).status_code == 200
            assert len((await client.get("/api/v1/tasks")).json()["items"]) == 1
            assert (await client.get("/api/v1/system/health")).status_code == 200
            assert (await client.get("/api/v1/data/versions")).json() == {"items": []}
            assert (await client.get("/api/v1/data/snapshots")).json() == {"items": []}
            strategy_id = strategy.json()["strategy_id"]
            assert (await client.get(f"/api/v1/strategies/{strategy_id}")).status_code == 200
            assert (await client.get(
                f"/api/v1/strategies/{strategy_id}/versions/"
                f"{version.json()['strategy_version_id']}"
            )).status_code == 200
            patched = await client.patch(
                f"/api/v1/strategies/{strategy_id}", headers=headers,
                json={"description": "updated"},
            )
            assert patched.json()["description"] == "updated"
            checked = await client.post("/api/v1/strategies/validate", headers=headers, json={
                "source": SOURCE, "parameter_schema": {"type": "object"},
                "default_parameters": {},
            })
            assert checked.json()["valid"] is True
            invalid_source = await client.post(
                f"/api/v1/strategies/{strategy_id}/versions", headers=headers,
                json={"source": "import os", "parameter_schema": {"type": "object"},
                      "default_parameters": {}},
            )
            assert invalid_source.status_code == 422
            conflict_payload = {**payload, "initial_cash": "300000.0000"}
            conflict = await client.post(
                "/api/v1/backtests", headers=request_headers, json=conflict_payload
            )
            assert conflict.status_code == 409
            cancelled = await client.post(f"/api/v1/tasks/{task_id}/cancel", headers=headers)
            assert cancelled.json()["status"] == "cancelled"
            assert (await client.post(
                f"/api/v1/tasks/{task_id}/cancel", headers=headers
            )).status_code == 409
            assert (await client.get("/api/v1/tasks/missing")).status_code == 404
            assert (await client.get("/api/v1/data/snapshots/missing")).status_code == 404
            assert (await client.get("/api/v1/experiments/missing")).status_code == 404
            assert (await client.get("/api/v1/experiments")).json() == {"items": [], "total": 0}
            logout = await client.delete("/api/v1/auth/session", headers=headers)
            assert logout.status_code == 204

    asyncio.run(scenario())


def test_csrf_is_required_for_mutations() -> None:
    async def scenario() -> None:
        repository = InMemoryControlRepository()
        repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/api/v1/system/health/live")).status_code == 200
            assert (await client.get("/api/v1/system/health/ready")).json()["status"] == "ready"
            assert (await client.get("/api/v1/auth/setup")).json()["initialized"] is True
            invalid = await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "wrong"
            })
            assert invalid.status_code == 401
            await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            response = await client.post("/api/v1/strategies", json={"name": "SMA"})
            assert response.status_code == 403

    asyncio.run(scenario())
