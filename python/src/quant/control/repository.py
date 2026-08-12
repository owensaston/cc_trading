"""PostgreSQL and in-memory repositories for the M4 control plane."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from uuid6 import uuid7

from quant.control.lifecycle import (
    LifecycleTransitionCommand,
    LifecycleTransitionEvidence,
    StrategyLifecycle,
    transition_lifecycle,
)
from quant.control.security import token_hash
from quant.data.metadata import normalize_database_url
from quant.evaluation.service import StrategyEvaluationResult
from quant.portfolio.models import PortfolioVersion, portfolio_version_config_hash

TERMINAL_TASK_STATES = {"completed", "failed", "cancelled"}


def utcnow() -> datetime:
    return datetime.now(UTC)


def canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class InMemoryControlRepository:
    """Deterministic repository used by isolated API and worker tests."""

    def __init__(self) -> None:
        self.users: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self.strategies: dict[str, dict[str, Any]] = {}
        self.versions: dict[str, dict[str, Any]] = {}
        self.lifecycle: dict[str, dict[str, Any]] = {}
        self.lifecycle_events: list[dict[str, Any]] = []
        self.portfolios: dict[str, dict[str, Any]] = {}
        self.portfolio_versions: dict[str, dict[str, Any]] = {}
        self.portfolio_members: list[dict[str, Any]] = []
        self.tasks: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.experiments: dict[str, dict[str, Any]] = {}
        self.artifacts: list[dict[str, Any]] = []
        self.replays: list[dict[str, Any]] = []
        self.archive_attempts: list[dict[str, Any]] = []
        self.evaluations: dict[str, dict[str, Any]] = {}
        self.evaluation_runs: list[dict[str, Any]] = []
        self.portfolio_runs: dict[str, dict[str, Any]] = {}
        self.portfolio_allocations: list[dict[str, Any]] = []
        self.portfolio_risk_events: list[dict[str, Any]] = []
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.paper_accounts: dict[str, dict[str, Any]] = {}
        self.paper_account_snapshots: list[dict[str, Any]] = []
        self.paper_positions: list[dict[str, Any]] = []
        self.paper_orders: list[dict[str, Any]] = []
        self.paper_fills: list[dict[str, Any]] = []
        self.paper_ledger_entries: list[dict[str, Any]] = []
        self.paper_reconciliations: list[dict[str, Any]] = []
        self.paper_run_schedules: dict[str, dict[str, Any]] = {}
        self.worker_heartbeats: dict[str, dict[str, Any]] = {}
        self._event_id = 0
        self._lock = RLock()

    def bootstrap_admin(self, username: str, password_hash: str) -> str:
        with self._lock:
            if self.users:
                raise ValueError("Administrator is already initialized.")
            user_id = str(uuid7())
            self.users[user_id] = {
                "user_id": user_id,
                "username": username,
                "password_hash": password_hash,
                "enabled": True,
                "created_at_utc": utcnow(),
            }
            return user_id

    def admin_setup(self) -> bool:
        return bool(self.users)

    def record_worker_heartbeat(
        self, worker_id: str, version: str, details: dict[str, Any]
    ) -> None:
        now = utcnow()
        previous = self.worker_heartbeats.get(worker_id)
        self.worker_heartbeats[worker_id] = {
            "worker_id": worker_id,
            "version": version,
            "started_at_utc": previous["started_at_utc"] if previous else now,
            "heartbeat_at_utc": now,
            "details": deepcopy(details),
        }

    def worker_health(self, max_age_seconds: int) -> dict[str, Any] | None:
        if not self.worker_heartbeats:
            return None
        latest = max(self.worker_heartbeats.values(), key=lambda row: row["heartbeat_at_utc"])
        if latest["heartbeat_at_utc"] < utcnow() - timedelta(seconds=max_age_seconds):
            return None
        return deepcopy(latest)

    def user_by_name(self, username: str) -> dict[str, Any] | None:
        return next((deepcopy(v) for v in self.users.values() if v["username"] == username), None)

    def create_session(
        self, user_id: str, hashed_token: str, csrf_token: str, expires_at: datetime
    ) -> str:
        session_id = str(uuid7())
        self.sessions[hashed_token] = {
            "session_id": session_id,
            "user_id": user_id,
            "token_hash": hashed_token,
            "csrf_token": csrf_token,
            "expires_at_utc": expires_at,
            "last_seen_at_utc": utcnow(),
        }
        return session_id

    def session_by_token(self, token: str) -> dict[str, Any] | None:
        row = self.sessions.get(token_hash(token))
        if row is None or row["expires_at_utc"] <= utcnow():
            return None
        result = deepcopy(row)
        result.update(self.users[row["user_id"]])
        return result

    def delete_session(self, token: str) -> None:
        self.sessions.pop(token_hash(token), None)

    def create_strategy(self, owner_id: str, name: str, description: str) -> dict[str, Any]:
        if any(v["owner_id"] == owner_id and v["name"] == name for v in self.strategies.values()):
            raise ValueError("Strategy name already exists.")
        now = utcnow()
        strategy_id = str(uuid7())
        row = {
            "strategy_id": strategy_id,
            "owner_id": owner_id,
            "name": name,
            "description": description,
            "archived": False,
            "current_version_id": None,
            "created_at_utc": now,
            "updated_at_utc": now,
        }
        self.strategies[strategy_id] = row
        return deepcopy(row)

    def list_strategies(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [deepcopy(v) for v in self.strategies.values() if v["owner_id"] == owner_id]
        rows.sort(key=lambda item: item["updated_at_utc"], reverse=True)
        return rows[offset : offset + limit], len(rows)

    def get_strategy(self, owner_id: str, strategy_id: str) -> dict[str, Any] | None:
        row = self.strategies.get(strategy_id)
        return deepcopy(row) if row and row["owner_id"] == owner_id else None

    def update_strategy(
        self, owner_id: str, strategy_id: str, description: str | None, archived: bool | None
    ) -> dict[str, Any] | None:
        row = self.strategies.get(strategy_id)
        if row is None or row["owner_id"] != owner_id:
            return None
        if description is not None:
            row["description"] = description
        if archived is not None:
            row["archived"] = archived
        row["updated_at_utc"] = utcnow()
        return deepcopy(row)

    def create_strategy_version(
        self,
        owner_id: str,
        strategy_id: str,
        source: str,
        source_sha256: str,
        parameter_schema: dict[str, Any],
        defaults: dict[str, Any],
        parent_strategy_version_id: str | None = None,
        lineage_kind: str = "manual",
        lineage_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        strategy = self.strategies.get(strategy_id)
        if strategy is None or strategy["owner_id"] != owner_id:
            raise KeyError(strategy_id)
        if parent_strategy_version_id is not None:
            parent = self.versions.get(parent_strategy_version_id)
            if parent is None:
                raise KeyError(parent_strategy_version_id)
            if parent["strategy_id"] != strategy_id:
                raise ValueError("STRATEGY_LINEAGE_PARENT_MISMATCH")
        previous = [v for v in self.versions.values() if v["strategy_id"] == strategy_id]
        duplicate = next((v for v in previous if v["source_sha256"] == source_sha256), None)
        if duplicate:
            return deepcopy(duplicate)
        version_id = str(uuid7())
        row = {
            "strategy_version_id": version_id,
            "strategy_id": strategy_id,
            "version_number": len(previous) + 1,
            "source": source,
            "source_sha256": source_sha256,
            "parameter_schema": deepcopy(parameter_schema),
            "default_parameters": deepcopy(defaults),
            "execution_mode": "controlled",
            "parent_strategy_version_id": parent_strategy_version_id,
            "lineage_kind": lineage_kind,
            "lineage_metadata": deepcopy(lineage_metadata or {}),
            "created_at_utc": utcnow(),
        }
        self.versions[version_id] = row
        self.lifecycle[version_id] = {
            "strategy_version_id": version_id,
            "status": "RESEARCH",
            "state_revision": 0,
            "latest_evaluation_id": None,
            "reason": "",
            "updated_at_utc": utcnow(),
        }
        strategy["current_version_id"] = version_id
        strategy["updated_at_utc"] = utcnow()
        return deepcopy(row)

    def get_strategy_version(self, owner_id: str, version_id: str) -> dict[str, Any] | None:
        row = self.versions.get(version_id)
        if row is None:
            return None
        strategy = self.strategies[row["strategy_id"]]
        return deepcopy(row) if strategy["owner_id"] == owner_id else None

    def list_strategy_versions(self, owner_id: str, strategy_id: str) -> list[dict[str, Any]]:
        strategy = self.get_strategy(owner_id, strategy_id)
        if strategy is None:
            return []
        rows = [deepcopy(row) for row in self.versions.values() if row["strategy_id"] == strategy_id]
        rows.sort(key=lambda item: item["version_number"], reverse=True)
        return rows

    def get_strategy_lifecycle(
        self, owner_id: str, strategy_version_id: str
    ) -> dict[str, Any] | None:
        version = self.get_strategy_version(owner_id, strategy_version_id)
        if version is None or strategy_version_id not in self.lifecycle:
            return None
        return deepcopy(self.lifecycle[strategy_version_id])

    def list_strategy_lifecycle_events(
        self, owner_id: str, strategy_version_id: str
    ) -> list[dict[str, Any]]:
        if self.get_strategy_version(owner_id, strategy_version_id) is None:
            return []
        return [
            deepcopy(row)
            for row in self.lifecycle_events
            if row["strategy_version_id"] == strategy_version_id
        ]

    def list_strategy_lifecycle_events_for_strategy(
        self, owner_id: str, strategy_id: str
    ) -> list[dict[str, Any]]:
        if self.get_strategy(owner_id, strategy_id) is None:
            return []
        version_ids = {row["strategy_version_id"] for row in self.versions.values() if row["strategy_id"] == strategy_id}
        rows = [deepcopy(row) for row in self.lifecycle_events if row["strategy_version_id"] in version_ids]
        rows.sort(key=lambda item: item["occurred_at_utc"], reverse=True)
        return rows

    def transition_strategy_lifecycle(
        self,
        owner_id: str,
        strategy_version_id: str,
        command: LifecycleTransitionCommand,
        evidence: LifecycleTransitionEvidence | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if self.get_strategy_version(owner_id, strategy_version_id) is None:
            raise KeyError(strategy_version_id)
        current_row = self.lifecycle[strategy_version_id]
        current = StrategyLifecycle.model_validate(current_row)
        next_state, event = transition_lifecycle(
            current, command, evidence=evidence, event_id=str(uuid7())
        )
        next_row = next_state.model_dump()
        event_row = event.model_dump()
        self.lifecycle[strategy_version_id] = next_row
        self.lifecycle_events.append(event_row)
        return deepcopy(next_row), deepcopy(event_row)

    def create_portfolio(self, owner_id: str, name: str, description: str = "") -> dict[str, Any]:
        if any(v["owner_id"] == owner_id and v["name"] == name for v in self.portfolios.values()):
            raise ValueError("Portfolio name already exists.")
        now = utcnow()
        portfolio_id = str(uuid7())
        row = {
            "portfolio_id": portfolio_id,
            "owner_id": owner_id,
            "name": name,
            "description": description,
            "status": "draft",
            "current_version_id": None,
            "paper_account_id": None,
            "created_at_utc": now,
            "updated_at_utc": now,
        }
        self.portfolios[portfolio_id] = row
        return deepcopy(row)

    def get_or_create_paper_account(self, owner_id: str) -> dict[str, Any]:
        existing = next(
            (row for row in self.paper_accounts.values() if row["owner_id"] == owner_id), None
        )
        if existing is not None:
            return deepcopy(existing)
        now = utcnow()
        account_id = str(uuid7())
        row = {
            "account_id": account_id,
            "owner_id": owner_id,
            "status": "active",
            "portfolio_id": None,
            "initial_cash": "200000.0000",
            "cash": "200000.0000",
            "available_cash": "200000.0000",
            "current_trade_date": None,
            "created_at_utc": now,
            "updated_at_utc": now,
        }
        self.paper_accounts[account_id] = row
        self.paper_run_schedules[account_id] = {
            "account_id": account_id,
            "enabled": False,
            "run_time": "16:30",
            "timezone": "Asia/Shanghai",
            "last_scheduled_trade_date": None,
            "updated_at_utc": now,
        }
        return deepcopy(row)

    def get_paper_account(self, owner_id: str, account_id: str) -> dict[str, Any] | None:
        row = self.paper_accounts.get(account_id)
        return deepcopy(row) if row and row["owner_id"] == owner_id else None

    def paper_account_for_portfolio(
        self, owner_id: str, portfolio_id: str
    ) -> dict[str, Any] | None:
        row = next(
            (
                item
                for item in self.paper_accounts.values()
                if item["owner_id"] == owner_id and item.get("portfolio_id") == portfolio_id
            ),
            None,
        )
        return deepcopy(row) if row else None

    def bind_paper_account(self, owner_id: str, account_id: str, portfolio_id: str) -> dict[str, Any]:
        row = self.get_paper_account(owner_id, account_id)
        if row is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        if row["portfolio_id"] not in (None, portfolio_id):
            raise ValueError("PAPER_ACCOUNT_ALREADY_BOUND")
        for account in self.paper_accounts.values():
            if account["owner_id"] == owner_id and account["status"] == "active" and account["portfolio_id"] == portfolio_id and account["account_id"] != account_id:
                raise ValueError("PAPER_PORTFOLIO_ALREADY_BOUND")
        row["portfolio_id"] = portfolio_id
        row["updated_at_utc"] = utcnow()
        self.paper_accounts[account_id] = row
        return deepcopy(row)

    def list_paper_facts(self, owner_id: str, account_id: str, fact: str) -> list[dict[str, Any]]:
        if self.get_paper_account(owner_id, account_id) is None:
            return []
        values = getattr(self, f"paper_{fact}", [])
        rows = [deepcopy(row) for row in values if row.get("account_id") == account_id]
        rows.sort(key=lambda item: (str(item.get("trade_date") or ""), str(item.get("created_at_utc") or "")), reverse=True)
        return rows

    def get_paper_schedule(self, owner_id: str, account_id: str) -> dict[str, Any] | None:
        if self.get_paper_account(owner_id, account_id) is None:
            return None
        row = self.paper_run_schedules.get(account_id)
        return deepcopy(row) if row else None

    def update_paper_schedule(self, owner_id: str, account_id: str, values: dict[str, Any]) -> dict[str, Any]:
        if self.get_paper_account(owner_id, account_id) is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        row = self.paper_run_schedules.setdefault(
            account_id,
            {"account_id": account_id, "enabled": False, "run_time": "16:30", "timezone": "Asia/Shanghai"},
        )
        row.update(values, updated_at_utc=utcnow())
        return deepcopy(row)

    def save_paper_facts(
        self,
        owner_id: str,
        account_id: str,
        *,
        account_update: dict[str, Any],
        snapshots: list[dict[str, Any]],
        positions: list[dict[str, Any]],
        orders: list[dict[str, Any]],
        fills: list[dict[str, Any]],
        ledger_entries: list[dict[str, Any]],
        reconciliation: dict[str, Any],
    ) -> None:
        if self.get_paper_account(owner_id, account_id) is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        if any(row["account_id"] == account_id and row["trade_date"] == reconciliation["trade_date"] for row in self.paper_reconciliations):
            raise ValueError("PAPER_DAY_ALREADY_RECONCILED")
        self.paper_account_snapshots.extend(deepcopy(snapshots))
        self.paper_positions.extend(deepcopy(positions))
        self.paper_orders.extend(deepcopy(orders))
        self.paper_fills.extend(deepcopy(fills))
        self.paper_ledger_entries.extend(deepcopy(ledger_entries))
        self.paper_reconciliations.append(deepcopy(reconciliation))
        self.paper_accounts[account_id].update(deepcopy(account_update), updated_at_utc=utcnow())

    def save_paper_reconciliation(
        self, owner_id: str, account_id: str, reconciliation: dict[str, Any]
    ) -> dict[str, Any]:
        if self.get_paper_account(owner_id, account_id) is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        reconciliation = {"account_id": account_id, **reconciliation}
        self.paper_reconciliations.append(deepcopy(reconciliation))
        self.paper_accounts[account_id].update(
            status="active" if reconciliation["status"] == "passed" else "blocked",
            updated_at_utc=utcnow(),
        )
        return deepcopy(reconciliation)

    def get_portfolio(self, owner_id: str, portfolio_id: str) -> dict[str, Any] | None:
        row = self.portfolios.get(portfolio_id)
        return deepcopy(row) if row and row["owner_id"] == owner_id else None

    def list_portfolios(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [deepcopy(v) for v in self.portfolios.values() if v["owner_id"] == owner_id]
        rows.sort(key=lambda item: item["updated_at_utc"], reverse=True)
        return rows[offset : offset + limit], len(rows)

    def create_portfolio_version(
        self, owner_id: str, portfolio_id: str, version: PortfolioVersion
    ) -> dict[str, Any]:
        portfolio = self.get_portfolio(owner_id, portfolio_id)
        if portfolio is None or version.portfolio_id != portfolio_id:
            raise KeyError(portfolio_id)
        previous = [
            v for v in self.portfolio_versions.values() if v["portfolio_id"] == portfolio_id
        ]
        if version.version_number != len(previous) + 1:
            raise ValueError("PORTFOLIO_VERSION_NUMBER_CONFLICT")
        config_hash = portfolio_version_config_hash(version)
        if any(v["config_sha256"] == config_hash for v in previous):
            raise ValueError("PORTFOLIO_VERSION_HASH_CONFLICT")
        now = utcnow()
        row = {
            "portfolio_version_id": version.portfolio_version_id,
            "portfolio_id": portfolio_id,
            "version_number": version.version_number,
            "mode": version.mode.value,
            "allocator": version.allocator.model_dump(),
            "risk_config": version.risk_config.model_dump(),
            "execution_rule_version": version.execution_rule_version,
            "fee_version": version.fee_version,
            "config_sha256": config_hash,
            "created_at_utc": now,
        }
        self.portfolio_versions[version.portfolio_version_id] = row
        self.portfolio_members.extend(
            {
                "portfolio_version_id": version.portfolio_version_id,
                **member.model_dump(),
            }
            for member in version.members
        )
        stored_portfolio = self.portfolios[portfolio_id]
        stored_portfolio["current_version_id"] = version.portfolio_version_id
        stored_portfolio["updated_at_utc"] = now
        return deepcopy(row)

    def get_portfolio_version(
        self, owner_id: str, portfolio_version_id: str
    ) -> dict[str, Any] | None:
        row = self.portfolio_versions.get(portfolio_version_id)
        if row is None or self.get_portfolio(owner_id, row["portfolio_id"]) is None:
            return None
        result = deepcopy(row)
        result["members"] = [
            deepcopy(member)
            for member in self.portfolio_members
            if member["portfolio_version_id"] == portfolio_version_id
        ]
        return result

    def submit_task(
        self, owner_id: str, task_type: str, idempotency_key: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        digest = canonical_hash(payload)
        existing = next(
            (
                v
                for v in self.tasks.values()
                if v["owner_id"] == owner_id
                and v["task_type"] == task_type
                and v["idempotency_key"] == idempotency_key
            ),
            None,
        )
        if existing:
            if existing["payload_sha256"] != digest:
                raise ValueError("IDEMPOTENCY_CONFLICT")
            return deepcopy(existing), False
        now = utcnow()
        task_id = str(uuid7())
        row = {
            "task_id": task_id,
            "owner_id": owner_id,
            "task_type": task_type,
            "idempotency_key": idempotency_key,
            "payload_sha256": digest,
            "request_payload": deepcopy(payload),
            "status": "queued",
            "phase": "queued",
            "progress": 0,
            "cancel_requested": False,
            "lease_owner": None,
            "lease_expires_at_utc": None,
            "heartbeat_at_utc": None,
            "attempts": 0,
            "experiment_id": None,
            "error": None,
            "created_at_utc": now,
            "updated_at_utc": now,
            "completed_at_utc": None,
        }
        self.tasks[task_id] = row
        self.add_event(task_id, "task.queued", {"phase": "queued", "progress": 0})
        return deepcopy(row), True

    def add_event(self, task_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._event_id += 1
            row = {
                "event_id": self._event_id,
                "task_id": task_id,
                "event_type": event_type,
                "payload": deepcopy(payload),
                "created_at_utc": utcnow(),
            }
            self.events.append(row)
            return deepcopy(row)

    def list_events(self, task_id: str, after: int, limit: int = 500) -> list[dict[str, Any]]:
        return [
            deepcopy(v) for v in self.events if v["task_id"] == task_id and v["event_id"] > after
        ][:limit]

    def get_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        row = self.tasks.get(task_id)
        return deepcopy(row) if row and row["owner_id"] == owner_id else None

    def list_tasks(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [deepcopy(v) for v in self.tasks.values() if v["owner_id"] == owner_id]
        rows.sort(key=lambda item: item["created_at_utc"], reverse=True)
        return rows[offset : offset + limit], len(rows)

    def cancel_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        row = self.tasks.get(task_id)
        if row is None or row["owner_id"] != owner_id:
            return None
        if row["status"] in TERMINAL_TASK_STATES:
            raise ValueError("TASK_TERMINAL")
        row["cancel_requested"] = True
        if row["status"] == "queued":
            row.update(status="cancelled", phase="cancelled", completed_at_utc=utcnow())
            self.add_event(
                task_id, "task.cancelled", {"phase": "cancelled", "progress": row["progress"]}
            )
        else:
            row.update(status="cancelling", phase="cancelling")
            self.add_event(
                task_id, "task.cancelling", {"phase": "cancelling", "progress": row["progress"]}
            )
        row["updated_at_utc"] = utcnow()
        return deepcopy(row)

    def claim_task(self, worker_id: str, lease_seconds: int) -> dict[str, Any] | None:
        now = utcnow()
        candidates = [
            value
            for value in self.tasks.values()
            if value["status"] == "queued"
            or (
                value["status"] in {"claimed", "running"}
                and value["lease_expires_at_utc"] is not None
                and value["lease_expires_at_utc"] < now
            )
        ]
        if not candidates:
            return None
        row = min(candidates, key=lambda item: item["created_at_utc"])
        row.update(
            status="claimed",
            phase="claimed",
            lease_owner=worker_id,
            lease_expires_at_utc=now + timedelta(seconds=lease_seconds),
            heartbeat_at_utc=now,
            attempts=row["attempts"] + 1,
            updated_at_utc=now,
        )
        self.add_event(
            row["task_id"], "task.claimed", {"phase": "claimed", "progress": row["progress"]}
        )
        return deepcopy(row)

    def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        phase: str | None = None,
        progress: int | None = None,
        error: dict[str, Any] | None = None,
        experiment_id: str | None = None,
    ) -> dict[str, Any]:
        row = self.tasks[task_id]
        if status is not None:
            row["status"] = status
        if phase is not None:
            row["phase"] = phase
        if progress is not None:
            row["progress"] = progress
        if error is not None:
            row["error"] = deepcopy(error)
        if experiment_id is not None:
            row["experiment_id"] = experiment_id
        row["updated_at_utc"] = utcnow()
        if row["status"] in TERMINAL_TASK_STATES:
            row["completed_at_utc"] = utcnow()
        return deepcopy(row)

    def heartbeat_task(self, task_id: str, worker_id: str, lease_seconds: int) -> bool:
        row = self.tasks.get(task_id)
        if row is None or row["lease_owner"] != worker_id or row["status"] in TERMINAL_TASK_STATES:
            return False
        now = utcnow()
        row["heartbeat_at_utc"] = now
        row["lease_expires_at_utc"] = now + timedelta(seconds=lease_seconds)
        row["updated_at_utc"] = now
        return True

    def requeue_task(self, task_id: str, error: dict[str, Any]) -> None:
        row = self.tasks[task_id]
        row.update(
            status="queued",
            phase="queued",
            error=deepcopy(error),
            lease_owner=None,
            lease_expires_at_utc=None,
            heartbeat_at_utc=None,
            updated_at_utc=utcnow(),
        )
        self.add_event(
            task_id,
            "task.retrying",
            {
                "phase": "queued",
                "progress": row["progress"],
                "error": error,
                "attempt": row["attempts"],
            },
        )

    def save_experiment(
        self,
        task_id: str,
        strategy_version_id: str,
        data_snapshot_id: str,
        benchmark_id: str,
        result: dict[str, Any],
        relative_path: str,
        presentation_manifest: dict[str, Any],
        artifacts: list[dict[str, Any]],
        provenance: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        provenance = provenance or {}
        row = {
            "experiment_id": result["experiment_id"],
            "task_id": task_id,
            "strategy_version_id": strategy_version_id,
            "data_snapshot_id": data_snapshot_id,
            "benchmark_instrument_id": benchmark_id,
            "deterministic_result_hash": result["deterministic_result_hash"],
            "metrics": deepcopy(result["metrics"]),
            "artifact_relative_path": relative_path,
            "presentation_manifest": deepcopy(presentation_manifest),
            "status": "completed",
            "engine_version": provenance.get("engine_version", "unknown"),
            "producer_git_sha": provenance.get("producer_git_sha", "unknown"),
            "producer_code_hash": provenance.get("producer_code_hash", "unknown"),
            "environment_lock_sha256": provenance.get("environment_lock_sha256", "unknown"),
            "created_at_utc": utcnow(),
        }
        self.experiments[row["experiment_id"]] = row
        self.artifacts.extend(deepcopy(artifacts))
        self.update_task(
            task_id,
            status="completed",
            phase="completed",
            progress=100,
            experiment_id=row["experiment_id"],
        )
        self.add_event(
            task_id,
            "task.completed",
            {"phase": "completed", "progress": 100, "experiment_id": row["experiment_id"]},
        )
        return deepcopy(row)

    def list_experiments(
        self,
        owner_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
        data_snapshot_id: str | None = None,
        strategy_version_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        task_ids = {v["task_id"] for v in self.tasks.values() if v["owner_id"] == owner_id}
        rows = [deepcopy(v) for v in self.experiments.values() if v["task_id"] in task_ids]
        if data_snapshot_id is not None:
            rows = [v for v in rows if v["data_snapshot_id"] == data_snapshot_id]
        if strategy_version_id is not None:
            rows = [v for v in rows if v["strategy_version_id"] == strategy_version_id]
        rows.sort(key=lambda item: item["created_at_utc"], reverse=True)
        return rows[offset : offset + limit], len(rows)

    def get_experiment(self, owner_id: str, experiment_id: str) -> dict[str, Any] | None:
        row = self.experiments.get(experiment_id)
        if row is None:
            return None
        task = self.tasks[row["task_id"]]
        return deepcopy(row) if task["owner_id"] == owner_id else None

    def record_experiment_replay(self, replay: dict[str, Any]) -> dict[str, Any]:
        row = {
            "replay_id": replay["replay_id"],
            "experiment_id": replay["experiment_id"],
            "task_id": replay["task_id"],
            "engine_version": replay["engine_version"],
            "producer_git_sha": replay["producer_git_sha"],
            "producer_code_hash": replay["producer_code_hash"],
            "expected_hash": replay["expected_hash"],
            "replay_hash": replay["replay_hash"],
            "hash_matched": replay["hash_matched"],
            "ran_at_utc": replay["ran_at_utc"],
            "details": deepcopy(replay.get("details", {})),
        }
        self.replays.append(row)
        return deepcopy(row)

    def list_experiment_replays(self, experiment_id: str) -> list[dict[str, Any]]:
        return [deepcopy(v) for v in self.replays if v["experiment_id"] == experiment_id][::-1]

    def save_evaluation(
        self,
        task_id: str,
        result: StrategyEvaluationResult,
        runs: list[dict[str, Any]],
        artifact_relative_path: str,
    ) -> dict[str, Any]:
        existing = self.evaluations.get(result.evaluation_id)
        row = {
            "evaluation_id": result.evaluation_id,
            "task_id": task_id,
            "strategy_version_id": result.strategy_version_id,
            "policy_version": result.policy_version,
            "calculator_version": result.calculator_version,
            "input_sha256": result.input_sha256,
            "input_manifest": deepcopy(result.input_manifest),
            "metrics": deepcopy(result.metrics),
            "gates": deepcopy(result.gates),
            "score": result.score,
            "score_components": deepcopy(result.score_components),
            "verdict": result.verdict,
            "status": result.status,
            "artifact_relative_path": artifact_relative_path,
            "created_at_utc": utcnow(),
        }
        if existing is not None:
            if existing["input_sha256"] != result.input_sha256:
                raise ValueError("EVALUATION_HASH_CONFLICT")
            return deepcopy(existing)
        self.evaluations[result.evaluation_id] = row
        self.evaluation_runs.extend(
            {"evaluation_id": result.evaluation_id, **deepcopy(run)} for run in runs
        )
        lifecycle = self.lifecycle.get(result.strategy_version_id)
        if lifecycle is not None:
            lifecycle["latest_evaluation_id"] = result.evaluation_id
            lifecycle["updated_at_utc"] = row["created_at_utc"]
        self.update_task(task_id, status="completed", phase="completed", progress=100)
        self.add_event(
            task_id,
            "task.completed",
            {
                "phase": "completed",
                "progress": 100,
                "evaluation_id": result.evaluation_id,
                "verdict": result.verdict,
            },
        )
        return deepcopy(row)

    def get_evaluation(self, owner_id: str, evaluation_id: str) -> dict[str, Any] | None:
        row = self.evaluations.get(evaluation_id)
        if row is None:
            return None
        task = self.tasks.get(row["task_id"])
        if task is None or task["owner_id"] != owner_id:
            return None
        result = deepcopy(row)
        result["runs"] = [
            deepcopy(run) for run in self.evaluation_runs if run["evaluation_id"] == evaluation_id
        ]
        return result

    def list_evaluations(self, owner_id: str, strategy_version_id: str) -> list[dict[str, Any]]:
        if self.get_strategy_version(owner_id, strategy_version_id) is None:
            return []
        rows = [deepcopy(row) for row in self.evaluations.values() if row["strategy_version_id"] == strategy_version_id]
        for row in rows:
            row["runs"] = [deepcopy(run) for run in self.evaluation_runs if run["evaluation_id"] == row["evaluation_id"]]
        rows.sort(key=lambda item: item["created_at_utc"], reverse=True)
        return rows

    def create_portfolio_run(
        self, owner_id: str, portfolio_id: str, run_id: str, task_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        portfolio = self.get_portfolio(owner_id, portfolio_id)
        if portfolio is None:
            raise KeyError("PORTFOLIO_NOT_FOUND")
        version_id = payload["portfolio_version_id"]
        version = self.get_portfolio_version(owner_id, version_id)
        if version is None or version["portfolio_id"] != portfolio_id:
            raise KeyError("PORTFOLIO_VERSION_NOT_FOUND")
        now = utcnow()
        row = {
            "portfolio_run_id": run_id,
            "portfolio_id": portfolio_id,
            "portfolio_version_id": version_id,
            "task_id": task_id,
            "data_snapshot_id": payload["data_snapshot_id"],
            "mode": payload["mode"],
            "start_date": payload["start_date"],
            "end_date": payload["end_date"],
            "random_seed": payload.get("random_seed", 42),
            "status": "queued",
            "risk_decision": "pending",
            "block_reason": None,
            "input_sha256": canonical_hash(payload),
            "output_sha256": None,
            "account_reconciled": payload["mode"] == "shadow",
            "paper_account_id": payload.get("paper_account_id"),
            "paper_account": {"status": "not_applicable"} if payload["mode"] == "shadow" else {"status": "pending"},
            "created_at_utc": now,
            "updated_at_utc": now,
        }
        self.portfolio_runs[run_id] = row
        return deepcopy(row)

    def get_portfolio_run(self, owner_id: str, portfolio_id: str, run_id: str) -> dict[str, Any] | None:
        row = self.portfolio_runs.get(run_id)
        if row is None:
            return None
        portfolio = self.get_portfolio(owner_id, row["portfolio_id"])
        return deepcopy(row) if portfolio and portfolio_id == row["portfolio_id"] else None

    def list_portfolio_runs(self, owner_id: str, portfolio_id: str, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        if self.get_portfolio(owner_id, portfolio_id) is None:
            return [], 0
        rows = [deepcopy(row) for row in self.portfolio_runs.values() if row["portfolio_id"] == portfolio_id]
        rows.sort(key=lambda item: item["created_at_utc"], reverse=True)
        return rows[offset:offset + limit], len(rows)

    def save_portfolio_run(
        self, owner_id: str, portfolio_id: str, run_id: str, *, status: str,
        risk_decision: str, block_reason: str | None, output_sha256: str | None,
        account_reconciled: bool, paper_account: dict[str, Any], allocations: list[dict[str, Any]],
        risk_events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        row = self.get_portfolio_run(owner_id, portfolio_id, run_id)
        if row is None:
            raise KeyError("PORTFOLIO_RUN_NOT_FOUND")
        row.update(status=status, risk_decision=risk_decision, block_reason=block_reason,
                   output_sha256=output_sha256, account_reconciled=account_reconciled,
                   paper_account=deepcopy(paper_account), updated_at_utc=utcnow())
        self.portfolio_runs[run_id] = row
        self.portfolio_allocations = [item for item in self.portfolio_allocations if item["portfolio_run_id"] != run_id]
        self.portfolio_risk_events = [item for item in self.portfolio_risk_events if item["portfolio_run_id"] != run_id]
        self.portfolio_allocations.extend({"portfolio_run_id": run_id, **deepcopy(item)} for item in allocations)
        self.portfolio_risk_events.extend({"portfolio_run_id": run_id, **deepcopy(item)} for item in risk_events)
        result = deepcopy(row)
        result["allocations"] = [deepcopy(item) for item in self.portfolio_allocations if item["portfolio_run_id"] == run_id]
        result["risk_events"] = [deepcopy(item) for item in self.portfolio_risk_events if item["portfolio_run_id"] == run_id]
        return result

    def get_portfolio_run_details(self, owner_id: str, portfolio_id: str, run_id: str) -> dict[str, Any] | None:
        row = self.get_portfolio_run(owner_id, portfolio_id, run_id)
        if row is None:
            return None
        row["allocations"] = [deepcopy(item) for item in self.portfolio_allocations if item["portfolio_run_id"] == run_id]
        row["risk_events"] = [deepcopy(item) for item in self.portfolio_risk_events if item["portfolio_run_id"] == run_id]
        return row

    def record_archive_attempt(
        self, experiment_id: str, target: str, status: str, details: dict[str, Any]
    ) -> dict[str, Any]:
        row = {
            "archive_attempt_id": str(uuid7()),
            "experiment_id": experiment_id,
            "target": target,
            "status": status,
            "details": deepcopy(details),
            "created_at_utc": utcnow(),
        }
        self.archive_attempts.append(row)
        return deepcopy(row)

    def list_archive_attempts(self, experiment_id: str) -> list[dict[str, Any]]:
        return [deepcopy(v) for v in self.archive_attempts if v["experiment_id"] == experiment_id][
            ::-1
        ]

    def latest_archive_attempt(self, experiment_id: str) -> dict[str, Any] | None:
        attempts = [v for v in self.archive_attempts if v["experiment_id"] == experiment_id]
        if not attempts:
            return None
        return deepcopy(max(attempts, key=lambda item: item["created_at_utc"]))

    def register_snapshot(self, row: dict[str, Any]) -> None:
        self.snapshots[row["data_snapshot_id"]] = deepcopy(row)

    def list_versions(self) -> list[dict[str, Any]]:
        return []

    def list_snapshots(self) -> list[dict[str, Any]]:
        return [deepcopy(v) for v in self.snapshots.values()]

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        row = self.snapshots.get(snapshot_id)
        return deepcopy(row) if row else None

    def snapshot_instruments(self, snapshot_id: str) -> list[dict[str, Any]]:
        return []


class SqlControlRepository(InMemoryControlRepository):  # pragma: no cover
    """PostgreSQL implementation. Method shapes intentionally match the test repository."""

    def __init__(self, database_url: str) -> None:
        super().__init__()
        self.engine: Engine = create_engine(
            normalize_database_url(database_url), pool_pre_ping=True
        )

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def get_or_create_paper_account(self, owner_id: str) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = connection.execute(
                text("SELECT * FROM paper_accounts WHERE owner_id=:owner"), {"owner": owner_id}
            ).mappings().one_or_none()
            if row is None:
                now = utcnow()
                account_id = str(uuid7())
                row = connection.execute(
                    text(
                        "INSERT INTO paper_accounts(account_id,owner_id,status,initial_cash,cash,available_cash,created_at_utc,updated_at_utc) "
                        "VALUES(:id,:owner,'active',200000.0000,200000.0000,200000.0000,:now,:now) RETURNING *"
                    ), {"id": account_id, "owner": owner_id, "now": now}
                ).mappings().one()
                connection.execute(
                    text(
                        "INSERT INTO paper_run_schedules(account_id,enabled,run_time,timezone,updated_at_utc) "
                        "VALUES(:account,false,'16:30','Asia/Shanghai',:now)"
                    ), {"account": account_id, "now": now}
                )
            return dict(row)

    def get_paper_account(self, owner_id: str, account_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text("SELECT * FROM paper_accounts WHERE account_id=:id AND owner_id=:owner"),
                {"id": account_id, "owner": owner_id},
            ).mappings().one_or_none()
        return dict(row) if row else None

    def paper_account_for_portfolio(
        self, owner_id: str, portfolio_id: str
    ) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT * FROM paper_accounts WHERE owner_id=:owner AND portfolio_id=:portfolio "
                    "AND status IN ('active','blocked')"
                ),
                {"owner": owner_id, "portfolio": portfolio_id},
            ).mappings().one_or_none()
        return dict(row) if row else None

    def bind_paper_account(self, owner_id: str, account_id: str, portfolio_id: str) -> dict[str, Any]:
        if self.get_paper_account(owner_id, account_id) is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        with self.engine.begin() as connection:
            existing = connection.execute(
                text(
                    "SELECT account_id FROM paper_accounts WHERE owner_id=:owner AND status='active' "
                    "AND portfolio_id=:portfolio AND account_id<>:account"
                ), {"owner": owner_id, "portfolio": portfolio_id, "account": account_id}
            ).first()
            if existing:
                raise ValueError("PAPER_PORTFOLIO_ALREADY_BOUND")
            row = connection.execute(
                text("UPDATE paper_accounts SET portfolio_id=:portfolio,updated_at_utc=:now WHERE account_id=:account RETURNING *"),
                {"portfolio": portfolio_id, "account": account_id, "now": utcnow()},
            ).mappings().one()
        return dict(row)

    def list_paper_facts(self, owner_id: str, account_id: str, fact: str) -> list[dict[str, Any]]:
        if self.get_paper_account(owner_id, account_id) is None:
            return []
        tables = {
            "account_snapshots": "paper_account_snapshots",
            "positions": "paper_positions",
            "orders": "paper_orders",
            "fills": "paper_fills",
            "ledger_entries": "paper_ledger_entries",
            "reconciliations": "paper_reconciliations",
        }
        table = tables.get(fact)
        if table is None:
            raise ValueError("PAPER_FACT_NOT_SUPPORTED")
        with self.engine.connect() as connection:
            rows = connection.execute(
                text(f"SELECT * FROM {table} WHERE account_id=:account ORDER BY trade_date DESC"),
                {"account": account_id},
            ).mappings()
            return [dict(row) for row in rows]

    def get_paper_schedule(self, owner_id: str, account_id: str) -> dict[str, Any] | None:
        if self.get_paper_account(owner_id, account_id) is None:
            return None
        with self.engine.connect() as connection:
            row = connection.execute(
                text("SELECT * FROM paper_run_schedules WHERE account_id=:account"), {"account": account_id}
            ).mappings().one_or_none()
        return dict(row) if row else None

    def update_paper_schedule(self, owner_id: str, account_id: str, values: dict[str, Any]) -> dict[str, Any]:
        if self.get_paper_account(owner_id, account_id) is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        with self.engine.begin() as connection:
            row = connection.execute(
                text(
                    "UPDATE paper_run_schedules SET enabled=:enabled,run_time=:run_time,timezone=:timezone,updated_at_utc=:now "
                    "WHERE account_id=:account RETURNING *"
                ), {**values, "account": account_id, "now": utcnow()}
            ).mappings().one()
        return dict(row)

    def save_paper_facts(
        self, owner_id: str, account_id: str, *, account_update: dict[str, Any],
        snapshots: list[dict[str, Any]], positions: list[dict[str, Any]], orders: list[dict[str, Any]],
        fills: list[dict[str, Any]], ledger_entries: list[dict[str, Any]], reconciliation: dict[str, Any],
    ) -> None:
        if self.get_paper_account(owner_id, account_id) is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        with self.engine.begin() as connection:
            duplicate = connection.execute(
                text("SELECT 1 FROM paper_reconciliations WHERE account_id=:account AND trade_date=:date"),
                {"account": account_id, "date": reconciliation["trade_date"]},
            ).first()
            if duplicate:
                raise ValueError("PAPER_DAY_ALREADY_RECONCILED")
            for row in snapshots:
                connection.execute(text("INSERT INTO paper_account_snapshots(account_id,trade_date,cash,market_value,total_equity,available_cash,input_sha256,output_sha256,created_at_utc) VALUES(:account,:date,:cash,:market,:equity,:available,:input,:output,:now)"), {**row, "account": account_id, "now": utcnow()})
            for row in positions:
                connection.execute(text("INSERT INTO paper_positions(account_id,trade_date,instrument_id,total_quantity,sellable_quantity,acquired_today,market_price,market_value) VALUES(:account,:date,:instrument_id,:total_quantity,:sellable_quantity,:acquired_today,:market_price,:market_value)"), {**row, "account": account_id})
            for row in orders:
                connection.execute(text("INSERT INTO paper_orders(order_id,account_id,portfolio_run_id,instrument_id,side,quantity,filled_quantity,trade_date,status,terminal_code) VALUES(:order_id,:account,:portfolio_run_id,:instrument_id,:side,:quantity,:filled_quantity,:trade_date,:status,:terminal_code)"), {**row, "account": account_id})
            for row in fills:
                connection.execute(text("INSERT INTO paper_fills(fill_id,order_id,account_id,portfolio_run_id,instrument_id,side,quantity,price,notional,commission,stamp_tax,transfer_fee,trade_date) VALUES(:fill_id,:order_id,:account,:portfolio_run_id,:instrument_id,:side,:quantity,:price,:notional,:commission,:stamp_tax,:transfer_fee,:trade_date)"), {**row, "account": account_id})
            for row in ledger_entries:
                connection.execute(text("INSERT INTO paper_ledger_entries(entry_id,account_id,portfolio_run_id,trade_date,instrument_id,code,cash_delta,quantity_delta) VALUES(:entry_id,:account,:portfolio_run_id,:trade_date,:instrument_id,:code,:cash_delta,:quantity_delta)"), {**row, "account": account_id})
            connection.execute(text("INSERT INTO paper_reconciliations(reconciliation_id,account_id,portfolio_run_id,trade_date,status,expected_cash,actual_cash,cash_difference,position_difference_count,details,result_sha256,created_at_utc) VALUES(:reconciliation_id,:account,:portfolio_run_id,:trade_date,:status,:expected_cash,:actual_cash,:cash_difference,:position_difference_count,CAST(:details AS json),:result_sha256,:now)"), {**reconciliation, "account": account_id, "details": json.dumps(reconciliation.get("details", {})), "now": utcnow()})
            connection.execute(text("UPDATE paper_accounts SET portfolio_id=COALESCE(portfolio_id,:portfolio_id),status=:status,cash=:cash,available_cash=:available_cash,current_trade_date=:current_trade_date,updated_at_utc=:now WHERE account_id=:account"), {**account_update, "account": account_id, "now": utcnow()})

    def save_paper_reconciliation(
        self, owner_id: str, account_id: str, reconciliation: dict[str, Any]
    ) -> dict[str, Any]:
        if self.get_paper_account(owner_id, account_id) is None:
            raise KeyError("PAPER_ACCOUNT_NOT_FOUND")
        with self.engine.begin() as connection:
            row = connection.execute(
                text(
                    "INSERT INTO paper_reconciliations(reconciliation_id,account_id,portfolio_run_id,trade_date,status,expected_cash,actual_cash,cash_difference,position_difference_count,details,result_sha256,created_at_utc) "
                    "VALUES(:reconciliation_id,:account,:portfolio_run_id,:trade_date,:status,:expected_cash,:actual_cash,:cash_difference,:position_difference_count,CAST(:details AS json),:result_sha256,:now) RETURNING *"
                ),
                {**reconciliation, "account": account_id, "details": json.dumps(reconciliation.get("details", {})), "now": utcnow()},
            ).mappings().one()
            connection.execute(
                text(
                    "UPDATE paper_accounts SET status=:status,updated_at_utc=:now WHERE account_id=:account"
                ),
                {
                    "status": "active" if reconciliation["status"] == "passed" else "blocked",
                    "account": account_id,
                    "now": utcnow(),
                },
            )
        return dict(row)

    def bootstrap_admin(self, username: str, password_hash: str) -> str:
        user_id = str(uuid7())
        with self.engine.begin() as connection:
            if connection.execute(text("SELECT 1 FROM app_users LIMIT 1")).first():
                raise ValueError("Administrator is already initialized.")
            connection.execute(
                text(
                    "INSERT INTO app_users(user_id,username,password_hash,enabled,created_at_utc) "
                    "VALUES(:id,:name,:password,true,:now)"
                ),
                {"id": user_id, "name": username, "password": password_hash, "now": utcnow()},
            )
        return user_id

    def admin_setup(self) -> bool:
        with self.engine.connect() as connection:
            return connection.execute(text("SELECT 1 FROM app_users LIMIT 1")).first() is not None

    def record_worker_heartbeat(
        self, worker_id: str, version: str, details: dict[str, Any]
    ) -> None:
        now = utcnow()
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO worker_heartbeats(worker_id,version,started_at_utc,heartbeat_at_utc,details) "
                    "VALUES(:id,:version,:now,:now,CAST(:details AS json)) "
                    "ON CONFLICT(worker_id) DO UPDATE SET version=EXCLUDED.version,"
                    "heartbeat_at_utc=EXCLUDED.heartbeat_at_utc,details=EXCLUDED.details"
                ),
                {"id": worker_id, "version": version, "now": now, "details": json.dumps(details)},
            )

    def worker_health(self, max_age_seconds: int) -> dict[str, Any] | None:
        threshold = utcnow() - timedelta(seconds=max_age_seconds)
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT * FROM worker_heartbeats WHERE heartbeat_at_utc>=:threshold "
                        "ORDER BY heartbeat_at_utc DESC LIMIT 1"
                    ),
                    {"threshold": threshold},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def user_by_name(self, username: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT user_id,username,password_hash,enabled,created_at_utc FROM app_users "
                        "WHERE username=:name"
                    ),
                    {"name": username},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def create_session(
        self, user_id: str, hashed_token: str, csrf_token: str, expires_at: datetime
    ) -> str:
        session_id = str(uuid7())
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO user_sessions(session_id,user_id,token_hash,csrf_token,expires_at_utc,last_seen_at_utc) "
                    "VALUES(:id,:user,:token,:csrf,:expires,:now)"
                ),
                {
                    "id": session_id,
                    "user": user_id,
                    "token": hashed_token,
                    "csrf": csrf_token,
                    "expires": expires_at,
                    "now": utcnow(),
                },
            )
        return session_id

    def session_by_token(self, token: str) -> dict[str, Any] | None:
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT s.session_id,s.user_id,s.csrf_token,s.expires_at_utc,u.username,u.enabled "
                        "FROM user_sessions s JOIN app_users u ON u.user_id=s.user_id "
                        "WHERE s.token_hash=:token AND s.expires_at_utc>:now AND u.enabled=true"
                    ),
                    {"token": token_hash(token), "now": utcnow()},
                )
                .mappings()
                .one_or_none()
            )
            if row:
                connection.execute(
                    text("UPDATE user_sessions SET last_seen_at_utc=:now WHERE session_id=:id"),
                    {"now": utcnow(), "id": row["session_id"]},
                )
        return dict(row) if row else None

    def delete_session(self, token: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                text("DELETE FROM user_sessions WHERE token_hash=:token"),
                {"token": token_hash(token)},
            )

    # Strategy/task methods use compact SQL and return mapping-compatible dictionaries.
    def create_strategy(self, owner_id: str, name: str, description: str) -> dict[str, Any]:
        now, strategy_id = utcnow(), str(uuid7())
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "INSERT INTO strategies(strategy_id,owner_id,name,description,archived,created_at_utc,updated_at_utc) "
                        "VALUES(:id,:owner,:name,:description,false,:now,:now) RETURNING *"
                    ),
                    {
                        "id": strategy_id,
                        "owner": owner_id,
                        "name": name,
                        "description": description,
                        "now": now,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def list_strategies(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        with self.engine.connect() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT * FROM strategies WHERE owner_id=:owner ORDER BY updated_at_utc DESC "
                        "LIMIT :limit OFFSET :offset"
                    ),
                    {"owner": owner_id, "limit": limit, "offset": offset},
                ).mappings()
            ]
            total = connection.execute(
                text("SELECT COUNT(*) FROM strategies WHERE owner_id=:owner"), {"owner": owner_id}
            ).scalar_one()
        return rows, int(total)

    def get_strategy(self, owner_id: str, strategy_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text("SELECT * FROM strategies WHERE owner_id=:owner AND strategy_id=:id"),
                    {"owner": owner_id, "id": strategy_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def update_strategy(
        self, owner_id: str, strategy_id: str, description: str | None, archived: bool | None
    ) -> dict[str, Any] | None:
        current = self.get_strategy(owner_id, strategy_id)
        if current is None:
            return None
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "UPDATE strategies SET description=:description,archived=:archived,updated_at_utc=:now "
                        "WHERE owner_id=:owner AND strategy_id=:id RETURNING *"
                    ),
                    {
                        "description": current["description"]
                        if description is None
                        else description,
                        "archived": current["archived"] if archived is None else archived,
                        "now": utcnow(),
                        "owner": owner_id,
                        "id": strategy_id,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def create_strategy_version(
        self,
        owner_id: str,
        strategy_id: str,
        source: str,
        source_sha256: str,
        parameter_schema: dict[str, Any],
        defaults: dict[str, Any],
        parent_strategy_version_id: str | None = None,
        lineage_kind: str = "manual",
        lineage_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if self.get_strategy(owner_id, strategy_id) is None:
            raise KeyError(strategy_id)
        if parent_strategy_version_id is not None:
            parent = self.get_strategy_version(owner_id, parent_strategy_version_id)
            if parent is None:
                raise KeyError(parent_strategy_version_id)
            if parent["strategy_id"] != strategy_id:
                raise ValueError("STRATEGY_LINEAGE_PARENT_MISMATCH")
        with self.engine.begin() as connection:
            duplicate = (
                connection.execute(
                    text(
                        "SELECT * FROM strategy_versions WHERE strategy_id=:id AND source_sha256=:hash"
                    ),
                    {"id": strategy_id, "hash": source_sha256},
                )
                .mappings()
                .one_or_none()
            )
            if duplicate:
                return dict(duplicate)
            number = connection.execute(
                text(
                    "SELECT COALESCE(MAX(version_number),0)+1 FROM strategy_versions WHERE strategy_id=:id"
                ),
                {"id": strategy_id},
            ).scalar_one()
            version_id = str(uuid7())
            row = (
                connection.execute(
                    text(
                        "INSERT INTO strategy_versions(strategy_version_id,strategy_id,version_number,source,source_sha256,"
                        "parameter_schema,default_parameters,execution_mode,parent_strategy_version_id,lineage_kind,"
                        "lineage_metadata,created_at_utc) VALUES(:vid,:sid,:number,:source,:hash,"
                        "CAST(:schema AS json),CAST(:defaults AS json),'controlled',:parent,:lineage_kind,"
                        "CAST(:lineage_metadata AS json),:now) RETURNING *"
                    ),
                    {
                        "vid": version_id,
                        "sid": strategy_id,
                        "number": number,
                        "source": source,
                        "hash": source_sha256,
                        "schema": json.dumps(parameter_schema),
                        "defaults": json.dumps(defaults),
                        "parent": parent_strategy_version_id,
                        "lineage_kind": lineage_kind,
                        "lineage_metadata": json.dumps(lineage_metadata or {}),
                        "now": utcnow(),
                    },
                )
                .mappings()
                .one()
            )
            connection.execute(
                text(
                    "INSERT INTO strategy_lifecycle_current(strategy_version_id,status,state_revision,"
                    "reason,updated_at_utc) VALUES(:version,'RESEARCH',0,'',:now)"
                ),
                {"version": version_id, "now": utcnow()},
            )
            connection.execute(
                text(
                    "UPDATE strategies SET current_version_id=:vid,updated_at_utc=:now WHERE strategy_id=:sid"
                ),
                {"vid": version_id, "now": utcnow(), "sid": strategy_id},
            )
        return dict(row)

    def get_strategy_version(self, owner_id: str, version_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT v.* FROM strategy_versions v JOIN strategies s ON s.strategy_id=v.strategy_id "
                        "WHERE v.strategy_version_id=:id AND s.owner_id=:owner"
                    ),
                    {"id": version_id, "owner": owner_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def list_strategy_versions(self, owner_id: str, strategy_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT v.* FROM strategy_versions v JOIN strategies s ON s.strategy_id=v.strategy_id "
                    "WHERE s.owner_id=:owner AND v.strategy_id=:strategy ORDER BY v.version_number DESC"
                ),
                {"owner": owner_id, "strategy": strategy_id},
            ).mappings()
            return [dict(row) for row in rows]

    def get_strategy_lifecycle(
        self, owner_id: str, strategy_version_id: str
    ) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT l.* FROM strategy_lifecycle_current l "
                        "JOIN strategy_versions v ON v.strategy_version_id=l.strategy_version_id "
                        "JOIN strategies s ON s.strategy_id=v.strategy_id "
                        "WHERE l.strategy_version_id=:version AND s.owner_id=:owner"
                    ),
                    {"version": strategy_version_id, "owner": owner_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def list_strategy_lifecycle_events(
        self, owner_id: str, strategy_version_id: str
    ) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT e.* FROM strategy_lifecycle_events e "
                    "JOIN strategy_versions v ON v.strategy_version_id=e.strategy_version_id "
                    "JOIN strategies s ON s.strategy_id=v.strategy_id "
                    "WHERE e.strategy_version_id=:version AND s.owner_id=:owner "
                    "ORDER BY e.state_revision"
                ),
                {"version": strategy_version_id, "owner": owner_id},
            ).mappings()
            return [dict(row) for row in rows]

    def list_strategy_lifecycle_events_for_strategy(
        self, owner_id: str, strategy_id: str
    ) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT e.* FROM strategy_lifecycle_events e "
                    "JOIN strategy_versions v ON v.strategy_version_id=e.strategy_version_id "
                    "JOIN strategies s ON s.strategy_id=v.strategy_id "
                    "WHERE s.owner_id=:owner AND v.strategy_id=:strategy ORDER BY e.occurred_at_utc DESC"
                ),
                {"owner": owner_id, "strategy": strategy_id},
            ).mappings()
            return [dict(row) for row in rows]

    def transition_strategy_lifecycle(
        self,
        owner_id: str,
        strategy_version_id: str,
        command: LifecycleTransitionCommand,
        evidence: LifecycleTransitionEvidence | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT l.* FROM strategy_lifecycle_current l "
                        "JOIN strategy_versions v ON v.strategy_version_id=l.strategy_version_id "
                        "JOIN strategies s ON s.strategy_id=v.strategy_id "
                        "WHERE l.strategy_version_id=:version AND s.owner_id=:owner FOR UPDATE"
                    ),
                    {"version": strategy_version_id, "owner": owner_id},
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise KeyError(strategy_version_id)
            current = StrategyLifecycle.model_validate(dict(row))
            next_state, event = transition_lifecycle(
                current, command, evidence=evidence, event_id=str(uuid7())
            )
            next_row = next_state.model_dump()
            event_row = event.model_dump()
            connection.execute(
                text(
                    "UPDATE strategy_lifecycle_current SET status=:status,state_revision=:revision,"
                    "latest_evaluation_id=:evaluation,reason=:reason,updated_at_utc=:updated "
                    "WHERE strategy_version_id=:version"
                ),
                {
                    "status": next_row["status"].value,
                    "revision": next_row["state_revision"],
                    "evaluation": next_row["latest_evaluation_id"],
                    "reason": next_row["reason"],
                    "updated": next_row["updated_at_utc"],
                    "version": strategy_version_id,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO strategy_lifecycle_events(event_id,strategy_version_id,from_status,to_status,"
                    "state_revision,actor_type,actor_id,evaluation_id,portfolio_version_id,reason,occurred_at_utc) "
                    "VALUES(:event,:version,:from_status,:to_status,:revision,:actor_type,:actor_id,:evaluation,"
                    ":portfolio,:reason,:occurred)"
                ),
                {
                    "event": event_row["event_id"],
                    "version": strategy_version_id,
                    "from_status": event_row["from_status"].value,
                    "to_status": event_row["to_status"].value,
                    "revision": event_row["state_revision"],
                    "actor_type": event_row["actor_type"].value,
                    "actor_id": event_row["actor_id"],
                    "evaluation": event_row["evaluation_id"],
                    "portfolio": event_row["portfolio_version_id"],
                    "reason": event_row["reason"],
                    "occurred": event_row["occurred_at_utc"],
                },
            )
        return next_row, event_row

    def create_portfolio(self, owner_id: str, name: str, description: str = "") -> dict[str, Any]:
        now, portfolio_id = utcnow(), str(uuid7())
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "INSERT INTO portfolios(portfolio_id,owner_id,name,description,status,created_at_utc,updated_at_utc) "
                        "VALUES(:id,:owner,:name,:description,'draft',:now,:now) RETURNING *"
                    ),
                    {
                        "id": portfolio_id,
                        "owner": owner_id,
                        "name": name,
                        "description": description,
                        "now": now,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def get_portfolio(self, owner_id: str, portfolio_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text("SELECT * FROM portfolios WHERE portfolio_id=:id AND owner_id=:owner"),
                    {"id": portfolio_id, "owner": owner_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def list_portfolios(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        with self.engine.connect() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT * FROM portfolios WHERE owner_id=:owner ORDER BY updated_at_utc DESC "
                        "LIMIT :limit OFFSET :offset"
                    ),
                    {"owner": owner_id, "limit": limit, "offset": offset},
                ).mappings()
            ]
            total = connection.execute(
                text("SELECT COUNT(*) FROM portfolios WHERE owner_id=:owner"), {"owner": owner_id}
            ).scalar_one()
        return rows, int(total)

    def create_portfolio_version(
        self, owner_id: str, portfolio_id: str, version: PortfolioVersion
    ) -> dict[str, Any]:
        if (
            version.portfolio_id != portfolio_id
            or self.get_portfolio(owner_id, portfolio_id) is None
        ):
            raise KeyError(portfolio_id)
        config_hash = portfolio_version_config_hash(version)
        members = [member.model_dump() for member in version.members]
        member_ids = [member["strategy_version_id"] for member in members]
        with self.engine.begin() as connection:
            for member_id in member_ids:
                owner_exists = connection.execute(
                    text(
                        "SELECT 1 FROM strategy_versions v JOIN strategies s ON s.strategy_id=v.strategy_id "
                        "WHERE s.owner_id=:owner AND v.strategy_version_id=:version"
                    ),
                    {"owner": owner_id, "version": member_id},
                ).first()
                if owner_exists is None:
                    raise KeyError("PORTFOLIO_MEMBER_STRATEGY_NOT_FOUND")
            expected = int(
                connection.execute(
                    text(
                        "SELECT COALESCE(MAX(version_number),0)+1 FROM portfolio_versions WHERE portfolio_id=:id"
                    ),
                    {"id": portfolio_id},
                ).scalar_one()
            )
            if version.version_number != expected:
                raise ValueError("PORTFOLIO_VERSION_NUMBER_CONFLICT")
            if connection.execute(
                text(
                    "SELECT 1 FROM portfolio_versions WHERE portfolio_id=:id AND config_sha256=:hash"
                ),
                {"id": portfolio_id, "hash": config_hash},
            ).first():
                raise ValueError("PORTFOLIO_VERSION_HASH_CONFLICT")
            now = utcnow()
            row = (
                connection.execute(
                    text(
                        "INSERT INTO portfolio_versions(portfolio_version_id,portfolio_id,version_number,mode,allocator,"
                        "risk_config,execution_rule_version,fee_version,config_sha256,created_at_utc) VALUES(:version,:portfolio,"
                        ":number,:mode,CAST(:allocator AS json),CAST(:risk AS json),:execution,:fee,:hash,:now) RETURNING *"
                    ),
                    {
                        "version": version.portfolio_version_id,
                        "portfolio": portfolio_id,
                        "number": version.version_number,
                        "mode": version.mode.value,
                        "allocator": version.allocator.model_dump_json(),
                        "risk": version.risk_config.model_dump_json(),
                        "execution": version.execution_rule_version,
                        "fee": version.fee_version,
                        "hash": config_hash,
                        "now": now,
                    },
                )
                .mappings()
                .one()
            )
            for member in members:
                connection.execute(
                    text(
                        "INSERT INTO portfolio_members(portfolio_version_id,strategy_version_id,mode,target_weight,"
                        "min_weight,max_weight,required,source_experiment_id,data_snapshot_id,target_artifact_sha256) "
                        "VALUES(:version,:strategy,:mode,:target,:minimum,:maximum,:required,:experiment,:snapshot,:artifact)"
                    ),
                    {
                        "version": version.portfolio_version_id,
                        "strategy": member["strategy_version_id"],
                        "mode": member["mode"],
                        "target": member["target_weight"],
                        "minimum": member["min_weight"],
                        "maximum": member["max_weight"],
                        "required": member["required"],
                        "experiment": member.get("source_experiment_id"),
                        "snapshot": member.get("data_snapshot_id"),
                        "artifact": member.get("target_artifact_sha256"),
                    },
                )
            connection.execute(
                text(
                    "UPDATE portfolios SET current_version_id=:version,updated_at_utc=:now WHERE portfolio_id=:portfolio"
                ),
                {"version": version.portfolio_version_id, "portfolio": portfolio_id, "now": now},
            )
        return dict(row)

    def get_portfolio_version(
        self, owner_id: str, portfolio_version_id: str
    ) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT v.* FROM portfolio_versions v JOIN portfolios p ON p.portfolio_id=v.portfolio_id "
                        "WHERE v.portfolio_version_id=:version AND p.owner_id=:owner"
                    ),
                    {"version": portfolio_version_id, "owner": owner_id},
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            result = dict(row)
            result["members"] = [
                dict(member)
                for member in connection.execute(
                    text(
                        "SELECT * FROM portfolio_members WHERE portfolio_version_id=:version "
                        "ORDER BY strategy_version_id"
                    ),
                    {"version": portfolio_version_id},
                ).mappings()
            ]
        return result

    def create_portfolio_run(
        self, owner_id: str, portfolio_id: str, run_id: str, task_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        portfolio = self.get_portfolio(owner_id, portfolio_id)
        version = self.get_portfolio_version(owner_id, payload["portfolio_version_id"])
        if portfolio is None:
            raise KeyError("PORTFOLIO_NOT_FOUND")
        if version is None or version["portfolio_id"] != portfolio_id:
            raise KeyError("PORTFOLIO_VERSION_NOT_FOUND")
        now = utcnow()
        with self.engine.begin() as connection:
            inserted = connection.execute(
                text(
                    "INSERT INTO portfolio_runs(portfolio_run_id,portfolio_id,portfolio_version_id,task_id,data_snapshot_id,"
                    "mode,start_date,end_date,random_seed,status,risk_decision,block_reason,input_sha256,output_sha256,"
                    "account_reconciled,paper_account,paper_account_id,created_at_utc,updated_at_utc) VALUES(:run,:portfolio,:version,:task,"
                    ":snapshot,:mode,:start,:end,:seed,'queued','pending',NULL,:input,NULL,:reconciled,CAST(:account AS json),:account_id,:now,:now) "
                    "ON CONFLICT (task_id) DO NOTHING RETURNING *"
                ),
                {
                    "run": run_id, "portfolio": portfolio_id, "version": payload["portfolio_version_id"],
                    "task": task_id, "snapshot": payload["data_snapshot_id"], "mode": payload["mode"],
                    "start": payload["start_date"], "end": payload["end_date"], "seed": payload.get("random_seed", 42),
                    "input": canonical_hash(payload), "reconciled": payload["mode"] == "shadow",
                    "account": json.dumps({"status": "not_applicable"} if payload["mode"] == "shadow" else {"status": "pending"}), "account_id": payload.get("paper_account_id"), "now": now,
                },
            ).mappings().one_or_none()
            if inserted is None:
                inserted = connection.execute(text("SELECT * FROM portfolio_runs WHERE task_id=:task"), {"task": task_id}).mappings().one()
        return dict(inserted)

    def get_portfolio_run(self, owner_id: str, portfolio_id: str, run_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text("SELECT r.* FROM portfolio_runs r JOIN portfolios p ON p.portfolio_id=r.portfolio_id WHERE r.portfolio_run_id=:run AND r.portfolio_id=:portfolio AND p.owner_id=:owner"),
                {"run": run_id, "portfolio": portfolio_id, "owner": owner_id},
            ).mappings().one_or_none()
        return dict(row) if row else None

    def list_portfolio_runs(self, owner_id: str, portfolio_id: str, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
        with self.engine.connect() as connection:
            rows = [dict(row) for row in connection.execute(text("SELECT r.* FROM portfolio_runs r JOIN portfolios p ON p.portfolio_id=r.portfolio_id WHERE r.portfolio_id=:portfolio AND p.owner_id=:owner ORDER BY r.created_at_utc DESC LIMIT :limit OFFSET :offset"), {"portfolio": portfolio_id, "owner": owner_id, "limit": limit, "offset": offset}).mappings()]
            total = int(connection.execute(text("SELECT COUNT(*) FROM portfolio_runs r JOIN portfolios p ON p.portfolio_id=r.portfolio_id WHERE r.portfolio_id=:portfolio AND p.owner_id=:owner"), {"portfolio": portfolio_id, "owner": owner_id}).scalar_one())
        return rows, total

    def save_portfolio_run(
        self, owner_id: str, portfolio_id: str, run_id: str, *, status: str,
        risk_decision: str, block_reason: str | None, output_sha256: str | None,
        account_reconciled: bool, paper_account: dict[str, Any], allocations: list[dict[str, Any]],
        risk_events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.get_portfolio_run(owner_id, portfolio_id, run_id) is None:
            raise KeyError("PORTFOLIO_RUN_NOT_FOUND")
        now = utcnow()
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE portfolio_runs SET status=:status,risk_decision=:decision,block_reason=:reason,output_sha256=:output,account_reconciled=:reconciled,paper_account=CAST(:account AS json),updated_at_utc=:now WHERE portfolio_run_id=:run"), {"status": status, "decision": risk_decision, "reason": block_reason, "output": output_sha256, "reconciled": account_reconciled, "account": json.dumps(paper_account), "now": now, "run": run_id})
            connection.execute(text("DELETE FROM portfolio_allocations WHERE portfolio_run_id=:run"), {"run": run_id})
            connection.execute(text("DELETE FROM portfolio_risk_events WHERE portfolio_run_id=:run"), {"run": run_id})
            for allocation in allocations:
                connection.execute(text("INSERT INTO portfolio_allocations(portfolio_run_id,strategy_version_id,lifecycle_status,configured_weight,accepted_weight,sleeve_cash_weight,decision,reason) VALUES(:run,:strategy,:lifecycle,:configured,:accepted,:cash,:decision,:reason)"), {"run": run_id, "strategy": allocation["strategy_version_id"], "lifecycle": allocation["lifecycle_status"], "configured": allocation["configured_weight"], "accepted": allocation["accepted_weight"], "cash": allocation["sleeve_cash_weight"], "decision": allocation["decision"], "reason": allocation.get("reason", "")})
            for event in risk_events:
                connection.execute(text("INSERT INTO portfolio_risk_events(risk_event_id,portfolio_run_id,code,decision,reason,details,created_at_utc) VALUES(:id,:run,:code,:decision,:reason,CAST(:details AS json),:now)"), {"id": str(uuid7()), "run": run_id, "code": event["code"], "decision": event["decision"], "reason": event.get("reason", ""), "details": json.dumps(event.get("details", {})), "now": now})
        result = self.get_portfolio_run(owner_id, portfolio_id, run_id)
        assert result is not None
        result["allocations"] = self._portfolio_allocations(run_id)
        result["risk_events"] = self._portfolio_risk_events(run_id)
        return result

    def _portfolio_allocations(self, run_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(text("SELECT * FROM portfolio_allocations WHERE portfolio_run_id=:run ORDER BY strategy_version_id"), {"run": run_id}).mappings()]

    def _portfolio_risk_events(self, run_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(text("SELECT * FROM portfolio_risk_events WHERE portfolio_run_id=:run ORDER BY created_at_utc"), {"run": run_id}).mappings()]

    def get_portfolio_run_details(self, owner_id: str, portfolio_id: str, run_id: str) -> dict[str, Any] | None:
        result = self.get_portfolio_run(owner_id, portfolio_id, run_id)
        if result is None:
            return None
        result["allocations"] = self._portfolio_allocations(run_id)
        result["risk_events"] = self._portfolio_risk_events(run_id)
        return result

    def submit_task(
        self, owner_id: str, task_type: str, idempotency_key: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        digest = canonical_hash(payload)
        with self.engine.begin() as connection:
            existing = (
                connection.execute(
                    text(
                        "SELECT * FROM tasks WHERE owner_id=:owner AND task_type=:type AND idempotency_key=:key"
                    ),
                    {"owner": owner_id, "type": task_type, "key": idempotency_key},
                )
                .mappings()
                .one_or_none()
            )
            if existing:
                if existing["payload_sha256"] != digest:
                    raise ValueError("IDEMPOTENCY_CONFLICT")
                return dict(existing), False
            task_id, now = str(uuid7()), utcnow()
            row = (
                connection.execute(
                    text(
                        "INSERT INTO tasks(task_id,owner_id,task_type,idempotency_key,payload_sha256,request_payload,status,phase,"
                        "progress,cancel_requested,attempts,created_at_utc,updated_at_utc) VALUES(:id,:owner,:type,:key,:hash,"
                        "CAST(:payload AS json),'queued','queued',0,false,0,:now,:now) RETURNING *"
                    ),
                    {
                        "id": task_id,
                        "owner": owner_id,
                        "type": task_type,
                        "key": idempotency_key,
                        "hash": digest,
                        "payload": json.dumps(payload),
                        "now": now,
                    },
                )
                .mappings()
                .one()
            )
            connection.execute(
                text(
                    "INSERT INTO task_events(task_id,event_type,payload,created_at_utc) "
                    "VALUES(:id,'task.queued',CAST(:payload AS json),:now)"
                ),
                {
                    "id": task_id,
                    "payload": json.dumps({"phase": "queued", "progress": 0}),
                    "now": now,
                },
            )
        return dict(row), True

    def add_event(self, task_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "INSERT INTO task_events(task_id,event_type,payload,created_at_utc) "
                        "VALUES(:id,:type,CAST(:payload AS json),:now) RETURNING *"
                    ),
                    {
                        "id": task_id,
                        "type": event_type,
                        "payload": json.dumps(payload),
                        "now": utcnow(),
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def list_events(self, task_id: str, after: int, limit: int = 500) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT * FROM task_events WHERE task_id=:id AND event_id>:after ORDER BY event_id LIMIT :limit"
                ),
                {"id": task_id, "after": after, "limit": limit},
            ).mappings()
            return [dict(row) for row in rows]

    def get_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text("SELECT * FROM tasks WHERE owner_id=:owner AND task_id=:id"),
                    {"owner": owner_id, "id": task_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def list_tasks(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        with self.engine.connect() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT * FROM tasks WHERE owner_id=:owner ORDER BY created_at_utc DESC "
                        "LIMIT :limit OFFSET :offset"
                    ),
                    {"owner": owner_id, "limit": limit, "offset": offset},
                ).mappings()
            ]
            total = connection.execute(
                text("SELECT COUNT(*) FROM tasks WHERE owner_id=:owner"), {"owner": owner_id}
            ).scalar_one()
        return rows, int(total)

    def cancel_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        current = self.get_task(owner_id, task_id)
        if current is None:
            return None
        if current["status"] in TERMINAL_TASK_STATES:
            raise ValueError("TASK_TERMINAL")
        status = "cancelled" if current["status"] == "queued" else "cancelling"
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "UPDATE tasks SET cancel_requested=true,status=:status,phase=:status,updated_at_utc=:now,"
                        "completed_at_utc=CASE WHEN :status='cancelled' THEN :now ELSE completed_at_utc END "
                        "WHERE task_id=:id RETURNING *"
                    ),
                    {"status": status, "now": utcnow(), "id": task_id},
                )
                .mappings()
                .one()
            )
        self.add_event(task_id, f"task.{status}", {"phase": status, "progress": row["progress"]})
        return dict(row)

    def claim_task(self, worker_id: str, lease_seconds: int) -> dict[str, Any] | None:
        now = utcnow()
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "WITH candidate AS (SELECT task_id FROM tasks WHERE status='queued' OR "
                        "(status IN ('claimed','running') AND lease_expires_at_utc<:now) ORDER BY created_at_utc "
                        "FOR UPDATE SKIP LOCKED LIMIT 1) UPDATE tasks t SET status='claimed',phase='claimed',lease_owner=:worker,"
                        "lease_expires_at_utc=:expires,heartbeat_at_utc=:now,attempts=attempts+1,updated_at_utc=:now "
                        "FROM candidate WHERE t.task_id=candidate.task_id RETURNING t.*"
                    ),
                    {
                        "worker": worker_id,
                        "expires": now + timedelta(seconds=lease_seconds),
                        "now": now,
                    },
                )
                .mappings()
                .one_or_none()
            )
        if row:
            self.add_event(
                row["task_id"], "task.claimed", {"phase": "claimed", "progress": row["progress"]}
            )
        return dict(row) if row else None

    def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        phase: str | None = None,
        progress: int | None = None,
        error: dict[str, Any] | None = None,
        experiment_id: str | None = None,
    ) -> dict[str, Any]:
        with self.engine.begin() as connection:
            current = (
                connection.execute(
                    text("SELECT * FROM tasks WHERE task_id=:id FOR UPDATE"), {"id": task_id}
                )
                .mappings()
                .one()
            )
            values = {
                "id": task_id,
                "status": status or current["status"],
                "phase": phase or current["phase"],
                "progress": current["progress"] if progress is None else progress,
                "error": json.dumps(error) if error is not None else json.dumps(current["error"]),
                "experiment": experiment_id or current["experiment_id"],
                "now": utcnow(),
            }
            row = (
                connection.execute(
                    text(
                        "UPDATE tasks SET status=CAST(:status AS varchar),phase=CAST(:phase AS varchar),"
                        "progress=:progress,error=CAST(:error AS json),"
                        "experiment_id=:experiment,updated_at_utc=:now,completed_at_utc=CASE WHEN "
                        "CAST(:status AS varchar) IN "
                        "('completed'::varchar,'failed'::varchar,'cancelled'::varchar) THEN :now "
                        "ELSE completed_at_utc END WHERE task_id=:id RETURNING *"
                    ),
                    values,
                )
                .mappings()
                .one()
            )
        return dict(row)

    def heartbeat_task(self, task_id: str, worker_id: str, lease_seconds: int) -> bool:
        now = utcnow()
        with self.engine.begin() as connection:
            result = connection.execute(
                text(
                    "UPDATE tasks SET heartbeat_at_utc=:now,lease_expires_at_utc=:expires,updated_at_utc=:now "
                    "WHERE task_id=:id AND lease_owner=:worker AND status NOT IN ('completed','failed','cancelled')"
                ),
                {
                    "now": now,
                    "expires": now + timedelta(seconds=lease_seconds),
                    "id": task_id,
                    "worker": worker_id,
                },
            )
            return bool(result.rowcount)

    def requeue_task(self, task_id: str, error: dict[str, Any]) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE tasks SET status='queued',phase='queued',error=CAST(:error AS json),"
                    "lease_owner=NULL,lease_expires_at_utc=NULL,heartbeat_at_utc=NULL,updated_at_utc=:now "
                    "WHERE task_id=:id"
                ),
                {"error": json.dumps(error), "now": utcnow(), "id": task_id},
            )
        self.add_event(task_id, "task.retrying", {"phase": "queued", "error": error})

    def list_versions(self) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT data_version,dataset,status,row_count,created_at_utc,published_at_utc,manifest "
                        "FROM dataset_versions WHERE status='published' ORDER BY created_at_utc DESC LIMIT 200"
                    )
                ).mappings()
            ]

    def list_snapshots(self) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT data_snapshot_id,status,start_date,end_date,created_at_utc,manifest,quality_status,"
                        "reconciliation_status,critical_conflict_count,warning_count,quality_report_hash "
                        "FROM data_snapshots WHERE status='published' ORDER BY created_at_utc DESC LIMIT 200"
                    )
                ).mappings()
            ]

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT * FROM data_snapshots WHERE data_snapshot_id=:id AND status='published'"
                    ),
                    {"id": snapshot_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def snapshot_instruments(self, snapshot_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT DISTINCT i.instrument_id,i.asset_type,i.name,i.is_st,"
                        "ii.exchange,ii.local_code "
                        "FROM data_snapshot_members sm JOIN dataset_versions dv ON dv.data_version=sm.data_version "
                        "JOIN instruments i ON true LEFT JOIN instrument_identifiers ii ON ii.instrument_id=i.instrument_id "
                        "WHERE sm.data_snapshot_id=:id AND sm.dataset='instruments' ORDER BY ii.exchange,ii.local_code"
                    ),
                    {"id": snapshot_id},
                ).mappings()
            ]

    def list_experiments(
        self,
        owner_id: str,
        *,
        limit: int = 50,
        offset: int = 0,
        data_snapshot_id: str | None = None,
        strategy_version_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        filters = ["t.owner_id=:owner"]
        params: dict[str, Any] = {"owner": owner_id, "limit": limit, "offset": offset}
        if data_snapshot_id is not None:
            filters.append("e.data_snapshot_id=:snapshot")
            params["snapshot"] = data_snapshot_id
        if strategy_version_id is not None:
            filters.append("e.strategy_version_id=:version")
            params["version"] = strategy_version_id
        where = " AND ".join(filters)
        with self.engine.connect() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    text(
                        f"SELECT e.* FROM experiments e JOIN tasks t ON t.task_id=e.task_id "
                        f"WHERE {where} ORDER BY e.created_at_utc DESC LIMIT :limit OFFSET :offset"
                    ),
                    params,
                ).mappings()
            ]
            total = connection.execute(
                text(
                    f"SELECT COUNT(*) FROM experiments e JOIN tasks t ON t.task_id=e.task_id "
                    f"WHERE {where}"
                ),
                {key: value for key, value in params.items() if key not in {"limit", "offset"}},
            ).scalar_one()
        return rows, int(total)

    def get_experiment(self, owner_id: str, experiment_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT e.* FROM experiments e JOIN tasks t ON t.task_id=e.task_id "
                        "WHERE t.owner_id=:owner AND e.experiment_id=:id"
                    ),
                    {"owner": owner_id, "id": experiment_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def record_experiment_replay(self, replay: dict[str, Any]) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "INSERT INTO experiment_replays(replay_id,experiment_id,task_id,engine_version,"
                        "producer_git_sha,producer_code_hash,expected_hash,replay_hash,hash_matched,"
                        "ran_at_utc,details) VALUES(:replay,:experiment,:task,:engine,:git,:code,:expected,:hash,"
                        ":matched,:ran,CAST(:details AS json)) RETURNING *"
                    ),
                    {
                        "replay": replay["replay_id"],
                        "experiment": replay["experiment_id"],
                        "task": replay["task_id"],
                        "engine": replay["engine_version"],
                        "git": replay["producer_git_sha"],
                        "code": replay["producer_code_hash"],
                        "expected": replay["expected_hash"],
                        "hash": replay["replay_hash"],
                        "matched": replay["hash_matched"],
                        "ran": replay["ran_at_utc"],
                        "details": json.dumps(replay.get("details", {})),
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def list_experiment_replays(self, experiment_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT * FROM experiment_replays WHERE experiment_id=:id "
                        "ORDER BY ran_at_utc DESC"
                    ),
                    {"id": experiment_id},
                ).mappings()
            ]

    def save_evaluation(
        self,
        task_id: str,
        result: StrategyEvaluationResult,
        runs: list[dict[str, Any]],
        artifact_relative_path: str,
    ) -> dict[str, Any]:
        now = utcnow()
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "INSERT INTO strategy_evaluations(evaluation_id,task_id,strategy_version_id,"
                        "policy_version,calculator_version,input_sha256,input_manifest,metrics,gates,score,"
                        "score_components,verdict,status,artifact_relative_path,created_at_utc) VALUES(:id,:task,"
                        ":strategy,:policy,:calculator,:input_hash,CAST(:input_manifest AS json),CAST(:metrics AS json),"
                        "CAST(:gates AS json),:score,CAST(:score_components AS json),:verdict,:status,:path,:now) "
                        "ON CONFLICT (evaluation_id) DO NOTHING RETURNING *"
                    ),
                    {
                        "id": result.evaluation_id,
                        "task": task_id,
                        "strategy": result.strategy_version_id,
                        "policy": result.policy_version,
                        "calculator": result.calculator_version,
                        "input_hash": result.input_sha256,
                        "input_manifest": json.dumps(result.input_manifest),
                        "metrics": json.dumps(result.metrics),
                        "gates": json.dumps(result.gates),
                        "score": result.score,
                        "score_components": json.dumps(result.score_components),
                        "verdict": result.verdict,
                        "status": result.status,
                        "path": artifact_relative_path,
                        "now": now,
                    },
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                existing = (
                    connection.execute(
                        text("SELECT * FROM strategy_evaluations WHERE evaluation_id=:id"),
                        {"id": result.evaluation_id},
                    )
                    .mappings()
                    .one()
                )
                if existing["input_sha256"] != result.input_sha256:
                    raise ValueError("EVALUATION_HASH_CONFLICT")
                row = existing
            for run in runs:
                connection.execute(
                    text(
                        "INSERT INTO strategy_evaluation_runs(evaluation_id,experiment_id,role,"
                        "data_snapshot_id,deterministic_result_hash,observations,run_manifest) VALUES(:evaluation,"
                        ":experiment,:role,:snapshot,:result_hash,:observations,CAST(:manifest AS json)) "
                        "ON CONFLICT (evaluation_id,experiment_id,role) DO NOTHING"
                    ),
                    {
                        "evaluation": result.evaluation_id,
                        **run,
                        "manifest": json.dumps(run.get("run_manifest", {})),
                    },
                )
            connection.execute(
                text(
                    "UPDATE strategy_lifecycle_current SET latest_evaluation_id=:evaluation,"
                    "updated_at_utc=:now WHERE strategy_version_id=:strategy"
                ),
                {
                    "evaluation": result.evaluation_id,
                    "now": now,
                    "strategy": result.strategy_version_id,
                },
            )
            connection.execute(
                text(
                    "UPDATE tasks SET status='completed',phase='completed',progress=100,updated_at_utc=:now,"
                    "completed_at_utc=:now WHERE task_id=:task"
                ),
                {"now": now, "task": task_id},
            )
            connection.execute(
                text(
                    "INSERT INTO task_events(task_id,event_type,payload,created_at_utc) VALUES(:task,'task.completed',"
                    "CAST(:payload AS json),:now)"
                ),
                {
                    "task": task_id,
                    "payload": json.dumps(
                        {
                            "phase": "completed",
                            "progress": 100,
                            "evaluation_id": result.evaluation_id,
                            "verdict": result.verdict,
                        }
                    ),
                    "now": now,
                },
            )
        return dict(row)

    def get_evaluation(self, owner_id: str, evaluation_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT e.* FROM strategy_evaluations e JOIN tasks t ON t.task_id=e.task_id "
                        "WHERE t.owner_id=:owner AND e.evaluation_id=:id"
                    ),
                    {"owner": owner_id, "id": evaluation_id},
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            result = dict(row)
            result["runs"] = [
                dict(item)
                for item in connection.execute(
                    text(
                        "SELECT * FROM strategy_evaluation_runs WHERE evaluation_id=:id "
                        "ORDER BY role,experiment_id"
                    ),
                    {"id": evaluation_id},
                ).mappings()
            ]
        return result

    def list_evaluations(self, owner_id: str, strategy_version_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT e.* FROM strategy_evaluations e JOIN tasks t ON t.task_id=e.task_id "
                        "WHERE t.owner_id=:owner AND e.strategy_version_id=:strategy "
                        "ORDER BY e.created_at_utc DESC"
                    ),
                    {"owner": owner_id, "strategy": strategy_version_id},
                ).mappings()
            ]
            for row in rows:
                row["runs"] = [
                    dict(item)
                    for item in connection.execute(
                        text(
                            "SELECT * FROM strategy_evaluation_runs WHERE evaluation_id=:id "
                            "ORDER BY role,experiment_id"
                        ),
                        {"id": row["evaluation_id"]},
                    ).mappings()
                ]
        return rows

    def record_archive_attempt(
        self, experiment_id: str, target: str, status: str, details: dict[str, Any]
    ) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "INSERT INTO experiment_archive_attempts(archive_attempt_id,experiment_id,target,"
                        "status,details,created_at_utc) VALUES(:aid,:id,:target,:status,CAST(:details AS json),:now) "
                        "RETURNING *"
                    ),
                    {
                        "aid": str(uuid7()),
                        "id": experiment_id,
                        "target": target,
                        "status": status,
                        "details": json.dumps(details),
                        "now": utcnow(),
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def list_archive_attempts(self, experiment_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    text(
                        "SELECT * FROM experiment_archive_attempts WHERE experiment_id=:id "
                        "ORDER BY created_at_utc DESC"
                    ),
                    {"id": experiment_id},
                ).mappings()
            ]

    def latest_archive_attempt(self, experiment_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    text(
                        "SELECT * FROM experiment_archive_attempts WHERE experiment_id=:id "
                        "ORDER BY created_at_utc DESC LIMIT 1"
                    ),
                    {"id": experiment_id},
                )
                .mappings()
                .one_or_none()
            )
        return dict(row) if row else None

    def save_experiment(
        self,
        task_id: str,
        strategy_version_id: str,
        data_snapshot_id: str,
        benchmark_id: str,
        result: dict[str, Any],
        relative_path: str,
        presentation_manifest: dict[str, Any],
        artifacts: list[dict[str, Any]],
        provenance: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        provenance = provenance or {}
        now = utcnow()
        with self.engine.begin() as connection:
            row = (
                connection.execute(
                    text(
                        "INSERT INTO experiments(experiment_id,task_id,strategy_version_id,data_snapshot_id,"
                        "benchmark_instrument_id,deterministic_result_hash,metrics,artifact_relative_path,"
                        "presentation_manifest,status,engine_version,producer_git_sha,producer_code_hash,"
                        "environment_lock_sha256,created_at_utc) VALUES(:id,:task,:strategy,:snapshot,:benchmark,:hash,"
                        "CAST(:metrics AS json),:path,CAST(:manifest AS json),'completed',:engine,:git,:code,:lock,:now) "
                        "ON CONFLICT (experiment_id) DO NOTHING RETURNING *"
                    ),
                    {
                        "id": result["experiment_id"],
                        "task": task_id,
                        "strategy": strategy_version_id,
                        "snapshot": data_snapshot_id,
                        "benchmark": benchmark_id,
                        "hash": result["deterministic_result_hash"],
                        "metrics": json.dumps(result["metrics"]),
                        "path": relative_path,
                        "manifest": json.dumps(presentation_manifest),
                        "engine": provenance.get("engine_version", "unknown"),
                        "git": provenance.get("producer_git_sha", "unknown"),
                        "code": provenance.get("producer_code_hash", "unknown"),
                        "lock": provenance.get("environment_lock_sha256", "unknown"),
                        "now": now,
                    },
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                existing = (
                    connection.execute(
                        text("SELECT * FROM experiments WHERE experiment_id=:id"),
                        {"id": result["experiment_id"]},
                    )
                    .mappings()
                    .one()
                )
                if existing["deterministic_result_hash"] != result["deterministic_result_hash"]:
                    raise ValueError("EXPERIMENT_HASH_CONFLICT")
                row = existing
            for artifact in artifacts:
                connection.execute(
                    text(
                        "INSERT INTO experiment_artifacts(artifact_id,experiment_id,kind,relative_path,sha256,row_count,schema_metadata) "
                        "VALUES(:aid,:eid,:kind,:path,:hash,:rows,CAST(:schema AS json)) "
                        "ON CONFLICT (experiment_id, kind) DO NOTHING"
                    ),
                    {
                        "aid": str(uuid7()),
                        "eid": result["experiment_id"],
                        **artifact,
                        "schema": json.dumps(artifact.get("schema_metadata", {})),
                    },
                )
            connection.execute(
                text(
                    "UPDATE tasks SET status='completed',phase='completed',progress=100,experiment_id=:eid,"
                    "updated_at_utc=:now,completed_at_utc=:now WHERE task_id=:task"
                ),
                {"eid": result["experiment_id"], "now": now, "task": task_id},
            )
            connection.execute(
                text(
                    "INSERT INTO task_events(task_id,event_type,payload,created_at_utc) VALUES(:task,'task.completed',"
                    "CAST(:payload AS json),:now)"
                ),
                {
                    "task": task_id,
                    "payload": json.dumps(
                        {
                            "phase": "completed",
                            "progress": 100,
                            "experiment_id": result["experiment_id"],
                        }
                    ),
                    "now": now,
                },
            )
        return dict(row)
