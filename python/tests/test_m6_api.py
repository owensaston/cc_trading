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


def test_lifecycle_and_portfolio_configuration_api() -> None:
    async def scenario() -> None:
        repository = InMemoryControlRepository()
        repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            assert login.status_code == 200
            csrf = client.cookies.get("quant_csrf") or ""
            headers = {"X-CSRF-Token": csrf}
            paper = await client.get("/api/v1/paper/accounts/current")
            assert paper.status_code == 200
            assert paper.json()["initial_cash"] == "200000.0000"
            schedule = await client.get(
                f"/api/v1/paper/accounts/{paper.json()['account_id']}/schedule"
            )
            assert schedule.status_code == 200
            updated_schedule = await client.put(
                f"/api/v1/paper/accounts/{paper.json()['account_id']}/schedule",
                headers=headers,
                json={"enabled": True, "run_time": "16:30", "timezone": "Asia/Shanghai"},
            )
            assert updated_schedule.status_code == 200
            assert updated_schedule.json()["enabled"] is True
            strategy = await client.post(
                "/api/v1/strategies", headers=headers, json={"name": "M6 SMA"}
            )
            version = await client.post(
                f"/api/v1/strategies/{strategy.json()['strategy_id']}/versions",
                headers=headers, json={"source": SOURCE},
            )
            version_id = version.json()["strategy_version_id"]
            lifecycle = await client.get(f"/api/v1/strategy-versions/{version_id}/lifecycle")
            assert lifecycle.json()["status"] == "RESEARCH"
            transition = await client.post(
                f"/api/v1/strategy-versions/{version_id}/lifecycle-transitions",
                headers=headers,
                json={
                    "to_status": "BACKTEST",
                    "expected_state_revision": 0,
                    "reason": "start M6 evaluation",
                },
            )
            assert transition.status_code == 200
            stale = await client.post(
                f"/api/v1/strategy-versions/{version_id}/lifecycle-transitions",
                headers=headers,
                json={
                    "to_status": "RESEARCH",
                    "expected_state_revision": 0,
                    "reason": "stale request",
                },
            )
            assert stale.status_code == 409
            portfolio = await client.post(
                "/api/v1/portfolios", headers=headers, json={"name": "M6 Core"}
            )
            assert portfolio.status_code == 201
            portfolio_id = portfolio.json()["portfolio_id"]
            portfolio_version = await client.post(
                f"/api/v1/portfolios/{portfolio_id}/versions",
                headers=headers,
                json={
                    "members": [{
                        "strategy_version_id": version_id,
                        "mode": "shadow",
                        "target_weight": "0.4000000000",
                        "max_weight": "0.4000000000",
                    }],
                    "allocator": {"cash_reserve_weight": "0.6000000000"},
                    "risk_config": {"min_cash_weight": "0.6000000000"},
                    "execution_rule_version": "cn-2024-v1",
                    "fee_version": "cn-2024-v1",
                },
            )
            assert portfolio_version.status_code == 201
            current = await client.get(f"/api/v1/portfolios/{portfolio_id}")
            assert current.json()["current_version_id"] == portfolio_version.json()[
                "portfolio_version_id"
            ]
            fetched = await client.get(
                f"/api/v1/portfolio-versions/{portfolio_version.json()['portfolio_version_id']}"
            )
            assert fetched.status_code == 200
            assert fetched.json()["members"][0]["strategy_version_id"] == version_id
            runs = await client.get(f"/api/v1/portfolios/{portfolio_id}/runs")
            assert runs.status_code == 200
            submit_run = await client.post(
                f"/api/v1/portfolios/{portfolio_id}/runs",
                headers={**headers, "Idempotency-Key": "portfolio-run-001"},
                json={
                    "portfolio_version_id": portfolio_version.json()["portfolio_version_id"],
                    "data_snapshot_id": "snapshot-test",
                    "mode": "shadow",
                    "start_date": "2024-01-01",
                    "end_date": "2024-01-02",
                    "random_seed": 42,
                },
            )
            assert submit_run.status_code == 202
            run_id = submit_run.json()["portfolio_run_id"]
            run = await client.get(f"/api/v1/portfolios/{portfolio_id}/runs/{run_id}")
            assert run.status_code == 200
            assert run.json()["mode"] == "shadow"
            allocations = await client.get(
                f"/api/v1/portfolios/{portfolio_id}/runs/{run_id}/allocations"
            )
            assert allocations.status_code == 200
            analytics = await client.get(f"/api/v1/portfolios/{portfolio_id}/analytics")
            assert analytics.status_code == 200
            assert "availability" in analytics.json()

    asyncio.run(scenario())
