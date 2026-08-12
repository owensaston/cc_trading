"""Authenticated M4 FastAPI control plane."""

import asyncio
import hashlib
import importlib
import json
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any
from uuid import NAMESPACE_URL, uuid5

import pyarrow.parquet as pq
import uvicorn
from fastapi import Cookie, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from jsonschema import Draft202012Validator, ValidationError
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError
from uuid6 import uuid7

from quant.backtest.trade_points import TradePointsResponse, build_trade_points
from quant.config import Settings, get_settings
from quant.control.lifecycle import (
    LifecycleActorType,
    LifecycleTransitionCommand,
    LifecycleTransitionError,
    LifecycleTransitionEvidence,
)
from quant.control.models import (
    BacktestSubmission,
    DataReconciliationRequest,
    DataSnapshotQualityApproval,
    EvaluationSubmission,
    LifecycleTransitionRequest,
    PaperReconciliationRequest,
    PaperScheduleUpdate,
    PortfolioCreate,
    PortfolioRunSubmission,
    PortfolioVersionCreate,
    StrategyCreate,
    StrategyVersionCreate,
)
from quant.control.repository import (
    InMemoryControlRepository,
    SqlControlRepository,
    canonical_hash,
)
from quant.control.security import (
    issue_session_secrets,
    validate_parameter_contract,
    validate_strategy_source,
    verify_password,
)
from quant.data.metadata import (
    InMemoryMetadataRepository,
    MetadataRepository,
    SqlAlchemyMetadataRepository,
)
from quant.data.models import DatasetName, DataSnapshotManifest
from quant.data.reconciliation import reconcile_versions
from quant.data.snapshot_reader import SnapshotMarketReader, SnapshotReadError
from quant.data.snapshots import DataSnapshotService
from quant.data.storage import sha256_file
from quant.logging import configure_logging, get_logger
from quant.version import __version__

SESSION_COOKIE = "quant_session"
CSRF_COOKIE = "quant_csrf"
TERMINAL_STATES = {"completed", "failed", "cancelled"}
ARTIFACT_KINDS = {
    "daily_assets": "daily_assets.parquet",
    "positions": "positions.parquet",
    "targets": "target_portfolios.parquet",
    "orders": "orders.parquet",
    "fills": "fills.parquet",
    "rejections": "rejections.parquet",
    "ledger": "ledger.parquet",
    "journal": "journal.parquet",
}


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class StrategyPatch(BaseModel):
    description: str | None = Field(default=None, max_length=4000)
    archived: bool | None = None


class StrategyValidationRequest(StrategyVersionCreate):
    pass


class LoginLimiter:
    def __init__(self, redis_client: Redis | None, limit: int = 5) -> None:
        self.redis = redis_client
        self.limit = limit

    async def allow(self, identity: str) -> bool:
        if self.redis is None:
            return True
        key = f"quant:login:{canonical_hash({'identity': identity})}"
        try:
            count = await self.redis.incr(key)
            if count == 1:
                await self.redis.expire(key, 300)
            return bool(count <= self.limit)
        except RedisError:
            return False


def error_response(
    request: Request,
    status: int,
    code: str,
    summary: str,
    *,
    retryable: bool = False,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "error": {
                "code": code,
                "summary": summary,
                "retryable": retryable,
                "details": details or {},
                "correlation_id": request.state.correlation_id,
            }
        },
    )


def public_row(row: dict[str, Any]) -> dict[str, Any]:
    blocked = {"password_hash", "token_hash", "csrf_token", "idempotency_key"}
    return {key: value for key, value in row.items() if key not in blocked}


def tabular_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: (
            str(value)
            if isinstance(value, Decimal)
            else value.isoformat()
            if isinstance(value, (date, datetime))
            else value
        )
        for key, value in row.items()
    }


