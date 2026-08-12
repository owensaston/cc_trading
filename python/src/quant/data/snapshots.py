"""Immutable, hash-locked collections of dataset versions used by backtests."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, Literal, cast

from uuid6 import uuid7

from quant.data.metadata import MetadataRepository
from quant.data.models import (
    DatasetManifest,
    DatasetName,
    DataSnapshotManifest,
    SnapshotMember,
)
from quant.data.storage import atomic_replace, canonical_json_bytes, sha256_file

REQUIRED_SNAPSHOT_DATASETS: Final[frozenset[DatasetName]] = frozenset(
    {
        DatasetName.INSTRUMENTS,
        DatasetName.TRADE_CALENDAR,
        DatasetName.DAILY_BARS,
        DatasetName.ADJUSTED_DAILY_BARS,
    }
)

# Market-state datasets are enhancement-only for research snapshots: live
# providers do not publish them yet, so they must not block snapshot creation.
# The native backtest portal still requires the full six-member set.
# corporate_actions is accepted but never coverage-checked (event-dated rows).
OPTIONAL_SNAPSHOT_DATASETS: Final[frozenset[DatasetName]] = frozenset(
    {
        DatasetName.TRADING_STATUS,
        DatasetName.PRICE_LIMITS,
    }
)


class DataSnapshotService:
    def __init__(self, root: Path, repository: MetadataRepository) -> None:
        self.root = root.resolve()
        self.repository = repository

    def create(
        self,
        versions: dict[DatasetName, str],
        *,
        start_date: date,
        end_date: date,
        snapshot_id: str | None = None,
        quality_status: str = "unknown",
        reconciliation_status: str = "unknown",
        critical_conflict_count: int = 0,
        warning_count: int = 0,
        quality_report_hash: str | None = None,
    ) -> DataSnapshotManifest:
        missing = REQUIRED_SNAPSHOT_DATASETS - versions.keys()
        if missing:
            names = ", ".join(sorted(item.value for item in missing))
            raise ValueError(f"Snapshot is missing required datasets: {names}.")
        if start_date > end_date:
            raise ValueError("Snapshot start_date must be <= end_date.")

        members: list[SnapshotMember] = []
        warnings: set[str] = set()
        for dataset, version_id in sorted(versions.items(), key=lambda item: item[0].value):
            manifest = self.repository.get(version_id)
            self._validate_member(dataset, manifest, start_date, end_date)
            assert manifest is not None
            relative = self._manifest_relative_path(manifest)
            path = self.root / relative
            hash_path = path.with_name("manifest.sha256")
            if not path.is_file() or not hash_path.is_file():
                raise ValueError(f"Manifest files are missing for {version_id}.")
            expected = hash_path.read_text(encoding="ascii").split()[0]
            actual = sha256_file(path)
            if expected != actual:
                raise ValueError(f"Manifest hash mismatch for {version_id}.")
            warnings.update(item.message for item in manifest.quality_report.findings)
            members.append(
                SnapshotMember(
                    dataset=dataset,
                    data_version=version_id,
                    manifest_relative_path=relative.as_posix(),
                    manifest_sha256=actual,
                    min_trade_date=manifest.min_trade_date,
                    max_trade_date=manifest.max_trade_date,
                )
            )

        snapshot = DataSnapshotManifest(
            data_snapshot_id=snapshot_id or str(uuid7()),
            created_at_utc=datetime.now(UTC),
            start_date=start_date,
            end_date=end_date,
            members=tuple(members),
            warnings=tuple(sorted(warnings)),
            quality_status=cast(
                Literal["unknown", "passed", "warning", "blocked"], quality_status
            ),
            reconciliation_status=cast(
                Literal["unknown", "passed", "warning", "blocked"], reconciliation_status
            ),
            critical_conflict_count=critical_conflict_count, warning_count=warning_count,
            quality_report_hash=quality_report_hash,
        )
        directory = self.root / "snapshots" / f"snapshot={snapshot.data_snapshot_id}"
        staging = self.root / "staging" / f"snapshot={snapshot.data_snapshot_id}"
        staging.mkdir(parents=True, exist_ok=False)
        payload = canonical_json_bytes(json.loads(snapshot.model_dump_json()))
        (staging / "manifest.json").write_bytes(payload)
        (staging / "manifest.sha256").write_text(
            hashlib.sha256(payload).hexdigest() + "  manifest.json\n", encoding="ascii"
        )
        directory.parent.mkdir(parents=True, exist_ok=True)
        atomic_replace(staging, directory)
        try:
            self.repository.save_snapshot(snapshot)
        except Exception:
            # The directory is intentionally left as an orphan for retention cleanup.
            raise
        return snapshot

    def approve_reconciliation(
        self, snapshot: DataSnapshotManifest, report: object
    ) -> DataSnapshotManifest:
        """Create a new immutable snapshot revision after a passed reconciliation."""

        status = getattr(report, "status", None)
        if status not in {"passed", "warning"}:
            raise ValueError("DATA_RECONCILIATION_BLOCKED")
        report_dataset = getattr(report, "dataset", None)
        member_versions = {
            member.data_version: member.dataset for member in snapshot.members
        }
        primary_version = getattr(report, "primary_version_id", "")
        if (
            report_dataset not in member_versions.values()
            or primary_version not in member_versions
            or member_versions[primary_version] != report_dataset
        ):
            raise ValueError("DATA_RECONCILIATION_SNAPSHOT_MISMATCH")
        revised = DataSnapshotManifest(
            data_snapshot_id=str(uuid7()), created_at_utc=datetime.now(UTC),
            start_date=snapshot.start_date, end_date=snapshot.end_date, members=snapshot.members,
            survivorship_bias_status=snapshot.survivorship_bias_status, warnings=snapshot.warnings,
            quality_status="passed" if status == "passed" else "warning",
            reconciliation_status="passed" if status == "passed" else "warning",
            critical_conflict_count=int(getattr(report, "critical_conflict_count", 0)),
            warning_count=int(getattr(report, "warning_count", 0)),
            quality_report_hash=str(getattr(report, "result_sha256", "")),
        )
        directory = self.root / "snapshots" / f"snapshot={revised.data_snapshot_id}"
        staging = self.root / "staging" / f"snapshot={revised.data_snapshot_id}"
        staging.mkdir(parents=True, exist_ok=False)
        payload = canonical_json_bytes(json.loads(revised.model_dump_json()))
        (staging / "manifest.json").write_bytes(payload)
        (staging / "manifest.sha256").write_text(
            hashlib.sha256(payload).hexdigest() + "  manifest.json\n", encoding="ascii"
        )
        directory.parent.mkdir(parents=True, exist_ok=True)
        atomic_replace(staging, directory)
        self.repository.save_snapshot(revised)
        del report_dataset
        return revised

    def verify(self, snapshot: DataSnapshotManifest) -> list[str]:
        errors: list[str] = []
        directory = self.root / "snapshots" / f"snapshot={snapshot.data_snapshot_id}"
        path = directory / "manifest.json"
        digest_path = directory / "manifest.sha256"
        if not path.is_file() or not digest_path.is_file():
            errors.append("missing:snapshot_manifest")
        elif sha256_file(path) != digest_path.read_text(encoding="ascii").split()[0]:
            errors.append("hash:snapshot_manifest")
        else:
            try:
                on_disk = DataSnapshotManifest.model_validate_json(
                    path.read_text(encoding="utf-8")
                )
                if on_disk != snapshot:
                    errors.append("identity:snapshot_manifest")
            except ValueError:
                errors.append("schema:snapshot_manifest")
        member_datasets = [member.dataset for member in snapshot.members]
        if (
            not REQUIRED_SNAPSHOT_DATASETS.issubset(member_datasets)
            or len(member_datasets) != len(set(member_datasets))
        ):
            errors.append("members:required_or_unique")
        for member in snapshot.members:
            member_path = self.root / member.manifest_relative_path
            if not member_path.is_file():
                errors.append(f"missing:{member.manifest_relative_path}")
            elif sha256_file(member_path) != member.manifest_sha256:
                errors.append(f"hash:{member.manifest_relative_path}")
            try:
                self._validate_member(
                    member.dataset,
                    self.repository.get(member.data_version),
                    snapshot.start_date,
                    snapshot.end_date,
                )
            except ValueError:
                errors.append(f"state:{member.data_version}")
        return errors

    @staticmethod
    def _validate_member(
        dataset: DatasetName,
        manifest: DatasetManifest | None,
        start_date: date,
        end_date: date,
    ) -> None:
        if manifest is None or manifest.dataset != dataset:
            raise ValueError(f"Version is not a {dataset.value} dataset.")
        if manifest.status != "published" or not manifest.quality_report.publishable:
            raise ValueError(f"Version {manifest.data_version} is not published and usable.")
        if any(item.severity.value == "fatal" for item in manifest.quality_report.findings):
            raise ValueError(f"Version {manifest.data_version} contains a fatal finding.")
        coverage_datasets = (REQUIRED_SNAPSHOT_DATASETS | OPTIONAL_SNAPSHOT_DATASETS) - {
            DatasetName.INSTRUMENTS
        }
        if dataset in coverage_datasets:
            if manifest.min_trade_date is None or manifest.max_trade_date is None:
                raise ValueError(
                    f"Version {manifest.data_version} has no provable date coverage."
                )
            if manifest.min_trade_date > start_date:
                raise ValueError(
                    f"Version {manifest.data_version} starts after the snapshot window."
                )
            if manifest.max_trade_date < end_date:
                raise ValueError(
                    f"Version {manifest.data_version} ends before the snapshot window."
                )

    @staticmethod
    def _manifest_relative_path(manifest: DatasetManifest) -> Path:
        return (
            Path("manifests")
            / f"dataset={manifest.dataset.value}"
            / f"version={manifest.data_version}"
            / "manifest.json"
        )
