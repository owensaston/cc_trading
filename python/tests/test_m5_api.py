"""M5 API endpoints: replay submission, archive submission, pagination."""

import asyncio

from httpx import ASGITransport, AsyncClient

from quant.api.main import create_app
from quant.config import Settings
from quant.control.repository import InMemoryControlRepository
from quant.control.security import hash_password


def _seeded_repository() -> tuple[InMemoryControlRepository, str]:
    repository = InMemoryControlRepository()
    owner = repository.bootstrap_admin("admin", hash_password("correct horse battery staple"))
    strategy = repository.create_strategy(owner, "SMA", "fixture")
    version = repository.create_strategy_version(
        owner, strategy["strategy_id"], "source", "b" * 64, {"type": "object"}, {}
    )
    for index in range(3):
        backtest, _ = repository.submit_task(owner, "backtest", f"request-{index}", {
            "strategy_version_id": version["strategy_version_id"], "parameters": {},
        })
        repository.save_experiment(
            backtest["task_id"], version["strategy_version_id"], "snapshot-1", "510300.SSE",
            {"experiment_id": f"exp-{index:024d}", "deterministic_result_hash": f"{index}" * 64,
             "metrics": {}},
            f"experiments/exp-{index:024d}", {}, [],
        )
    return repository, owner


def test_replay_and_archive_endpoints_require_completed_experiments() -> None:
    async def scenario() -> None:
        repository, _ = _seeded_repository()
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            assert login.status_code == 200
            headers = {"X-CSRF-Token": client.cookies.get("quant_csrf") or ""}
            missing_headers = {**headers, "Idempotency-Key": "missing-request-123"}
            replay = await client.post(
                "/api/v1/experiments/exp-missing/replay", headers=missing_headers,
            )
            assert replay.status_code == 404
            archive = await client.post(
                "/api/v1/experiments/exp-missing/archive", headers=missing_headers,
            )
            assert archive.status_code == 404

    asyncio.run(scenario())


def test_replay_and_archive_submit_idempotent_tasks() -> None:
    async def scenario() -> None:
        repository, _ = _seeded_repository()
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            login = await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            assert login.status_code == 200
            headers = {"X-CSRF-Token": client.cookies.get("quant_csrf") or ""}
            request_headers = {**headers, "Idempotency-Key": "replay-request-123"}
            first = await client.post(
                "/api/v1/experiments/exp-000000000000000000000000/replay",
                headers=request_headers,
            )
            repeated = await client.post(
                "/api/v1/experiments/exp-000000000000000000000000/replay",
                headers=request_headers,
            )
            assert first.status_code == 202
            assert repeated.status_code == 202
            assert repeated.json()["reused"] is True
            assert repeated.json()["task_id"] == first.json()["task_id"]
            replays = await client.get(
                "/api/v1/experiments/exp-000000000000000000000000/replays"
            )
            assert replays.status_code == 200 and replays.json()["items"] == []
            archive_headers = {**headers, "Idempotency-Key": "archive-request-123"}
            archived = await client.post(
                "/api/v1/experiments/exp-000000000000000000000000/archive",
                headers=archive_headers,
            )
            assert archived.status_code == 202
            attempts = await client.get(
                "/api/v1/experiments/exp-000000000000000000000000/archive-attempts"
            )
            assert attempts.status_code == 200 and attempts.json()["items"] == []

    asyncio.run(scenario())


def test_list_endpoints_report_totals_and_paginate() -> None:
    async def scenario() -> None:
        repository, _ = _seeded_repository()
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            experiments = await client.get("/api/v1/experiments", params={"limit": 2})
            body = experiments.json()
            assert body["total"] == 3 and len(body["items"]) == 2
            second_page = await client.get(
                "/api/v1/experiments", params={"limit": 2, "offset": 2}
            )
            assert len(second_page.json()["items"]) == 1
            tasks = await client.get("/api/v1/tasks")
            assert tasks.json()["total"] == 3
            strategies = await client.get("/api/v1/strategies")
            assert strategies.json()["total"] == 1
            filtered = await client.get(
                "/api/v1/experiments", params={"data_snapshot_id": "snapshot-1"}
            )
            assert filtered.json()["total"] == 3
            none_filtered = await client.get(
                "/api/v1/experiments", params={"data_snapshot_id": "missing-snapshot"}
            )
            assert none_filtered.json()["total"] == 0

    asyncio.run(scenario())


def test_experiment_detail_includes_latest_archive_attempt() -> None:
    async def scenario() -> None:
        repository, _ = _seeded_repository()
        app = create_app(Settings(environment="test"), repository)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/api/v1/auth/login", json={
                "username": "admin", "password": "correct horse battery staple"
            })
            detail = await client.get("/api/v1/experiments/exp-000000000000000000000000")
            assert detail.status_code == 200
            assert detail.json()["archive"] is None
            assert detail.json()["producer_git_sha"] == "unknown"

    asyncio.run(scenario())
