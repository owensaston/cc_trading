"""Public data-provider and canonical record contracts."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Exchange(StrEnum):
    SSE = "SSE"
    SZSE = "SZSE"
    BSE = "BSE"


class AssetType(StrEnum):
    EQUITY = "equity"
    ETF = "etf"


class DatasetName(StrEnum):
    INSTRUMENTS = "instruments"
    TRADE_CALENDAR = "trade_calendar"
    DAILY_BARS = "daily_bars"
    ADJUSTMENT_FACTORS = "adjustment_factors"
    TRADING_STATUS = "trading_status"
    PRICE_LIMITS = "price_limits"
    ADJUSTED_DAILY_BARS = "adjusted_daily_bars"
    CORPORATE_ACTIONS = "corporate_actions"


class QualitySeverity(StrEnum):
    WARNING = "warning"
    ERROR = "error"
    FATAL = "fatal"


class ProviderErrorCode(StrEnum):
    UNSUPPORTED_CAPABILITY = "UNSUPPORTED_CAPABILITY"
    UNSUPPORTED_COVERAGE = "UNSUPPORTED_COVERAGE"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    SCHEMA_CHANGED = "SCHEMA_CHANGED"
    INVALID_RESPONSE = "INVALID_RESPONSE"


class ProviderError(RuntimeError):
    """A structured boundary error safe to surface without provider credentials."""

    def __init__(
        self,
        code: ProviderErrorCode,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.details = details or {}


class Capability(BaseModel):
    model_config = ConfigDict(frozen=True)

    dataset: DatasetName
    supported: bool
    exchanges: tuple[Exchange, ...] = ()
    asset_types: tuple[AssetType, ...] = ()
    min_date: date | None = None
    max_date: date | None = None
    limitation: str | None = None


class ProviderCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    provider_id: str
    capabilities: tuple[Capability, ...]
    enabled: bool = True
    disabled_reason: str | None = None

    def require(self, dataset: DatasetName, *, end_date: date | None = None) -> Capability:
        capability = next((item for item in self.capabilities if item.dataset == dataset), None)
        if capability is None or not capability.supported:
            raise ProviderError(
                ProviderErrorCode.UNSUPPORTED_CAPABILITY,
                f"Provider {self.provider_id} does not support {dataset.value}.",
            )
        if (
            end_date is not None
            and capability.max_date is not None
            and end_date > capability.max_date
        ):
            raise ProviderError(
                ProviderErrorCode.UNSUPPORTED_COVERAGE,
                f"Requested end date exceeds {self.provider_id} coverage.",
                details={"max_date": capability.max_date.isoformat()},
            )
        return capability


class InstrumentRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_code: str = Field(pattern=r"^\d{6}$")
    exchange: Exchange
    asset_type: AssetType
    instrument_id: str | None = None


class InstrumentRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_code: str
    name: str
    exchange: Exchange
    asset_type: AssetType
    listed_date: date | None = None
    delisted_date: date | None = None
    is_st: bool = False


class TradeCalendarRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    exchange: Exchange
    trade_date: date
    is_open: bool = True


class DailyBarSourceRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_code: str
    exchange: Exchange
    asset_type: AssetType
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    prev_close: Decimal | None = None
    volume: Decimal
    turnover: Decimal
    volume_unit: Literal["lots", "shares"]
    source_revision: str | None = None


class AdjustmentFactorRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_code: str
    exchange: Exchange
    effective_date: date
    factor: Decimal
    factor_type: Literal["qfq", "hfq"]


class TradingStatusRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_code: str
    exchange: Exchange
    asset_type: AssetType
    trade_date: date
    status: Literal["trading", "suspended", "unknown"]


class PriceLimitRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_code: str
    exchange: Exchange
    asset_type: AssetType
    trade_date: date
    upper_limit: Decimal
    lower_limit: Decimal
    rule_version: str


class CorporateActionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    local_code: str
    exchange: Exchange
    asset_type: AssetType
    effective_date: date
    action_type: Literal["cash_dividend", "share_ratio"]
    cash_per_share: Decimal | None = None
    share_ratio: Decimal | None = None


class DataTaskRequest(BaseModel):
    """Canonical request identity created before any provider side effect."""

    model_config = ConfigDict(frozen=True)

    provider_id: str
    dataset: DatasetName
    start_date: date | None = None
    end_date: date | None = None
    exchange: Exchange | None = None
    instruments: tuple[str, ...] = ()
    parameters: dict[str, str] = Field(default_factory=dict)

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "dataset": self.dataset.value,
            "start_date": self.start_date.isoformat() if self.start_date else None,
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "exchange": self.exchange.value if self.exchange else None,
            "instruments": sorted(self.instruments),
            "parameters": {key: self.parameters[key] for key in sorted(self.parameters)},
        }

    @property
    def request_key(self) -> str:
        payload = json.dumps(
            self.canonical_payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()


class DataBatch[RecordT: BaseModel](BaseModel):
    model_config = ConfigDict(frozen=True)

    provider_id: str
    dataset: DatasetName
    endpoint: str
    requested_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    received_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    request_parameters: dict[str, str] = Field(default_factory=dict)
    source_schema_fingerprint: str
    records: tuple[RecordT, ...]
    raw_records: tuple[dict[str, Any], ...] = ()
    task_id: str | None = None
    segment_id: str | None = None
    warnings: tuple[str, ...] = ()


class QualityFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    rule: str
    severity: QualitySeverity
    message: str
    row_key: str | None = None


class QualityReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    result: Literal["passed", "failed"]
    findings: tuple[QualityFinding, ...]
    row_count: int
    content_fingerprint: str
    survivorship_bias_status: Literal["unresolved", "resolved"] = "unresolved"

    @property
    def publishable(self) -> bool:
        return not any(
            item.severity in {QualitySeverity.ERROR, QualitySeverity.FATAL}
            for item in self.findings
        )


class PublishedFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    relative_path: str
    sha256: str
    row_count: int
    size_bytes: int


class DatasetManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    manifest_schema_version: Literal["1.0"] = "1.0"
    dataset: DatasetName
    data_version: str
    status: Literal["published", "quarantined"]
    source: tuple[str, ...]
    source_query_window: dict[str, str]
    canonical_schema_version: str
    created_at_utc: datetime
    published_at_utc: datetime | None
    producer_git_sha: str
    producer_code_hash: str
    row_count: int
    instrument_count: int
    min_trade_date: date | None
    max_trade_date: date | None
    files: tuple[PublishedFile, ...]
    quality_report: QualityReport
    supersedes_version_id: str | None = None
    archive_status: Literal["not_configured", "pending", "archived", "failed"]
    request_key: str = "legacy"
    series_key: str = "legacy"
    publication_fingerprint: str = "legacy"
    survivorship_bias_status: Literal["unresolved", "resolved"] = "unresolved"


class SnapshotMember(BaseModel):
    model_config = ConfigDict(frozen=True)

    dataset: DatasetName
    data_version: str
    manifest_relative_path: str
    manifest_sha256: str
    min_trade_date: date | None = None
    max_trade_date: date | None = None


class DataSnapshotManifest(BaseModel):
    model_config = ConfigDict(frozen=True)

    snapshot_schema_version: Literal["1.0"] = "1.0"
    data_snapshot_id: str
    status: Literal["published"] = "published"
    created_at_utc: datetime
    start_date: date
    end_date: date
    members: tuple[SnapshotMember, ...]
    survivorship_bias_status: Literal["unresolved", "resolved"] = "unresolved"
    warnings: tuple[str, ...] = ()
    quality_status: Literal["unknown", "passed", "warning", "blocked"] = "unknown"
    reconciliation_status: Literal["unknown", "passed", "warning", "blocked"] = "unknown"
    critical_conflict_count: int = 0
    warning_count: int = 0
    quality_report_hash: str | None = None


class DataReconciliationFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    finding_id: str
    reconciliation_id: str
    row_key: str
    field: str
    severity: Literal["critical", "warning"]
    primary_value: str | None = None
    secondary_value: str | None = None
    message: str


class DataReconciliationRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    reconciliation_id: str
    dataset: DatasetName
    start_date: date
    end_date: date
    primary_version_id: str
    secondary_version_id: str
    primary_manifest_sha256: str
    secondary_manifest_sha256: str
    rules_version: str = "exact-decimal-v1"
    compared_row_count: int = 0
    critical_conflict_count: int = 0
    warning_count: int = 0
    result_sha256: str
    status: Literal["passed", "blocked", "warning"]
    created_at_utc: datetime
    findings: tuple[DataReconciliationFinding, ...] = ()