def create_app(
    settings: Settings | None = None,
    repository: InMemoryControlRepository | SqlControlRepository | None = None,
    redis_client: Redis | None = None,
) -> FastAPI:
    runtime_settings = settings or get_settings()
    if repository is None:
        repository = (
            InMemoryControlRepository()
            if runtime_settings.environment == "test"
            else SqlControlRepository(runtime_settings.database_url)
        )
    metadata_repository: MetadataRepository = (
        InMemoryMetadataRepository()
        if runtime_settings.environment == "test"
        else SqlAlchemyMetadataRepository(runtime_settings.database_url)
    )
    if redis_client is None and runtime_settings.environment != "test":
        redis_client = Redis.from_url(runtime_settings.redis_url, decode_responses=True)
    limiter = LoginLimiter(redis_client, runtime_settings.login_rate_limit)

    @asynccontextmanager
    async def lifespan(app_: FastAPI) -> AsyncIterator[None]:
        configure_logging(level=runtime_settings.log_level, log_format=runtime_settings.log_format)
        app_.state.worker_started_at = datetime.now(UTC)
        get_logger(__name__).info(
            "api_started", version=__version__, **runtime_settings.safe_summary()
        )
        yield
        if redis_client is not None:
            await redis_client.aclose()
        get_logger(__name__).info("api_stopped")

    app = FastAPI(
        title="Quant System API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.settings = runtime_settings
    app.state.repository = repository
    app.state.redis = redis_client

    @app.middleware("http")
    async def correlation(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request.state.correlation_id = request.headers.get("X-Correlation-ID") or secrets.token_hex(
            16
        )
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        return response

    @app.exception_handler(RequestValidationError)
    async def request_validation(request: Request, error: RequestValidationError) -> JSONResponse:
        return error_response(
            request,
            422,
            "REQUEST_VALIDATION_FAILED",
            "Request validation failed.",
            details={"errors": error.errors()},
        )

    async def current_session(
        request: Request,
        quant_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    ) -> dict[str, Any]:
        if not quant_session:
            raise HTTPException(status_code=401, detail="AUTHENTICATION_REQUIRED")
        session = repository.session_by_token(quant_session)
        if session is None:
            raise HTTPException(status_code=401, detail="AUTHENTICATION_REQUIRED")
        request.state.session = session
        return session

    async def mutation_session(
        request: Request,
        session: Annotated[dict[str, Any], Depends(current_session)],
        x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
        quant_csrf: Annotated[str | None, Cookie(alias=CSRF_COOKIE)] = None,
    ) -> dict[str, Any]:
        if (
            not x_csrf_token
            or not quant_csrf
            or not secrets.compare_digest(x_csrf_token, quant_csrf)
        ):
            raise HTTPException(status_code=403, detail="CSRF_VALIDATION_FAILED")
        if not secrets.compare_digest(x_csrf_token, str(session["csrf_token"])):
            raise HTTPException(status_code=403, detail="CSRF_VALIDATION_FAILED")
        return session

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        code = str(error.detail) if isinstance(error.detail, str) else "HTTP_ERROR"
        summary = {
            "AUTHENTICATION_REQUIRED": "Authentication is required.",
            "CSRF_VALIDATION_FAILED": "CSRF validation failed.",
            "NOT_FOUND": "The requested resource was not found.",
        }.get(code, "The request could not be completed.")
        return error_response(request, error.status_code, code, summary)

    @app.get("/api/v1/system/health/live", tags=["system"])
    async def liveness() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    async def dependency_checks() -> dict[str, Any]:
        checks: dict[str, Any] = {
            "database": "ok",
            "redis": "ok",
            "admin": "ok",
            "native": "ok",
            "data_root": "ok",
            "artifact_root": "ok",
            "worker": "ok",
        }
        if isinstance(repository, SqlControlRepository):
            try:
                repository.ping()
            except Exception:
                checks["database"] = "unavailable"
            try:
                checks["admin"] = "ok" if repository.admin_setup() else "not_initialized"
            except Exception:
                checks["admin"] = "unknown"
            try:
                worker = repository.worker_health(runtime_settings.worker_lease_seconds * 2)
                checks["worker"] = public_row(worker) if worker else "unavailable"
            except Exception:
                checks["worker"] = "unknown"
        if redis_client is not None:
            try:
                await redis_client.ping()
            except RedisError:
                checks["redis"] = "unavailable"
        try:
            __import__("quant._quant_core")
        except ImportError:
            checks["native"] = "unavailable"
        if not runtime_settings.local_data_root.is_dir():
            checks["data_root"] = "unavailable"
        if not runtime_settings.artifact_root.is_dir():
            checks["artifact_root"] = "unavailable"
        return checks

    @app.get("/api/v1/system/health/ready", tags=["system"])
    async def readiness(response: Response) -> dict[str, Any]:
        checks = await dependency_checks()
        required_ok = all(
            value == "ok" or (key == "worker" and isinstance(value, dict))
            for key, value in checks.items()
        )
        if runtime_settings.environment == "test":
            required_ok = True
        response.status_code = 200 if required_ok else 503
        return {
            "status": "ready" if required_ok else "degraded",
            "version": __version__,
            "environment": runtime_settings.environment,
            "checks": checks,
        }

    @app.get("/api/v1/auth/setup", tags=["auth"])
    async def auth_setup() -> dict[str, Any]:
        return {"initialized": repository.admin_setup()}

    @app.post("/api/v1/auth/login", tags=["auth"])
    async def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        identity = (
            f"{request.client.host if request.client else 'unknown'}:{payload.username.lower()}"
        )
        if not await limiter.allow(identity):
            raise HTTPException(status_code=429, detail="LOGIN_RATE_LIMITED")
        user = repository.user_by_name(payload.username)
        if (
            user is None
            or not user["enabled"]
            or not verify_password(payload.password, user["password_hash"])
        ):
            raise HTTPException(status_code=401, detail="INVALID_CREDENTIALS")
        values = issue_session_secrets()
        repository.create_session(
            user["user_id"],
            values.token_hash,
            values.csrf_token,
            datetime.now(UTC) + timedelta(hours=runtime_settings.session_ttl_hours),
        )
        secure = runtime_settings.environment == "production"
        response.set_cookie(
            SESSION_COOKIE,
            values.token,
            httponly=True,
            samesite="strict",
            secure=secure,
            max_age=runtime_settings.session_ttl_hours * 3600,
        )
        response.set_cookie(
            CSRF_COOKIE,
            values.csrf_token,
            httponly=False,
            samesite="strict",
            secure=secure,
            max_age=runtime_settings.session_ttl_hours * 3600,
        )
        return {"user": {"user_id": user["user_id"], "username": user["username"]}}

    @app.get("/api/v1/auth/session", tags=["auth"])
    async def auth_session(
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        return {"user": {"user_id": session["user_id"], "username": session["username"]}}

    @app.delete("/api/v1/auth/session", tags=["auth"])
    async def logout(
        response: Response,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
        quant_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    ) -> Response:
        del session
        if quant_session:
            repository.delete_session(quant_session)
        response.delete_cookie(SESSION_COOKIE)
        response.delete_cookie(CSRF_COOKIE)
        response.status_code = 204
        return response

    @app.get("/api/v1/system/health", tags=["system"])
    async def detailed_health(
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        del session
        checks = await dependency_checks()
        return {
            "status": "ok",
            "version": __version__,
            "environment": runtime_settings.environment,
            "data_root": str(runtime_settings.local_data_root),
            "artifact_root": str(runtime_settings.artifact_root),
            "checks": checks,
        }

    @app.get("/api/v1/strategies", tags=["strategies"])
    async def strategies(
        session: Annotated[dict[str, Any], Depends(current_session)],
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        items, total = repository.list_strategies(
            session["user_id"], limit=min(max(limit, 1), 200), offset=max(offset, 0)
        )
        enriched: list[dict[str, Any]] = []
        for row in items:
            item = public_row(row)
            if row.get("current_version_id"):
                item["lifecycle"] = public_row(
                    repository.get_strategy_lifecycle(session["user_id"], row["current_version_id"])
                    or {}
                )
            enriched.append(item)
        return {"items": enriched, "total": total}

    @app.post("/api/v1/strategies", status_code=201, tags=["strategies"])
    async def create_strategy(
        payload: StrategyCreate,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        try:
            return public_row(
                repository.create_strategy(session["user_id"], payload.name, payload.description)
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail="STRATEGY_NAME_CONFLICT") from error

    @app.get("/api/v1/strategies/{strategy_id}", tags=["strategies"])
    async def get_strategy(
        strategy_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_strategy(session["user_id"], strategy_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return public_row(row)

    @app.patch("/api/v1/strategies/{strategy_id}", tags=["strategies"])
    async def patch_strategy(
        strategy_id: str,
        payload: StrategyPatch,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        row = repository.update_strategy(
            session["user_id"], strategy_id, payload.description, payload.archived
        )
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return public_row(row)

    @app.post("/api/v1/strategies/validate", tags=["strategies"])
    async def validate_strategy(
        payload: StrategyValidationRequest,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        del session
        issues = validate_strategy_source(payload.source)
        try:
            validate_parameter_contract(payload.parameter_schema, payload.default_parameters)
        except Exception as error:
            issues.append({"code": "PARAMETER_SCHEMA_INVALID", "message": str(error), "line": 1})
        return {"valid": not issues, "issues": issues}

    @app.post(
        "/api/v1/strategies/{strategy_id}/versions",
        status_code=201,
        tags=["strategies"],
        response_model=None,
    )
    async def create_strategy_version(
        strategy_id: str,
        payload: StrategyVersionCreate,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any] | JSONResponse:
        issues = validate_strategy_source(payload.source)
        if issues:
            return JSONResponse(
                status_code=422,
                content={
                    "error": {
                        "code": "STRATEGY_VALIDATION_FAILED",
                        "summary": "Controlled strategy validation failed.",
                        "retryable": False,
                        "details": {"issues": issues},
                        "correlation_id": "request",
                    }
                },
            )
        try:
            validate_parameter_contract(payload.parameter_schema, payload.default_parameters)
            digest = hashlib.sha256(payload.source.encode("utf-8")).hexdigest()
            row = repository.create_strategy_version(
                session["user_id"],
                strategy_id,
                payload.source,
                digest,
                payload.parameter_schema,
                payload.default_parameters,
                payload.parent_strategy_version_id,
                payload.lineage_kind,
                payload.lineage_metadata,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail="NOT_FOUND") from error
        except (ValidationError, ValueError) as error:
            raise HTTPException(status_code=422, detail="PARAMETER_SCHEMA_INVALID") from error
        return public_row(row)

    @app.get("/api/v1/strategies/{strategy_id}/versions/{version_id}", tags=["strategies"])
    async def get_strategy_version(
        strategy_id: str,
        version_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_strategy_version(session["user_id"], version_id)
        if row is None or row["strategy_id"] != strategy_id:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return public_row(row)

    @app.get("/api/v1/strategies/{strategy_id}/versions", tags=["strategies"])
    async def strategy_versions(
        strategy_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        if repository.get_strategy(session["user_id"], strategy_id) is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return {
            "items": [
                public_row(item)
                for item in repository.list_strategy_versions(session["user_id"], strategy_id)
            ]
        }

    @app.get("/api/v1/strategies/{strategy_id}/lifecycle-events", tags=["strategy-lifecycle"])
    async def strategy_lifecycle_events(
        strategy_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        if repository.get_strategy(session["user_id"], strategy_id) is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return {
            "items": repository.list_strategy_lifecycle_events_for_strategy(
                session["user_id"], strategy_id
            )
        }

    @app.get(
        "/api/v1/strategy-versions/{strategy_version_id}/lifecycle",
        tags=["strategy-lifecycle"],
    )
    async def strategy_version_lifecycle(
        strategy_version_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_strategy_lifecycle(session["user_id"], strategy_version_id)
        if row is None:
            raise HTTPException(status_code=404, detail="STRATEGY_VERSION_NOT_FOUND")
        return public_row(row)

    @app.get(
        "/api/v1/strategy-versions/{strategy_version_id}/lifecycle-events",
        tags=["strategy-lifecycle"],
    )
    async def strategy_version_lifecycle_events(
        strategy_version_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        if repository.get_strategy_version(session["user_id"], strategy_version_id) is None:
            raise HTTPException(status_code=404, detail="STRATEGY_VERSION_NOT_FOUND")
        return {
            "items": repository.list_strategy_lifecycle_events(
                session["user_id"], strategy_version_id
            )
        }

    @app.post(
        "/api/v1/strategy-versions/{strategy_version_id}/lifecycle-transitions",
        tags=["strategy-lifecycle"],
    )
    async def transition_strategy_version_lifecycle(
        strategy_version_id: str,
        payload: LifecycleTransitionRequest,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        current = repository.get_strategy_lifecycle(session["user_id"], strategy_version_id)
        if current is None:
            raise HTTPException(status_code=404, detail="STRATEGY_VERSION_NOT_FOUND")
        evidence = LifecycleTransitionEvidence()
        if payload.evaluation_id:
            evaluation = repository.get_evaluation(session["user_id"], payload.evaluation_id)
            if evaluation is not None:
                gates = evaluation.get("gates", [])
                runs = evaluation.get("runs", [])
                evidence = evidence.model_copy(
                    update={
                        "evaluation_complete": evaluation.get("status") == "completed",
                        "evaluation_verdict": evaluation.get("verdict"),
                        "data_quality_passed": not any(
                            item.get("code") == "survivorship_bias" and item.get("passed") is False
                            for item in gates
                        ),
                        "artifacts_complete": all(
                            item.get("run_manifest", {}).get("artifact_complete", True)
                            for item in runs
                        ),
                    }
                )
        if payload.to_status.value == "SHADOW":
            evidence = evidence.model_copy(update={"approval_present": True})
        command = LifecycleTransitionCommand(
            to_status=payload.to_status,
            expected_state_revision=payload.expected_state_revision,
            actor_type=LifecycleActorType.USER,
            actor_id=session["user_id"],
            evaluation_id=payload.evaluation_id,
            portfolio_version_id=payload.portfolio_version_id,
            reason=payload.reason,
        )
        try:
            state, event = repository.transition_strategy_lifecycle(
                session["user_id"], strategy_version_id, command, evidence=evidence
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail="STRATEGY_VERSION_NOT_FOUND") from error
        except LifecycleTransitionError as error:
            raise HTTPException(status_code=409, detail=error.code) from error
        return {"lifecycle": public_row(state), "event": public_row(event)}

    @app.get("/api/v1/portfolios", tags=["portfolios"])
    async def portfolios(
        session: Annotated[dict[str, Any], Depends(current_session)],
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        items, total = repository.list_portfolios(
            session["user_id"], limit=min(max(limit, 1), 200), offset=max(offset, 0)
        )
        enriched: list[dict[str, Any]] = []
        for item in items:
            row = public_row(item)
            if item.get("current_version_id"):
                row["current_version"] = repository.get_portfolio_version(
                    session["user_id"], item["current_version_id"]
                )
            enriched.append(row)
        return {"items": enriched, "total": total}

    @app.post("/api/v1/portfolios", status_code=201, tags=["portfolios"])
    async def create_portfolio(
        payload: PortfolioCreate,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        try:
            row = repository.create_portfolio(session["user_id"], payload.name, payload.description)
        except ValueError as error:
            raise HTTPException(status_code=409, detail="PORTFOLIO_NAME_CONFLICT") from error
        return public_row(row)

    @app.get("/api/v1/portfolios/{portfolio_id}", tags=["portfolios"])
    async def get_portfolio(
        portfolio_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_portfolio(session["user_id"], portfolio_id)
        if row is None:
            raise HTTPException(status_code=404, detail="PORTFOLIO_NOT_FOUND")
        if row["current_version_id"]:
            row["current_version"] = repository.get_portfolio_version(
                session["user_id"], row["current_version_id"]
            )
        return public_row(row)

    @app.get("/api/v1/portfolios/{portfolio_id}/runs", tags=["portfolios"])
    async def portfolio_runs(
        portfolio_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        items, total = repository.list_portfolio_runs(
            session["user_id"], portfolio_id, min(max(limit, 1), 200), max(offset, 0)
        )
        return {"items": [public_row(item) for item in items], "total": total}

    @app.get("/api/v1/paper/accounts/current", tags=["paper"])
    async def current_paper_account(
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        return tabular_row(repository.get_or_create_paper_account(session["user_id"]))

    @app.get("/api/v1/paper/accounts/{account_id}", tags=["paper"])
    async def paper_account(
        account_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_paper_account(session["user_id"], account_id)
        if row is None:
            raise HTTPException(status_code=404, detail="PAPER_ACCOUNT_NOT_FOUND")
        return tabular_row(row)

    def _paper_facts(account_id: str, fact: str, session: dict[str, Any]) -> dict[str, Any]:
        if repository.get_paper_account(session["user_id"], account_id) is None:
            raise HTTPException(status_code=404, detail="PAPER_ACCOUNT_NOT_FOUND")
        return {
            "items": [
                tabular_row(item)
                for item in repository.list_paper_facts(session["user_id"], account_id, fact)
            ]
        }

    @app.get("/api/v1/paper/accounts/{account_id}/snapshots", tags=["paper"])
    async def paper_account_snapshots(
        account_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        return _paper_facts(account_id, "account_snapshots", session)

    @app.get("/api/v1/paper/accounts/{account_id}/positions", tags=["paper"])
    async def paper_account_positions(
        account_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        return _paper_facts(account_id, "positions", session)

    @app.get("/api/v1/paper/accounts/{account_id}/orders", tags=["paper"])
    async def paper_account_orders(
        account_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        return _paper_facts(account_id, "orders", session)

    @app.get("/api/v1/paper/accounts/{account_id}/fills", tags=["paper"])
    async def paper_account_fills(
        account_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        return _paper_facts(account_id, "fills", session)

    @app.get("/api/v1/paper/accounts/{account_id}/ledger", tags=["paper"])
    async def paper_account_ledger(
        account_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        return _paper_facts(account_id, "ledger_entries", session)

    @app.get("/api/v1/paper/accounts/{account_id}/reconciliations", tags=["paper"])
    async def paper_account_reconciliations(
        account_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        return _paper_facts(account_id, "reconciliations", session)

    @app.post("/api/v1/paper/accounts/{account_id}/reconcile", tags=["paper"])
    async def reconcile_paper_account(
        account_id: str,
        payload: PaperReconciliationRequest,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        account = repository.get_paper_account(session["user_id"], account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="PAPER_ACCOUNT_NOT_FOUND")
        snapshots = repository.list_paper_facts(session["user_id"], account_id, "account_snapshots")
        snapshot = next(
            (
                item
                for item in snapshots
                if str(item.get("trade_date")) == payload.trade_date.isoformat()
            ),
            None,
        )
        if snapshot is None:
            raise HTTPException(status_code=409, detail="PAPER_RECONCILIATION_INPUT_MISSING")
        result = {
            "reconciliation_id": str(uuid7()),
            "account_id": account_id,
            "portfolio_run_id": snapshot.get("portfolio_run_id"),
            "trade_date": payload.trade_date,
            "status": "passed" if str(account["cash"]) == str(snapshot["cash"]) else "blocked",
            "expected_cash": snapshot["cash"],
            "actual_cash": account["cash"],
            "cash_difference": str(Decimal(str(account["cash"])) - Decimal(str(snapshot["cash"]))),
            "position_difference_count": 0,
            "details": {},
            "result_sha256": canonical_hash(
                {
                    "account": account_id,
                    "date": payload.trade_date.isoformat(),
                    "cash": str(account["cash"]),
                    "expected": str(snapshot["cash"]),
                }
            ),
            "created_at_utc": datetime.now(UTC),
        }
        try:
            return tabular_row(
                repository.save_paper_reconciliation(session["user_id"], account_id, result)
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.get("/api/v1/paper/accounts/{account_id}/schedule", tags=["paper"])
    async def paper_account_schedule(
        account_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_paper_schedule(session["user_id"], account_id)
        if row is None:
            raise HTTPException(status_code=404, detail="PAPER_ACCOUNT_NOT_FOUND")
        return tabular_row(row)

    @app.put("/api/v1/paper/accounts/{account_id}/schedule", tags=["paper"])
    async def update_paper_account_schedule(
        account_id: str,
        payload: PaperScheduleUpdate,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        try:
            row = repository.update_paper_schedule(
                session["user_id"], account_id, payload.model_dump()
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        return tabular_row(row)

    @app.post("/api/v1/portfolios/{portfolio_id}/runs", status_code=202, tags=["portfolios"])
    async def submit_portfolio_run(
        portfolio_id: str,
        payload: PortfolioRunSubmission,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=8, max_length=128)
        ],
    ) -> dict[str, Any]:
        portfolio = repository.get_portfolio(session["user_id"], portfolio_id)
        if portfolio is None:
            raise HTTPException(status_code=404, detail="PORTFOLIO_NOT_FOUND")
        version = repository.get_portfolio_version(session["user_id"], payload.portfolio_version_id)
        if version is None or version["portfolio_id"] != portfolio_id:
            raise HTTPException(status_code=404, detail="PORTFOLIO_VERSION_NOT_FOUND")
        if payload.mode == "paper" and version["mode"] == "retired":
            raise HTTPException(status_code=409, detail="PORTFOLIO_VERSION_INVALID")
        request_payload = payload.model_dump(mode="json")
        request_payload.update({"portfolio_id": portfolio_id})
        if payload.mode == "paper":
            if payload.start_date != payload.end_date:
                raise HTTPException(status_code=409, detail="PAPER_RUN_MUST_BE_ONE_TRADE_DAY")
            if version["mode"] != "active":
                raise HTTPException(status_code=409, detail="PORTFOLIO_VERSION_INVALID")
            snapshot = repository.get_snapshot(payload.data_snapshot_id)
            if snapshot is None:
                raise HTTPException(status_code=409, detail="PORTFOLIO_RUN_BLOCKED")
            quality_status = snapshot.get("reconciliation_status")
            manifest = snapshot.get("manifest") or {}
            if quality_status is None and isinstance(manifest, dict):
                quality_status = manifest.get("reconciliation_status")
            if quality_status != "passed":
                raise HTTPException(status_code=409, detail="PORTFOLIO_RUN_BLOCKED")
            try:
                raw_manifest = snapshot.get("manifest")
                manifest = (
                    DataSnapshotManifest.model_validate_json(raw_manifest)
                    if isinstance(raw_manifest, str)
                    else DataSnapshotManifest.model_validate(raw_manifest)
                )
                SnapshotMarketReader(runtime_settings.local_data_root, manifest).verify_snapshot()
            except (SnapshotReadError, ValueError, TypeError) as error:
                code = error.code if isinstance(error, SnapshotReadError) else "SNAPSHOT_INTEGRITY_FAILED"
                raise HTTPException(status_code=409, detail=code) from error
            account = repository.get_or_create_paper_account(session["user_id"])
            if account["status"] != "active":
                raise HTTPException(status_code=409, detail="PAPER_ACCOUNT_BLOCKED")
            if account.get("portfolio_id") not in (None, portfolio_id):
                raise HTTPException(status_code=409, detail="PAPER_ACCOUNT_ALREADY_BOUND")
            try:
                account = repository.bind_paper_account(
                    session["user_id"], account["account_id"], portfolio_id
                )
            except ValueError as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
            request_payload["paper_account_id"] = account["account_id"]
            for member in version.get("members", []):
                if member.get("mode") != "paper":
                    continue
                if not all(
                    member.get(key)
                    for key in (
                        "source_experiment_id",
                        "data_snapshot_id",
                        "target_artifact_sha256",
                    )
                ):
                    raise HTTPException(status_code=409, detail="PORTFOLIO_MEMBER_NOT_ELIGIBLE")
                if member["data_snapshot_id"] != payload.data_snapshot_id:
                    raise HTTPException(status_code=409, detail="PORTFOLIO_MEMBER_NOT_ELIGIBLE")
                experiment = repository.get_experiment(
                    session["user_id"], member["source_experiment_id"]
                )
                if (
                    experiment is None
                    or experiment.get("status") != "completed"
                    or experiment.get("strategy_version_id") != member["strategy_version_id"]
                    or experiment.get("data_snapshot_id") != payload.data_snapshot_id
                ):
                    raise HTTPException(status_code=409, detail="PORTFOLIO_MEMBER_NOT_ELIGIBLE")
        try:
            task, created = repository.submit_task(
                session["user_id"], "portfolio_run", idempotency_key, request_payload
            )
            run_id = str(
                uuid5(
                    NAMESPACE_URL,
                    f"quant:portfolio-run:{session['user_id']}:{portfolio_id}:{idempotency_key}",
                )
            )
            repository.create_portfolio_run(
                session["user_id"], portfolio_id, run_id, task["task_id"], request_payload
            )
        except (KeyError, ValueError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if created and redis_client is not None:
            with suppress(RedisError):
                await redis_client.publish("quant:tasks", task["task_id"])
        return {
            "portfolio_run_id": run_id,
            "task_id": task["task_id"],
            "status": task["status"],
            "mode": payload.mode,
            "account_id": request_payload.get("paper_account_id"),
            "trade_date": payload.start_date,
            "portfolio_version_id": payload.portfolio_version_id,
            "data_snapshot_id": payload.data_snapshot_id,
            "input_sha256": canonical_hash(request_payload),
            "reused": not created,
            "links": {
                "self": f"/api/v1/portfolios/{portfolio_id}/runs/{run_id}",
                "task": f"/api/v1/tasks/{task['task_id']}",
            },
        }

    @app.get("/api/v1/portfolios/{portfolio_id}/runs/{run_id}", tags=["portfolios"])
    async def portfolio_run(
        portfolio_id: str,
        run_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_portfolio_run_details(session["user_id"], portfolio_id, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="PORTFOLIO_RUN_NOT_FOUND")
        return public_row(row)

    @app.get("/api/v1/portfolios/{portfolio_id}/runs/{run_id}/allocations", tags=["portfolios"])
    async def portfolio_run_allocations(
        portfolio_id: str,
        run_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_portfolio_run_details(session["user_id"], portfolio_id, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="PORTFOLIO_RUN_NOT_FOUND")
        return {"items": row.get("allocations", [])}

    @app.get("/api/v1/portfolios/{portfolio_id}/analytics", tags=["portfolios"])
    async def portfolio_analytics(
        portfolio_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
        window: str = "all",
    ) -> dict[str, Any]:
        if repository.get_portfolio(session["user_id"], portfolio_id) is None:
            raise HTTPException(status_code=404, detail="PORTFOLIO_NOT_FOUND")
        account = repository.paper_account_for_portfolio(session["user_id"], portfolio_id)
        snapshots = (
            repository.list_paper_facts(session["user_id"], account["account_id"], "account_snapshots")
            if account is not None
            else []
        )
        ordered = sorted(snapshots, key=lambda item: str(item.get("trade_date")))
        dates: list[str] = []
        returns: list[str] = []
        drawdown: list[dict[str, str]] = []
        peak: Decimal | None = None
        previous: Decimal | None = None
        for snapshot in ordered:
            equity = Decimal(str(snapshot["total_equity"]))
            trade_date = str(snapshot["trade_date"])
            if previous is not None and previous != 0:
                dates.append(trade_date)
                returns.append(f"{((equity / previous) - 1):.10f}")
            peak = equity if peak is None else max(peak, equity)
            drawdown.append({"trade_date": trade_date, "value": f"{((equity / peak) - 1):.10f}"})
            previous = equity
        observation_status = "available" if len(returns) >= 2 else "insufficient_observations"
        return {
            "window": window,
            "availability": {
                "status": observation_status,
                "observations": len(returns),
                "reason": None if observation_status == "available" else "至少需要两个共同交易日收益观察",
            },
            "dates": dates,
            "returns": returns,
            "correlation": {},
            "contributions": {
                "items": [],
                "availability": {"status": "unavailable", "reason": "策略 Sleeve 收益产物尚未落库"},
            },
            "exposures": {
                "items": [],
                "availability": {"status": "unavailable", "reason": "组合暴露产物尚未落库"},
            },
            "drawdown": drawdown,
        }

    @app.post("/api/v1/portfolios/{portfolio_id}/versions", status_code=201, tags=["portfolios"])
    async def create_portfolio_version(
        portfolio_id: str,
        payload: PortfolioVersionCreate,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        portfolio = repository.get_portfolio(session["user_id"], portfolio_id)
        if portfolio is None:
            raise HTTPException(status_code=404, detail="PORTFOLIO_NOT_FOUND")
        current = (
            repository.get_portfolio_version(session["user_id"], portfolio["current_version_id"])
            if portfolio["current_version_id"]
            else None
        )
        version_number = int(current["version_number"]) + 1 if current else 1
        version = payload.to_domain(portfolio_id, str(uuid7()), version_number)
        try:
            row = repository.create_portfolio_version(session["user_id"], portfolio_id, version)
        except KeyError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return public_row(row)

    @app.get("/api/v1/portfolio-versions/{portfolio_version_id}", tags=["portfolios"])
    async def get_portfolio_version(
        portfolio_version_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_portfolio_version(session["user_id"], portfolio_version_id)
        if row is None:
            raise HTTPException(status_code=404, detail="PORTFOLIO_VERSION_NOT_FOUND")
        return public_row(row)

    @app.get("/api/v1/data/versions", tags=["data"])
    async def data_versions(
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        del session
        return {"items": repository.list_versions()}

    @app.get("/api/v1/data/snapshots", tags=["data"])
    async def data_snapshots(
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        del session
        return {"items": repository.list_snapshots()}

    @app.get("/api/v1/data/snapshots/{snapshot_id}", tags=["data"])
    async def data_snapshot(
        snapshot_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        del session
        row = repository.get_snapshot(snapshot_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return row

    @app.post("/api/v1/data/reconciliations", status_code=201, tags=["data"])
    async def create_data_reconciliation(
        payload: DataReconciliationRequest,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        del session
        try:
            dataset = DatasetName(payload.dataset)
            report = reconcile_versions(
                runtime_settings.local_data_root,
                metadata_repository,
                dataset=dataset,
                primary_version_id=payload.primary_version_id,
                secondary_version_id=payload.secondary_version_id,
                start_date=payload.start_date,
                end_date=payload.end_date,
            )
            metadata_repository.save_reconciliation(report)
        except (KeyError, ValueError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return report.model_dump(mode="json")

    @app.post("/api/v1/data/snapshots/{snapshot_id}/quality/approve", tags=["data"])
    async def approve_data_snapshot_quality(
        snapshot_id: str,
        payload: DataSnapshotQualityApproval,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
    ) -> dict[str, Any]:
        del session
        snapshot = metadata_repository.get_snapshot(snapshot_id)
        report = metadata_repository.get_reconciliation(payload.reconciliation_id)
        if snapshot is None:
            raise HTTPException(status_code=404, detail="DATA_SNAPSHOT_NOT_FOUND")
        if report is None:
            raise HTTPException(status_code=404, detail="DATA_RECONCILIATION_NOT_FOUND")
        if report.status == "blocked":
            raise HTTPException(status_code=409, detail="DATA_RECONCILIATION_BLOCKED")
        try:
            revised = DataSnapshotService(
                runtime_settings.local_data_root, metadata_repository
            ).approve_reconciliation(snapshot, report)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return revised.model_dump(mode="json")

    @app.get("/api/v1/data/reconciliations", tags=["data"])
    async def data_reconciliations(
        session: Annotated[dict[str, Any], Depends(current_session)],
        dataset: str | None = None,
    ) -> dict[str, Any]:
        del session
        try:
            dataset_value = DatasetName(dataset) if dataset else None
        except ValueError as error:
            raise HTTPException(status_code=422, detail="INVALID_DATASET") from error
        return {
            "items": [
                item.model_dump(mode="json")
                for item in metadata_repository.list_reconciliations(dataset_value)
            ]
        }

    @app.get("/api/v1/data/reconciliations/{reconciliation_id}", tags=["data"])
    async def data_reconciliation(
        reconciliation_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        del session
        item = metadata_repository.get_reconciliation(reconciliation_id)
        if item is None:
            raise HTTPException(status_code=404, detail="DATA_RECONCILIATION_NOT_FOUND")
        return item.model_dump(mode="json")

    @app.get("/api/v1/data/snapshots/{snapshot_id}/quality", tags=["data"])
    async def data_snapshot_quality(
        snapshot_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        del session
        row = metadata_repository.get_snapshot(snapshot_id)
        if row is not None:
            return {
                "data_snapshot_id": snapshot_id,
                "quality_status": row.quality_status,
                "reconciliation_status": row.reconciliation_status,
                "critical_conflict_count": row.critical_conflict_count,
                "warning_count": row.warning_count,
                "quality_report_hash": row.quality_report_hash,
                "paper_allowed": row.reconciliation_status == "passed",
            }
        control_row = repository.get_snapshot(snapshot_id)
        if control_row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return {
            "data_snapshot_id": snapshot_id,
            "quality_status": control_row.get(
                "quality_status",
                (control_row.get("manifest") or {}).get("quality_status", "unknown"),
            ),
            "reconciliation_status": control_row.get(
                "reconciliation_status",
                (control_row.get("manifest") or {}).get("reconciliation_status", "unknown"),
            ),
            "critical_conflict_count": control_row.get(
                "critical_conflict_count",
                (control_row.get("manifest") or {}).get("critical_conflict_count", 0),
            ),
            "warning_count": control_row.get(
                "warning_count", (control_row.get("manifest") or {}).get("warning_count", 0)
            ),
            "quality_report_hash": control_row.get(
                "quality_report_hash",
                (control_row.get("manifest") or {}).get("quality_report_hash"),
            ),
            "paper_allowed": control_row.get(
                "reconciliation_status",
                (control_row.get("manifest") or {}).get("reconciliation_status"),
            )
            == "passed",
        }

    @app.get("/api/v1/data/snapshots/{snapshot_id}/instruments", tags=["data"])
    async def snapshot_instruments(
        snapshot_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
        with_bars: bool = False,
    ) -> dict[str, Any]:
        del session
        row = repository.get_snapshot(snapshot_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        items = repository.snapshot_instruments(snapshot_id)
        scope = "all"
        if with_bars:
            try:
                raw_manifest = row["manifest"]
                manifest = (
                    DataSnapshotManifest.model_validate_json(raw_manifest)
                    if isinstance(raw_manifest, str)
                    else DataSnapshotManifest.model_validate(raw_manifest)
                )
                reader = SnapshotMarketReader(runtime_settings.local_data_root, manifest)
                available = reader.daily_bars_instruments()
            except SnapshotReadError as error:
                raise HTTPException(status_code=409, detail=error.code) from error
            except (ValueError, TypeError):
                raise HTTPException(status_code=409, detail="SNAPSHOT_INTEGRITY_FAILED") from None
            items = [item for item in items if item["instrument_id"] in available]
            scope = "with_bars"
        return {"items": items, "total": len(items), "scope": scope}

    @app.get("/api/v1/data/snapshots/{snapshot_id}/bars", tags=["data"])
    async def snapshot_bars(
        snapshot_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
        instrument_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
        price: str = "actual",
    ) -> dict[str, Any]:
        del session
        if price not in {"actual", "qfq", "hfq"}:
            raise HTTPException(status_code=422, detail="INVALID_PRICE_MODE")
        row = repository.get_snapshot(snapshot_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        try:
            raw_manifest = row["manifest"]
            manifest = (
                DataSnapshotManifest.model_validate_json(raw_manifest)
                if isinstance(raw_manifest, str)
                else DataSnapshotManifest.model_validate(raw_manifest)
            )
        except (ValueError, TypeError):
            raise HTTPException(status_code=409, detail="SNAPSHOT_INTEGRITY_FAILED") from None
        window_start = start_date or manifest.start_date
        window_end = end_date or manifest.end_date
        try:
            reader = SnapshotMarketReader(runtime_settings.local_data_root, manifest)
            items = reader.bars(instrument_id, window_start, window_end, price)
        except SnapshotReadError as error:
            status = {
                "NOT_FOUND": 404,
                "INSTRUMENT_NOT_IN_SNAPSHOT": 404,
                "OUTSIDE_SNAPSHOT_RANGE": 422,
                "INVALID_RANGE": 422,
                "ADJUSTMENT_POLICY_UNAVAILABLE": 422,
            }.get(error.code, 409)
            raise HTTPException(status_code=status, detail=error.code) from error
        if len(items) > 5000:
            raise HTTPException(status_code=422, detail="BAR_RANGE_TOO_LARGE")
        instrument = reader.instrument(instrument_id)
        return {
            "instrument": instrument,
            "price": price,
            "coverage": {
                "start_date": str(manifest.start_date),
                "end_date": str(manifest.end_date),
            },
            "items": items,
        }

    @app.post("/api/v1/backtests", status_code=202, tags=["backtests"])
    async def submit_backtest(
        payload: BacktestSubmission,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=8, max_length=128)
        ],
    ) -> dict[str, Any]:
        version = repository.get_strategy_version(session["user_id"], payload.strategy_version_id)
        if version is None:
            raise HTTPException(status_code=404, detail="STRATEGY_VERSION_NOT_FOUND")
        try:
            Draft202012Validator(version["parameter_schema"]).validate(payload.parameters)
            task, created = repository.submit_task(
                session["user_id"],
                "backtest",
                idempotency_key,
                json.loads(payload.model_dump_json()),
            )
        except ValidationError as error:
            raise HTTPException(status_code=422, detail="STRATEGY_PARAMETERS_INVALID") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if created and redis_client is not None:
            with suppress(RedisError):
                await redis_client.publish("quant:tasks", task["task_id"])
        return {
            "task_id": task["task_id"],
            "status": task["status"],
            "reused": not created,
            "links": {
                "self": f"/api/v1/tasks/{task['task_id']}",
                "events": f"/api/v1/tasks/{task['task_id']}/events",
            },
        }

    @app.get("/api/v1/tasks", tags=["tasks"])
    async def tasks(
        session: Annotated[dict[str, Any], Depends(current_session)],
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        items, total = repository.list_tasks(
            session["user_id"], limit=min(max(limit, 1), 200), offset=max(offset, 0)
        )
        return {"items": [public_row(row) for row in items], "total": total}

    @app.get("/api/v1/tasks/{task_id}", tags=["tasks"])
    async def task(
        task_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_task(session["user_id"], task_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return public_row(row)

    @app.post("/api/v1/tasks/{task_id}/cancel", tags=["tasks"])
    async def cancel_task(
        task_id: str, session: Annotated[dict[str, Any], Depends(mutation_session)]
    ) -> dict[str, Any]:
        try:
            row = repository.cancel_task(session["user_id"], task_id)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return public_row(row)

    @app.get("/api/v1/tasks/{task_id}/events", tags=["tasks"])
    async def task_events(
        task_id: str,
        request: Request,
        session: Annotated[dict[str, Any], Depends(current_session)],
        after: int = 0,
        last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    ) -> StreamingResponse:
        task_row = repository.get_task(session["user_id"], task_id)
        if task_row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        cursor = max(after, int(last_event_id or 0))

        async def stream() -> AsyncIterator[str]:
            nonlocal cursor
            idle = 0
            while not await request.is_disconnected():
                events = repository.list_events(task_id, cursor, 500)
                if events:
                    idle = 0
                    for event in events:
                        cursor = int(event["event_id"])
                        body = {"event_schema_version": "1.0", **public_row(event)}
                        yield f"id: {cursor}\nevent: {event['event_type']}\ndata: {json.dumps(body, default=str)}\n\n"
                    latest = repository.get_task(session["user_id"], task_id)
                    if latest and latest["status"] in TERMINAL_STATES:
                        return
                else:
                    await asyncio.sleep(1)
                    idle += 1
                    if idle >= runtime_settings.sse_heartbeat_seconds:
                        yield ": heartbeat\n\n"
                        idle = 0

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/v1/experiments", tags=["experiments"])
    async def experiments(
        session: Annotated[dict[str, Any], Depends(current_session)],
        limit: int = 50,
        offset: int = 0,
        data_snapshot_id: str | None = None,
        strategy_version_id: str | None = None,
    ) -> dict[str, Any]:
        items, total = repository.list_experiments(
            session["user_id"],
            limit=min(max(limit, 1), 200),
            offset=max(offset, 0),
            data_snapshot_id=data_snapshot_id,
            strategy_version_id=strategy_version_id,
        )
        return {"items": items, "total": total}

    @app.post(
        "/api/v1/strategy-versions/{strategy_version_id}/evaluations",
        status_code=202,
        tags=["evaluations"],
    )
    async def submit_evaluation(
        strategy_version_id: str,
        payload: EvaluationSubmission,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=8, max_length=128)
        ],
    ) -> dict[str, Any]:
        version = repository.get_strategy_version(session["user_id"], strategy_version_id)
        if version is None:
            raise HTTPException(status_code=404, detail="STRATEGY_VERSION_NOT_FOUND")
        for run in payload.runs:
            experiment = repository.get_experiment(session["user_id"], run.experiment_id)
            if experiment is None:
                raise HTTPException(status_code=404, detail="EVALUATION_EXPERIMENT_NOT_FOUND")
            if experiment["status"] != "completed":
                raise HTTPException(status_code=409, detail="EVALUATION_EXPERIMENT_NOT_COMPLETED")
            if experiment["strategy_version_id"] != strategy_version_id:
                raise HTTPException(status_code=409, detail="EVALUATION_INPUT_MISMATCH")
        request_payload = payload.model_dump(mode="json")
        request_payload.update(
            {
                "evaluation_id": str(
                    uuid5(
                        NAMESPACE_URL,
                        f"quant:evaluation:{session['user_id']}:{strategy_version_id}:{idempotency_key}",
                    )
                ),
                "strategy_version_id": strategy_version_id,
            }
        )
        try:
            task, created = repository.submit_task(
                session["user_id"], "evaluation", idempotency_key, request_payload
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if created and redis_client is not None:
            with suppress(RedisError):
                await redis_client.publish("quant:tasks", task["task_id"])
        return {
            "task_id": task["task_id"],
            "status": task["status"],
            "reused": not created,
            "evaluation_id": request_payload["evaluation_id"],
            "links": {
                "self": f"/api/v1/tasks/{task['task_id']}",
                "events": f"/api/v1/tasks/{task['task_id']}/events",
            },
        }

    @app.get("/api/v1/evaluations/{evaluation_id}", tags=["evaluations"])
    async def evaluation(
        evaluation_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        row = repository.get_evaluation(session["user_id"], evaluation_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return tabular_row(row)

    @app.get("/api/v1/strategy-versions/{strategy_version_id}/evaluations", tags=["evaluations"])
    async def strategy_version_evaluations(
        strategy_version_id: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
    ) -> dict[str, Any]:
        if repository.get_strategy_version(session["user_id"], strategy_version_id) is None:
            raise HTTPException(status_code=404, detail="STRATEGY_VERSION_NOT_FOUND")
        return {
            "items": [
                tabular_row(item)
                for item in repository.list_evaluations(session["user_id"], strategy_version_id)
            ]
        }

    @app.get("/api/v1/experiments/compare", tags=["experiments"])
    async def experiments_compare(
        session: Annotated[dict[str, Any], Depends(current_session)],
        ids: str,
    ) -> dict[str, Any]:
        experiment_ids = [item for item in ids.split(",") if item]
        if len(experiment_ids) < 2 or len(experiment_ids) > 6:
            raise HTTPException(status_code=422, detail="COMPARISON_INVALID_COUNT")
        curves: dict[str, dict[str, str]] = {}
        experiments: list[dict[str, Any]] = []
        for experiment_id in dict.fromkeys(experiment_ids):
            row = repository.get_experiment(session["user_id"], experiment_id)
            if row is None:
                raise HTTPException(status_code=404, detail="NOT_FOUND")
            if row["status"] != "completed":
                raise HTTPException(status_code=409, detail="EXPERIMENT_NOT_COMPLETED")
            path = experiment_file(row, "presentation/equity_curve.parquet")
            curve = {
                str(item["trade_date"]): tabular_row(item)["strategy_equity"]
                for item in pq.read_table(path).to_pylist()
            }
            curves[experiment_id] = curve
            experiments.append(
                {
                    "experiment_id": experiment_id,
                    "deterministic_result_hash": row["deterministic_result_hash"],
                    "benchmark_instrument_id": row["benchmark_instrument_id"],
                    "metrics": row["metrics"],
                    "created_at_utc": row["created_at_utc"],
                }
            )
        common_dates = sorted(set.intersection(*(set(curve) for curve in curves.values())))
        return {
            "experiments": experiments,
            "dates": common_dates,
            "series": {
                experiment_id: [curve.get(d) for d in common_dates]
                for experiment_id, curve in curves.items()
            },
        }

    @app.get("/api/v1/experiments/{experiment_id}", tags=["experiments"])
    async def experiment(
        experiment_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        row["archive"] = repository.latest_archive_attempt(experiment_id)
        return row

    @app.get(
        "/api/v1/experiments/{experiment_id}/trade-points",
        response_model=TradePointsResponse,
        tags=["experiments"],
    )
    async def experiment_trade_points(
        experiment_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> TradePointsResponse:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        if row["status"] != "completed":
            raise HTTPException(status_code=409, detail="EXPERIMENT_NOT_COMPLETED")
        try:
            base = experiment_file(row, "request.json").parent
            request = json.loads((base / "request.json").read_text(encoding="utf-8"))
            orders = pq.read_table(experiment_file(row, ARTIFACT_KINDS["orders"])).to_pylist()
            fills = pq.read_table(experiment_file(row, ARTIFACT_KINDS["fills"])).to_pylist()
            rejections = pq.read_table(
                experiment_file(row, ARTIFACT_KINDS["rejections"])
            ).to_pylist()
        except (json.JSONDecodeError, OSError, TypeError, ValueError) as error:
            raise HTTPException(status_code=409, detail="ARTIFACT_INTEGRITY_FAILED") from error
        return TradePointsResponse.model_validate(
            build_trade_points(
                experiment_id=experiment_id,
                data_snapshot_id=str(row["data_snapshot_id"]),
                request=request if isinstance(request, dict) else {},
                orders=orders,
                fills=fills,
                rejections=rejections,
            )
        )

    @app.post("/api/v1/experiments/{experiment_id}/replay", status_code=202, tags=["experiments"])
    async def replay_experiment(
        experiment_id: str,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=8, max_length=128)
        ],
    ) -> dict[str, Any]:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        if row["status"] != "completed":
            raise HTTPException(status_code=409, detail="EXPERIMENT_NOT_COMPLETED")
        try:
            task, created = repository.submit_task(
                session["user_id"], "replay", idempotency_key, {"experiment_id": experiment_id}
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if created and redis_client is not None:
            with suppress(RedisError):
                await redis_client.publish("quant:tasks", task["task_id"])
        return {
            "task_id": task["task_id"],
            "status": task["status"],
            "reused": not created,
            "links": {
                "self": f"/api/v1/tasks/{task['task_id']}",
                "events": f"/api/v1/tasks/{task['task_id']}/events",
            },
        }

    @app.get("/api/v1/experiments/{experiment_id}/replays", tags=["experiments"])
    async def experiment_replays(
        experiment_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return {
            "items": [
                tabular_row(item) for item in repository.list_experiment_replays(experiment_id)
            ]
        }

    @app.post("/api/v1/experiments/{experiment_id}/archive", status_code=202, tags=["experiments"])
    async def archive_experiment(
        experiment_id: str,
        session: Annotated[dict[str, Any], Depends(mutation_session)],
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=8, max_length=128)
        ],
    ) -> dict[str, Any]:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        if row["status"] != "completed":
            raise HTTPException(status_code=409, detail="EXPERIMENT_NOT_COMPLETED")
        try:
            task, created = repository.submit_task(
                session["user_id"], "archive", idempotency_key, {"experiment_id": experiment_id}
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if created and redis_client is not None:
            with suppress(RedisError):
                await redis_client.publish("quant:tasks", task["task_id"])
        return {
            "task_id": task["task_id"],
            "status": task["status"],
            "reused": not created,
            "links": {
                "self": f"/api/v1/tasks/{task['task_id']}",
                "events": f"/api/v1/tasks/{task['task_id']}/events",
            },
        }

    @app.get("/api/v1/experiments/{experiment_id}/archive-attempts", tags=["experiments"])
    async def experiment_archive_attempts(
        experiment_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        return {
            "items": [tabular_row(item) for item in repository.list_archive_attempts(experiment_id)]
        }

    def experiment_file(row: dict[str, Any], filename: str) -> Path:
        base = (runtime_settings.artifact_root / str(row["artifact_relative_path"])).resolve()
        native = importlib.import_module("quant._quant_core")
        verification = json.loads(
            native.verify_experiment_json(str(runtime_settings.artifact_root), row["experiment_id"])
        )
        if not verification.get("valid"):
            raise HTTPException(status_code=409, detail="ARTIFACT_INTEGRITY_FAILED")
        target = (base / filename).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(status_code=404, detail="ARTIFACT_NOT_FOUND")
        if filename.startswith("presentation/"):
            expected = next(
                (
                    item["sha256"]
                    for item in row["presentation_manifest"].get("files", [])
                    if item["relative_path"] == filename
                ),
                None,
            )
            if expected is None or sha256_file(target) != expected:
                raise HTTPException(status_code=409, detail="ARTIFACT_INTEGRITY_FAILED")
        return target

    @app.get("/api/v1/experiments/{experiment_id}/curve", tags=["experiments"])
    async def experiment_curve(
        experiment_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        path = experiment_file(row, "presentation/equity_curve.parquet")
        return {
            "items": [tabular_row(item) for item in pq.read_table(path).to_pylist()],
            "benchmark_label": "沪深300 ETF代理",
        }

    @app.get("/api/v1/experiments/{experiment_id}/artifacts/{kind}", tags=["experiments"])
    async def experiment_artifact(
        experiment_id: str,
        kind: str,
        session: Annotated[dict[str, Any], Depends(current_session)],
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        if kind not in ARTIFACT_KINDS or offset < 0 or limit < 1 or limit > 1000:
            raise HTTPException(status_code=422, detail="INVALID_ARTIFACT_QUERY")
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        table = pq.read_table(experiment_file(row, ARTIFACT_KINDS[kind])).slice(offset, limit)
        return {
            "items": [tabular_row(item) for item in table.to_pylist()],
            "offset": offset,
            "limit": limit,
        }

    @app.get("/api/v1/experiments/{experiment_id}/logs", tags=["experiments"])
    async def experiment_logs(
        experiment_id: str, session: Annotated[dict[str, Any], Depends(current_session)]
    ) -> dict[str, Any]:
        row = repository.get_experiment(session["user_id"], experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="NOT_FOUND")
        lines = experiment_file(row, "logs.jsonl").read_text(encoding="utf-8").splitlines()
        return {"items": [json.loads(line) for line in lines[-1000:] if line]}

    return app


app = create_app()


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        "quant.api.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.environment == "development",
    )


if __name__ == "__main__":
    run()
