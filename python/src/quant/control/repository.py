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

from quant.control.security import token_hash
from quant.data.metadata import normalize_database_url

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
        self.tasks: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.experiments: dict[str, dict[str, Any]] = {}
        self.artifacts: list[dict[str, Any]] = []
        self.replays: list[dict[str, Any]] = []
        self.archive_attempts: list[dict[str, Any]] = []
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.worker_heartbeats: dict[str, dict[str, Any]] = {}
        self._event_id = 0
        self._lock = RLock()

    def bootstrap_admin(self, username: str, password_hash: str) -> str:
        with self._lock:
            if self.users:
                raise ValueError("Administrator is already initialized.")
            user_id = str(uuid7())
            self.users[user_id] = {
                "user_id": user_id, "username": username, "password_hash": password_hash,
                "enabled": True, "created_at_utc": utcnow(),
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
            "session_id": session_id, "user_id": user_id, "token_hash": hashed_token,
            "csrf_token": csrf_token, "expires_at_utc": expires_at, "last_seen_at_utc": utcnow(),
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
            "strategy_id": strategy_id, "owner_id": owner_id, "name": name,
            "description": description, "archived": False, "current_version_id": None,
            "created_at_utc": now, "updated_at_utc": now,
        }
        self.strategies[strategy_id] = row
        return deepcopy(row)

    def list_strategies(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [deepcopy(v) for v in self.strategies.values() if v["owner_id"] == owner_id]
        rows.sort(key=lambda item: item["updated_at_utc"], reverse=True)
        return rows[offset:offset + limit], len(rows)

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
        self, owner_id: str, strategy_id: str, source: str, source_sha256: str,
        parameter_schema: dict[str, Any], defaults: dict[str, Any],
    ) -> dict[str, Any]:
        strategy = self.strategies.get(strategy_id)
        if strategy is None or strategy["owner_id"] != owner_id:
            raise KeyError(strategy_id)
        previous = [v for v in self.versions.values() if v["strategy_id"] == strategy_id]
        duplicate = next((v for v in previous if v["source_sha256"] == source_sha256), None)
        if duplicate:
            return deepcopy(duplicate)
        version_id = str(uuid7())
        row = {
            "strategy_version_id": version_id, "strategy_id": strategy_id,
            "version_number": len(previous) + 1, "source": source,
            "source_sha256": source_sha256, "parameter_schema": deepcopy(parameter_schema),
            "default_parameters": deepcopy(defaults), "execution_mode": "controlled",
            "created_at_utc": utcnow(),
        }
        self.versions[version_id] = row
        strategy["current_version_id"] = version_id
        strategy["updated_at_utc"] = utcnow()
        return deepcopy(row)

    def get_strategy_version(self, owner_id: str, version_id: str) -> dict[str, Any] | None:
        row = self.versions.get(version_id)
        if row is None:
            return None
        strategy = self.strategies[row["strategy_id"]]
        return deepcopy(row) if strategy["owner_id"] == owner_id else None

    def submit_task(
        self, owner_id: str, task_type: str, idempotency_key: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        digest = canonical_hash(payload)
        existing = next((
            v for v in self.tasks.values()
            if v["owner_id"] == owner_id and v["task_type"] == task_type
            and v["idempotency_key"] == idempotency_key
        ), None)
        if existing:
            if existing["payload_sha256"] != digest:
                raise ValueError("IDEMPOTENCY_CONFLICT")
            return deepcopy(existing), False
        now = utcnow()
        task_id = str(uuid7())
        row = {
            "task_id": task_id, "owner_id": owner_id, "task_type": task_type,
            "idempotency_key": idempotency_key, "payload_sha256": digest,
            "request_payload": deepcopy(payload), "status": "queued", "phase": "queued",
            "progress": 0, "cancel_requested": False, "lease_owner": None,
            "lease_expires_at_utc": None, "heartbeat_at_utc": None, "attempts": 0,
            "experiment_id": None, "error": None, "created_at_utc": now,
            "updated_at_utc": now, "completed_at_utc": None,
        }
        self.tasks[task_id] = row
        self.add_event(task_id, "task.queued", {"phase": "queued", "progress": 0})
        return deepcopy(row), True

    def add_event(self, task_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._event_id += 1
            row = {
                "event_id": self._event_id, "task_id": task_id, "event_type": event_type,
                "payload": deepcopy(payload), "created_at_utc": utcnow(),
            }
            self.events.append(row)
            return deepcopy(row)

    def list_events(self, task_id: str, after: int, limit: int = 500) -> list[dict[str, Any]]:
        return [deepcopy(v) for v in self.events if v["task_id"] == task_id and v["event_id"] > after][:limit]

    def get_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        row = self.tasks.get(task_id)
        return deepcopy(row) if row and row["owner_id"] == owner_id else None

    def list_tasks(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        rows = [deepcopy(v) for v in self.tasks.values() if v["owner_id"] == owner_id]
        rows.sort(key=lambda item: item["created_at_utc"], reverse=True)
        return rows[offset:offset + limit], len(rows)

    def cancel_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        row = self.tasks.get(task_id)
        if row is None or row["owner_id"] != owner_id:
            return None
        if row["status"] in TERMINAL_TASK_STATES:
            raise ValueError("TASK_TERMINAL")
        row["cancel_requested"] = True
        if row["status"] == "queued":
            row.update(status="cancelled", phase="cancelled", completed_at_utc=utcnow())
            self.add_event(task_id, "task.cancelled", {"phase": "cancelled", "progress": row["progress"]})
        else:
            row.update(status="cancelling", phase="cancelling")
            self.add_event(task_id, "task.cancelling", {"phase": "cancelling", "progress": row["progress"]})
        row["updated_at_utc"] = utcnow()
        return deepcopy(row)

    def claim_task(self, worker_id: str, lease_seconds: int) -> dict[str, Any] | None:
        now = utcnow()
        candidates = [
            value for value in self.tasks.values()
            if value["status"] == "queued" or (
                value["status"] in {"claimed", "running"}
                and value["lease_expires_at_utc"] is not None
                and value["lease_expires_at_utc"] < now
            )
        ]
        if not candidates:
            return None
        row = min(candidates, key=lambda item: item["created_at_utc"])
        row.update(
            status="claimed", phase="claimed", lease_owner=worker_id,
            lease_expires_at_utc=now + timedelta(seconds=lease_seconds),
            heartbeat_at_utc=now, attempts=row["attempts"] + 1, updated_at_utc=now,
        )
        self.add_event(row["task_id"], "task.claimed", {"phase": "claimed", "progress": row["progress"]})
        return deepcopy(row)

    def update_task(
        self, task_id: str, *, status: str | None = None, phase: str | None = None,
        progress: int | None = None, error: dict[str, Any] | None = None,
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
        row.update(status="queued", phase="queued", error=deepcopy(error), lease_owner=None,
                   lease_expires_at_utc=None, heartbeat_at_utc=None, updated_at_utc=utcnow())
        self.add_event(task_id, "task.retrying", {
            "phase": "queued", "progress": row["progress"], "error": error,
            "attempt": row["attempts"],
        })

    def save_experiment(
        self, task_id: str, strategy_version_id: str, data_snapshot_id: str,
        benchmark_id: str, result: dict[str, Any], relative_path: str,
        presentation_manifest: dict[str, Any], artifacts: list[dict[str, Any]],
        provenance: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        provenance = provenance or {}
        row = {
            "experiment_id": result["experiment_id"], "task_id": task_id,
            "strategy_version_id": strategy_version_id, "data_snapshot_id": data_snapshot_id,
            "benchmark_instrument_id": benchmark_id,
            "deterministic_result_hash": result["deterministic_result_hash"],
            "metrics": deepcopy(result["metrics"]), "artifact_relative_path": relative_path,
            "presentation_manifest": deepcopy(presentation_manifest), "status": "completed",
            "engine_version": provenance.get("engine_version", "unknown"),
            "producer_git_sha": provenance.get("producer_git_sha", "unknown"),
            "producer_code_hash": provenance.get("producer_code_hash", "unknown"),
            "environment_lock_sha256": provenance.get("environment_lock_sha256", "unknown"),
            "created_at_utc": utcnow(),
        }
        self.experiments[row["experiment_id"]] = row
        self.artifacts.extend(deepcopy(artifacts))
        self.update_task(task_id, status="completed", phase="completed", progress=100,
                         experiment_id=row["experiment_id"])
        self.add_event(task_id, "task.completed", {"phase": "completed", "progress": 100,
                                                     "experiment_id": row["experiment_id"]})
        return deepcopy(row)

    def list_experiments(
        self, owner_id: str, *, limit: int = 50, offset: int = 0,
        data_snapshot_id: str | None = None, strategy_version_id: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        task_ids = {v["task_id"] for v in self.tasks.values() if v["owner_id"] == owner_id}
        rows = [deepcopy(v) for v in self.experiments.values() if v["task_id"] in task_ids]
        if data_snapshot_id is not None:
            rows = [v for v in rows if v["data_snapshot_id"] == data_snapshot_id]
        if strategy_version_id is not None:
            rows = [v for v in rows if v["strategy_version_id"] == strategy_version_id]
        rows.sort(key=lambda item: item["created_at_utc"], reverse=True)
        return rows[offset:offset + limit], len(rows)

    def get_experiment(self, owner_id: str, experiment_id: str) -> dict[str, Any] | None:
        row = self.experiments.get(experiment_id)
        if row is None:
            return None
        task = self.tasks[row["task_id"]]
        return deepcopy(row) if task["owner_id"] == owner_id else None

    def record_experiment_replay(self, replay: dict[str, Any]) -> dict[str, Any]:
        row = {
            "replay_id": replay["replay_id"], "experiment_id": replay["experiment_id"],
            "task_id": replay["task_id"], "engine_version": replay["engine_version"],
            "producer_git_sha": replay["producer_git_sha"],
            "producer_code_hash": replay["producer_code_hash"],
            "expected_hash": replay["expected_hash"], "replay_hash": replay["replay_hash"],
            "hash_matched": replay["hash_matched"], "ran_at_utc": replay["ran_at_utc"],
            "details": deepcopy(replay.get("details", {})),
        }
        self.replays.append(row)
        return deepcopy(row)

    def list_experiment_replays(self, experiment_id: str) -> list[dict[str, Any]]:
        return [
            deepcopy(v) for v in self.replays
            if v["experiment_id"] == experiment_id
        ][::-1]

    def record_archive_attempt(
        self, experiment_id: str, target: str, status: str, details: dict[str, Any]
    ) -> dict[str, Any]:
        row = {
            "archive_attempt_id": str(uuid7()), "experiment_id": experiment_id,
            "target": target, "status": status, "details": deepcopy(details),
            "created_at_utc": utcnow(),
        }
        self.archive_attempts.append(row)
        return deepcopy(row)

    def list_archive_attempts(self, experiment_id: str) -> list[dict[str, Any]]:
        return [
            deepcopy(v) for v in self.archive_attempts
            if v["experiment_id"] == experiment_id
        ][::-1]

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
        self.engine: Engine = create_engine(normalize_database_url(database_url), pool_pre_ping=True)

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def bootstrap_admin(self, username: str, password_hash: str) -> str:
        user_id = str(uuid7())
        with self.engine.begin() as connection:
            if connection.execute(text("SELECT 1 FROM app_users LIMIT 1")).first():
                raise ValueError("Administrator is already initialized.")
            connection.execute(text(
                "INSERT INTO app_users(user_id,username,password_hash,enabled,created_at_utc) "
                "VALUES(:id,:name,:password,true,:now)"
            ), {"id": user_id, "name": username, "password": password_hash, "now": utcnow()})
        return user_id

    def admin_setup(self) -> bool:
        with self.engine.connect() as connection:
            return connection.execute(text("SELECT 1 FROM app_users LIMIT 1")).first() is not None

    def record_worker_heartbeat(
        self, worker_id: str, version: str, details: dict[str, Any]
    ) -> None:
        now = utcnow()
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO worker_heartbeats(worker_id,version,started_at_utc,heartbeat_at_utc,details) "
                "VALUES(:id,:version,:now,:now,CAST(:details AS json)) "
                "ON CONFLICT(worker_id) DO UPDATE SET version=EXCLUDED.version,"
                "heartbeat_at_utc=EXCLUDED.heartbeat_at_utc,details=EXCLUDED.details"
            ), {"id": worker_id, "version": version, "now": now,
                "details": json.dumps(details)})

    def worker_health(self, max_age_seconds: int) -> dict[str, Any] | None:
        threshold = utcnow() - timedelta(seconds=max_age_seconds)
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT * FROM worker_heartbeats WHERE heartbeat_at_utc>=:threshold "
                "ORDER BY heartbeat_at_utc DESC LIMIT 1"
            ), {"threshold": threshold}).mappings().one_or_none()
        return dict(row) if row else None

    def user_by_name(self, username: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT user_id,username,password_hash,enabled,created_at_utc FROM app_users "
                "WHERE username=:name"
            ), {"name": username}).mappings().one_or_none()
        return dict(row) if row else None

    def create_session(self, user_id: str, hashed_token: str, csrf_token: str, expires_at: datetime) -> str:
        session_id = str(uuid7())
        with self.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO user_sessions(session_id,user_id,token_hash,csrf_token,expires_at_utc,last_seen_at_utc) "
                "VALUES(:id,:user,:token,:csrf,:expires,:now)"
            ), {"id": session_id, "user": user_id, "token": hashed_token, "csrf": csrf_token,
                "expires": expires_at, "now": utcnow()})
        return session_id

    def session_by_token(self, token: str) -> dict[str, Any] | None:
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "SELECT s.session_id,s.user_id,s.csrf_token,s.expires_at_utc,u.username,u.enabled "
                "FROM user_sessions s JOIN app_users u ON u.user_id=s.user_id "
                "WHERE s.token_hash=:token AND s.expires_at_utc>:now AND u.enabled=true"
            ), {"token": token_hash(token), "now": utcnow()}).mappings().one_or_none()
            if row:
                connection.execute(text(
                    "UPDATE user_sessions SET last_seen_at_utc=:now WHERE session_id=:id"
                ), {"now": utcnow(), "id": row["session_id"]})
        return dict(row) if row else None

    def delete_session(self, token: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(text("DELETE FROM user_sessions WHERE token_hash=:token"),
                               {"token": token_hash(token)})

    # Strategy/task methods use compact SQL and return mapping-compatible dictionaries.
    def create_strategy(self, owner_id: str, name: str, description: str) -> dict[str, Any]:
        now, strategy_id = utcnow(), str(uuid7())
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "INSERT INTO strategies(strategy_id,owner_id,name,description,archived,created_at_utc,updated_at_utc) "
                "VALUES(:id,:owner,:name,:description,false,:now,:now) RETURNING *"
            ), {"id": strategy_id, "owner": owner_id, "name": name,
                "description": description, "now": now}).mappings().one()
        return dict(row)

    def list_strategies(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        with self.engine.connect() as connection:
            rows = [dict(row) for row in connection.execute(text(
                "SELECT * FROM strategies WHERE owner_id=:owner ORDER BY updated_at_utc DESC "
                "LIMIT :limit OFFSET :offset"
            ), {"owner": owner_id, "limit": limit, "offset": offset}).mappings()]
            total = connection.execute(text(
                "SELECT COUNT(*) FROM strategies WHERE owner_id=:owner"
            ), {"owner": owner_id}).scalar_one()
        return rows, int(total)

    def get_strategy(self, owner_id: str, strategy_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT * FROM strategies WHERE owner_id=:owner AND strategy_id=:id"
            ), {"owner": owner_id, "id": strategy_id}).mappings().one_or_none()
        return dict(row) if row else None

    def update_strategy(self, owner_id: str, strategy_id: str, description: str | None, archived: bool | None) -> dict[str, Any] | None:
        current = self.get_strategy(owner_id, strategy_id)
        if current is None:
            return None
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "UPDATE strategies SET description=:description,archived=:archived,updated_at_utc=:now "
                "WHERE owner_id=:owner AND strategy_id=:id RETURNING *"
            ), {"description": current["description"] if description is None else description,
                "archived": current["archived"] if archived is None else archived,
                "now": utcnow(), "owner": owner_id, "id": strategy_id}).mappings().one()
        return dict(row)

    def create_strategy_version(self, owner_id: str, strategy_id: str, source: str, source_sha256: str,
                                parameter_schema: dict[str, Any], defaults: dict[str, Any]) -> dict[str, Any]:
        if self.get_strategy(owner_id, strategy_id) is None:
            raise KeyError(strategy_id)
        with self.engine.begin() as connection:
            duplicate = connection.execute(text(
                "SELECT * FROM strategy_versions WHERE strategy_id=:id AND source_sha256=:hash"
            ), {"id": strategy_id, "hash": source_sha256}).mappings().one_or_none()
            if duplicate:
                return dict(duplicate)
            number = connection.execute(text(
                "SELECT COALESCE(MAX(version_number),0)+1 FROM strategy_versions WHERE strategy_id=:id"
            ), {"id": strategy_id}).scalar_one()
            version_id = str(uuid7())
            row = connection.execute(text(
                "INSERT INTO strategy_versions(strategy_version_id,strategy_id,version_number,source,source_sha256,"
                "parameter_schema,default_parameters,execution_mode,created_at_utc) VALUES(:vid,:sid,:number,:source,:hash,"
                "CAST(:schema AS json),CAST(:defaults AS json),'controlled',:now) RETURNING *"
            ), {"vid": version_id, "sid": strategy_id, "number": number, "source": source,
                "hash": source_sha256, "schema": json.dumps(parameter_schema),
                "defaults": json.dumps(defaults), "now": utcnow()}).mappings().one()
            connection.execute(text(
                "UPDATE strategies SET current_version_id=:vid,updated_at_utc=:now WHERE strategy_id=:sid"
            ), {"vid": version_id, "now": utcnow(), "sid": strategy_id})
        return dict(row)

    def get_strategy_version(self, owner_id: str, version_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT v.* FROM strategy_versions v JOIN strategies s ON s.strategy_id=v.strategy_id "
                "WHERE v.strategy_version_id=:id AND s.owner_id=:owner"
            ), {"id": version_id, "owner": owner_id}).mappings().one_or_none()
        return dict(row) if row else None

    def submit_task(self, owner_id: str, task_type: str, idempotency_key: str, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        digest = canonical_hash(payload)
        with self.engine.begin() as connection:
            existing = connection.execute(text(
                "SELECT * FROM tasks WHERE owner_id=:owner AND task_type=:type AND idempotency_key=:key"
            ), {"owner": owner_id, "type": task_type, "key": idempotency_key}).mappings().one_or_none()
            if existing:
                if existing["payload_sha256"] != digest:
                    raise ValueError("IDEMPOTENCY_CONFLICT")
                return dict(existing), False
            task_id, now = str(uuid7()), utcnow()
            row = connection.execute(text(
                "INSERT INTO tasks(task_id,owner_id,task_type,idempotency_key,payload_sha256,request_payload,status,phase,"
                "progress,cancel_requested,attempts,created_at_utc,updated_at_utc) VALUES(:id,:owner,:type,:key,:hash,"
                "CAST(:payload AS json),'queued','queued',0,false,0,:now,:now) RETURNING *"
            ), {"id": task_id, "owner": owner_id, "type": task_type, "key": idempotency_key, "hash": digest,
                "payload": json.dumps(payload), "now": now}).mappings().one()
            connection.execute(text(
                "INSERT INTO task_events(task_id,event_type,payload,created_at_utc) "
                "VALUES(:id,'task.queued',CAST(:payload AS json),:now)"
            ), {"id": task_id, "payload": json.dumps({"phase": "queued", "progress": 0}), "now": now})
        return dict(row), True

    def add_event(self, task_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "INSERT INTO task_events(task_id,event_type,payload,created_at_utc) "
                "VALUES(:id,:type,CAST(:payload AS json),:now) RETURNING *"
            ), {"id": task_id, "type": event_type, "payload": json.dumps(payload),
                "now": utcnow()}).mappings().one()
        return dict(row)

    def list_events(self, task_id: str, after: int, limit: int = 500) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(text(
                "SELECT * FROM task_events WHERE task_id=:id AND event_id>:after ORDER BY event_id LIMIT :limit"
            ), {"id": task_id, "after": after, "limit": limit}).mappings()
            return [dict(row) for row in rows]

    def get_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT * FROM tasks WHERE owner_id=:owner AND task_id=:id"
            ), {"owner": owner_id, "id": task_id}).mappings().one_or_none()
        return dict(row) if row else None

    def list_tasks(
        self, owner_id: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        with self.engine.connect() as connection:
            rows = [dict(row) for row in connection.execute(text(
                "SELECT * FROM tasks WHERE owner_id=:owner ORDER BY created_at_utc DESC "
                "LIMIT :limit OFFSET :offset"
            ), {"owner": owner_id, "limit": limit, "offset": offset}).mappings()]
            total = connection.execute(text(
                "SELECT COUNT(*) FROM tasks WHERE owner_id=:owner"
            ), {"owner": owner_id}).scalar_one()
        return rows, int(total)

    def cancel_task(self, owner_id: str, task_id: str) -> dict[str, Any] | None:
        current = self.get_task(owner_id, task_id)
        if current is None:
            return None
        if current["status"] in TERMINAL_TASK_STATES:
            raise ValueError("TASK_TERMINAL")
        status = "cancelled" if current["status"] == "queued" else "cancelling"
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "UPDATE tasks SET cancel_requested=true,status=:status,phase=:status,updated_at_utc=:now,"
                "completed_at_utc=CASE WHEN :status='cancelled' THEN :now ELSE completed_at_utc END "
                "WHERE task_id=:id RETURNING *"
            ), {"status": status, "now": utcnow(), "id": task_id}).mappings().one()
        self.add_event(task_id, f"task.{status}", {"phase": status, "progress": row["progress"]})
        return dict(row)

    def claim_task(self, worker_id: str, lease_seconds: int) -> dict[str, Any] | None:
        now = utcnow()
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "WITH candidate AS (SELECT task_id FROM tasks WHERE status='queued' OR "
                "(status IN ('claimed','running') AND lease_expires_at_utc<:now) ORDER BY created_at_utc "
                "FOR UPDATE SKIP LOCKED LIMIT 1) UPDATE tasks t SET status='claimed',phase='claimed',lease_owner=:worker,"
                "lease_expires_at_utc=:expires,heartbeat_at_utc=:now,attempts=attempts+1,updated_at_utc=:now "
                "FROM candidate WHERE t.task_id=candidate.task_id RETURNING t.*"
            ), {"worker": worker_id, "expires": now + timedelta(seconds=lease_seconds),
                "now": now}).mappings().one_or_none()
        if row:
            self.add_event(row["task_id"], "task.claimed", {"phase": "claimed", "progress": row["progress"]})
        return dict(row) if row else None

    def update_task(self, task_id: str, *, status: str | None = None, phase: str | None = None,
                    progress: int | None = None, error: dict[str, Any] | None = None,
                    experiment_id: str | None = None) -> dict[str, Any]:
        with self.engine.begin() as connection:
            current = connection.execute(text("SELECT * FROM tasks WHERE task_id=:id FOR UPDATE"),
                                         {"id": task_id}).mappings().one()
            values = {
                "id": task_id, "status": status or current["status"], "phase": phase or current["phase"],
                "progress": current["progress"] if progress is None else progress,
                "error": json.dumps(error) if error is not None else json.dumps(current["error"]),
                "experiment": experiment_id or current["experiment_id"], "now": utcnow(),
            }
            row = connection.execute(text(
                "UPDATE tasks SET status=CAST(:status AS varchar),phase=CAST(:phase AS varchar),"
                "progress=:progress,error=CAST(:error AS json),"
                "experiment_id=:experiment,updated_at_utc=:now,completed_at_utc=CASE WHEN "
                "CAST(:status AS varchar) IN "
                "('completed'::varchar,'failed'::varchar,'cancelled'::varchar) THEN :now "
                "ELSE completed_at_utc END WHERE task_id=:id RETURNING *"
            ), values).mappings().one()
        return dict(row)

    def heartbeat_task(self, task_id: str, worker_id: str, lease_seconds: int) -> bool:
        now = utcnow()
        with self.engine.begin() as connection:
            result = connection.execute(text(
                "UPDATE tasks SET heartbeat_at_utc=:now,lease_expires_at_utc=:expires,updated_at_utc=:now "
                "WHERE task_id=:id AND lease_owner=:worker AND status NOT IN ('completed','failed','cancelled')"
            ), {"now": now, "expires": now + timedelta(seconds=lease_seconds),
                "id": task_id, "worker": worker_id})
            return bool(result.rowcount)

    def requeue_task(self, task_id: str, error: dict[str, Any]) -> None:
        with self.engine.begin() as connection:
            connection.execute(text(
                "UPDATE tasks SET status='queued',phase='queued',error=CAST(:error AS json),"
                "lease_owner=NULL,lease_expires_at_utc=NULL,heartbeat_at_utc=NULL,updated_at_utc=:now "
                "WHERE task_id=:id"
            ), {"error": json.dumps(error), "now": utcnow(), "id": task_id})
        self.add_event(task_id, "task.retrying", {"phase": "queued", "error": error})

    def list_versions(self) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(text(
                "SELECT data_version,dataset,status,row_count,created_at_utc,published_at_utc,manifest "
                "FROM dataset_versions WHERE status='published' ORDER BY created_at_utc DESC LIMIT 200"
            )).mappings()]

    def list_snapshots(self) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(text(
                "SELECT data_snapshot_id,status,start_date,end_date,created_at_utc,manifest "
                "FROM data_snapshots WHERE status='published' ORDER BY created_at_utc DESC LIMIT 200"
            )).mappings()]

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT * FROM data_snapshots WHERE data_snapshot_id=:id AND status='published'"
            ), {"id": snapshot_id}).mappings().one_or_none()
        return dict(row) if row else None

    def snapshot_instruments(self, snapshot_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(text(
                "SELECT DISTINCT i.instrument_id,i.asset_type,i.name,i.is_st,"
                "ii.exchange,ii.local_code "
                "FROM data_snapshot_members sm JOIN dataset_versions dv ON dv.data_version=sm.data_version "
                "JOIN instruments i ON true LEFT JOIN instrument_identifiers ii ON ii.instrument_id=i.instrument_id "
                "WHERE sm.data_snapshot_id=:id AND sm.dataset='instruments' ORDER BY ii.exchange,ii.local_code"
            ), {"id": snapshot_id}).mappings()]

    def list_experiments(
        self, owner_id: str, *, limit: int = 50, offset: int = 0,
        data_snapshot_id: str | None = None, strategy_version_id: str | None = None,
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
            rows = [dict(row) for row in connection.execute(text(
                f"SELECT e.* FROM experiments e JOIN tasks t ON t.task_id=e.task_id "
                f"WHERE {where} ORDER BY e.created_at_utc DESC LIMIT :limit OFFSET :offset"
            ), params).mappings()]
            total = connection.execute(text(
                f"SELECT COUNT(*) FROM experiments e JOIN tasks t ON t.task_id=e.task_id "
                f"WHERE {where}"
            ), {key: value for key, value in params.items() if key not in {"limit", "offset"}}).scalar_one()
        return rows, int(total)

    def get_experiment(self, owner_id: str, experiment_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT e.* FROM experiments e JOIN tasks t ON t.task_id=e.task_id "
                "WHERE t.owner_id=:owner AND e.experiment_id=:id"
            ), {"owner": owner_id, "id": experiment_id}).mappings().one_or_none()
        return dict(row) if row else None

    def record_experiment_replay(self, replay: dict[str, Any]) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "INSERT INTO experiment_replays(replay_id,experiment_id,task_id,engine_version,"
                "producer_git_sha,producer_code_hash,expected_hash,replay_hash,hash_matched,"
                "ran_at_utc,details) VALUES(:replay,:experiment,:task,:engine,:git,:code,:expected,:hash,"
                ":matched,:ran,CAST(:details AS json)) RETURNING *"
            ), {"replay": replay["replay_id"], "experiment": replay["experiment_id"],
                "task": replay["task_id"], "engine": replay["engine_version"],
                "git": replay["producer_git_sha"], "code": replay["producer_code_hash"],
                "expected": replay["expected_hash"], "hash": replay["replay_hash"],
                "matched": replay["hash_matched"], "ran": replay["ran_at_utc"],
                "details": json.dumps(replay.get("details", {}))}).mappings().one()
        return dict(row)

    def list_experiment_replays(self, experiment_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(text(
                "SELECT * FROM experiment_replays WHERE experiment_id=:id "
                "ORDER BY ran_at_utc DESC"
            ), {"id": experiment_id}).mappings()]

    def record_archive_attempt(
        self, experiment_id: str, target: str, status: str, details: dict[str, Any]
    ) -> dict[str, Any]:
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "INSERT INTO experiment_archive_attempts(archive_attempt_id,experiment_id,target,"
                "status,details,created_at_utc) VALUES(:aid,:id,:target,:status,CAST(:details AS json),:now) "
                "RETURNING *"
            ), {"aid": str(uuid7()), "id": experiment_id, "target": target, "status": status,
                "details": json.dumps(details), "now": utcnow()}).mappings().one()
        return dict(row)

    def list_archive_attempts(self, experiment_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(text(
                "SELECT * FROM experiment_archive_attempts WHERE experiment_id=:id "
                "ORDER BY created_at_utc DESC"
            ), {"id": experiment_id}).mappings()]

    def latest_archive_attempt(self, experiment_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = connection.execute(text(
                "SELECT * FROM experiment_archive_attempts WHERE experiment_id=:id "
                "ORDER BY created_at_utc DESC LIMIT 1"
            ), {"id": experiment_id}).mappings().one_or_none()
        return dict(row) if row else None

    def save_experiment(self, task_id: str, strategy_version_id: str, data_snapshot_id: str,
                        benchmark_id: str, result: dict[str, Any], relative_path: str,
                        presentation_manifest: dict[str, Any], artifacts: list[dict[str, Any]],
                        provenance: dict[str, str] | None = None) -> dict[str, Any]:
        provenance = provenance or {}
        now = utcnow()
        with self.engine.begin() as connection:
            row = connection.execute(text(
                "INSERT INTO experiments(experiment_id,task_id,strategy_version_id,data_snapshot_id,"
                "benchmark_instrument_id,deterministic_result_hash,metrics,artifact_relative_path,"
                "presentation_manifest,status,engine_version,producer_git_sha,producer_code_hash,"
                "environment_lock_sha256,created_at_utc) VALUES(:id,:task,:strategy,:snapshot,:benchmark,:hash,"
                "CAST(:metrics AS json),:path,CAST(:manifest AS json),'completed',:engine,:git,:code,:lock,:now) "
                "ON CONFLICT (experiment_id) DO NOTHING RETURNING *"
            ), {"id": result["experiment_id"], "task": task_id, "strategy": strategy_version_id,
                "snapshot": data_snapshot_id, "benchmark": benchmark_id,
                "hash": result["deterministic_result_hash"], "metrics": json.dumps(result["metrics"]),
                "path": relative_path, "manifest": json.dumps(presentation_manifest),
                "engine": provenance.get("engine_version", "unknown"),
                "git": provenance.get("producer_git_sha", "unknown"),
                "code": provenance.get("producer_code_hash", "unknown"),
                "lock": provenance.get("environment_lock_sha256", "unknown"), "now": now}).mappings().one_or_none()
            if row is None:
                existing = connection.execute(text(
                    "SELECT * FROM experiments WHERE experiment_id=:id"
                ), {"id": result["experiment_id"]}).mappings().one()
                if existing["deterministic_result_hash"] != result["deterministic_result_hash"]:
                    raise ValueError("EXPERIMENT_HASH_CONFLICT")
                row = existing
            for artifact in artifacts:
                connection.execute(text(
                    "INSERT INTO experiment_artifacts(artifact_id,experiment_id,kind,relative_path,sha256,row_count,schema_metadata) "
                    "VALUES(:aid,:eid,:kind,:path,:hash,:rows,CAST(:schema AS json)) "
                    "ON CONFLICT (experiment_id, kind) DO NOTHING"
                ), {"aid": str(uuid7()), "eid": result["experiment_id"], **artifact,
                    "schema": json.dumps(artifact.get("schema_metadata", {}))})
            connection.execute(text(
                "UPDATE tasks SET status='completed',phase='completed',progress=100,experiment_id=:eid,"
                "updated_at_utc=:now,completed_at_utc=:now WHERE task_id=:task"
            ), {"eid": result["experiment_id"], "now": now, "task": task_id})
            connection.execute(text(
                "INSERT INTO task_events(task_id,event_type,payload,created_at_utc) VALUES(:task,'task.completed',"
                "CAST(:payload AS json),:now)"
            ), {"task": task_id, "payload": json.dumps({"phase": "completed", "progress": 100,
                 "experiment_id": result["experiment_id"]}), "now": now})
        return dict(row)
