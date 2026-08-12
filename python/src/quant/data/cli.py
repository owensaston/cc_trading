"""Manual milestone-2 data operations."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal, cast

import pyarrow as pa
import pyarrow.parquet as pq
import typer
from sqlalchemy import text

from quant.config import Settings, get_settings
from quant.data.derivation import derive_adjusted_daily_bars
from quant.data.fixture_registry import register_m3_fixture
from quant.data.market_state import (
    RULE_CN_2024_V1,
    derive_price_limits,
    derive_trading_status,
    infer_adjustment_factors,
)
from quant.data.metadata import SqlAlchemyMetadataRepository
from quant.data.models import (
    AssetType,
    DataBatch,
    DatasetManifest,
    DatasetName,
    DataTaskRequest,
    Exchange,
    InstrumentRef,
    ProviderError,
)
from quant.data.normalization import content_fingerprint, quantize_price
from quant.data.pipeline import DataIngestionService
from quant.data.provider_timeout import run_with_hard_timeout
from quant.data.providers import AkshareProvider, TushareProvider
from quant.data.quality import validate_table
from quant.data.reconciliation import reconcile_versions
from quant.data.schemas import schema_for
from quant.data.segmented_collection import SegmentedCollector
from quant.data.snapshots import DataSnapshotService
from quant.data.storage import DataLakePublisher

app = typer.Typer(help="Collect, validate, publish and verify market-data versions.")
snapshot_app = typer.Typer(help="Create and inspect immutable backtest data snapshots.")
app.add_typer(snapshot_app, name="snapshot")


@app.command("reconcile")
def reconcile_command(
    dataset: Annotated[DatasetName, typer.Option("--dataset")],
    primary_version: Annotated[str, typer.Option("--primary-version")],
    secondary_version: Annotated[str, typer.Option("--secondary-version")],
    start_date: Annotated[str, typer.Option("--start-date")],
    end_date: Annotated[str, typer.Option("--end-date")],
) -> None:
    """Compare two immutable provider versions using exact normalized values."""

    settings, repository, _ = _runtime()
    report = reconcile_versions(
        settings.local_data_root,
        repository,
        dataset=dataset,
        primary_version_id=primary_version,
        secondary_version_id=secondary_version,
        start_date=_parse_date(start_date, "--start-date"),
        end_date=_parse_date(end_date, "--end-date"),
    )
    repository.save_reconciliation(report)
    typer.echo(report.model_dump_json(indent=2))
    if report.status == "blocked":
        raise typer.Exit(code=2)


@app.command("register-m3-fixture")
def register_m3_fixture_command(
    data_root: Annotated[Path, typer.Option("--data-root")],
    confirm: Annotated[bool, typer.Option("--confirm-engineering-fixture")] = False,
) -> None:
    """Register the fixed offline engineering snapshot for M4 research-loop testing."""

    if not confirm:
        raise typer.BadParameter(
            "Pass --confirm-engineering-fixture to acknowledge this is test data, "
            "not research evidence."
        )
    payload = register_m3_fixture(get_settings().database_url, data_root)
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


def _runtime() -> tuple[Settings, SqlAlchemyMetadataRepository, DataLakePublisher]:
    settings = get_settings()
    repository = SqlAlchemyMetadataRepository(settings.database_url)
    publisher = DataLakePublisher(
        settings.local_data_root,
        repository,
        nas_root=settings.nas_archive_root,
        target_rows=settings.parquet_target_rows,
    )
    return settings, repository, publisher


def _parse_instrument(value: str) -> InstrumentRef:
    try:
        code_exchange, asset_type = value.split(":", 1)
        code, exchange = code_exchange.split(".", 1)
        return InstrumentRef(
            local_code=code,
            exchange=Exchange(exchange.upper()),
            asset_type=AssetType(asset_type.lower()),
        )
    except (ValueError, KeyError) as error:
        raise typer.BadParameter(
            "Use CODE.EXCHANGE:ASSET_TYPE, for example 600000.SSE:equity."
        ) from error


def _parse_date(value: str | None, option: str) -> date:
    if value is None:
        raise typer.BadParameter(f"{option} is required.")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise typer.BadParameter(f"{option} must use YYYY-MM-DD.") from error


@app.command()
def doctor() -> None:
    """Validate local roots, database connectivity and provider capability state."""

    settings, repository, _ = _runtime()
    settings.local_data_root.mkdir(parents=True, exist_ok=True)
    with repository.engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    capabilities = {
        "local_data_root": str(settings.local_data_root.resolve()),
        "nas_archive_root": (
            str(settings.nas_archive_root.resolve())
            if settings.nas_archive_root is not None
            else "disabled"
        ),
        "database": "ok",
        "akshare": AkshareProvider().capabilities().model_dump(mode="json"),
        "tushare": TushareProvider(settings.tushare_token).capabilities().model_dump(mode="json"),
    }
    typer.echo(json.dumps(capabilities, ensure_ascii=False, indent=2))


@app.command("smoke-akshare")
def smoke_akshare() -> None:
    """Run the non-blocking fixed-window AKShare acceptance probe."""

    settings = get_settings()
    provider = AkshareProvider(
        max_retries=settings.provider_max_retries,
        rate_limit_seconds=settings.provider_rate_limit_seconds,
        socket_timeout_seconds=settings.provider_timeout_seconds,
    )
    refs = [
        _parse_instrument("600000.SSE:equity"),
        _parse_instrument("000001.SZSE:equity"),
        _parse_instrument("510300.SSE:etf"),
    ]
    try:
        batch = run_with_hard_timeout(
            provider.get_daily_bars,
            settings.provider_timeout_seconds,
            refs,
            date(2024, 1, 2),
            date(2024, 1, 31),
        )
    except ProviderError as error:
        typer.echo(
            json.dumps(
                {
                    "status": "unavailable",
                    "code": error.code.value,
                    "retryable": error.retryable,
                    "message": str(error),
                },
                ensure_ascii=False,
                indent=2,
            ),
            err=True,
        )
        raise typer.Exit(code=2) from error
    typer.echo(
        json.dumps(
            {
                "status": "ok",
                "records": len(batch.records),
                "instruments": sorted({item.local_code for item in batch.records}),
                "start_date": "2024-01-02",
                "end_date": "2024-01-31",
            },
            ensure_ascii=False,
            indent=2,
        )
    )


@app.command()
def ingest(
    dataset: Annotated[DatasetName, typer.Option("--dataset")],
    provider: Annotated[str, typer.Option("--provider")] = "akshare",
    start_date: Annotated[str | None, typer.Option("--start-date")] = None,
    end_date: Annotated[str | None, typer.Option("--end-date")] = None,
    instrument: Annotated[list[str] | None, typer.Option("--instrument")] = None,
    exchange: Annotated[Exchange, typer.Option("--exchange")] = Exchange.SSE,
    factor_type: Annotated[str, typer.Option("--factor-type")] = "qfq",
) -> None:
    """Run a synchronous collect-to-publish operation."""

    settings, repository, publisher = _runtime()
    source: Any
    if provider == "akshare":
        source = AkshareProvider(
            max_retries=settings.provider_max_retries,
            rate_limit_seconds=settings.provider_rate_limit_seconds,
            factor_rate_limit_seconds=settings.factor_rate_limit_seconds,
            socket_timeout_seconds=settings.provider_timeout_seconds,
        )
    elif provider == "tushare":
        source = TushareProvider(
            settings.tushare_token,
            max_retries=settings.provider_max_retries,
            rate_limit_seconds=settings.provider_rate_limit_seconds,
            socket_timeout_seconds=settings.provider_timeout_seconds,
        )
    else:
        raise typer.BadParameter(f"Unknown provider: {provider}.")
    service = DataIngestionService(
        repository,
        publisher,
        warning_drop_ratio=settings.coverage_warning_drop_ratio,
        error_drop_ratio=settings.coverage_error_drop_ratio,
    )
    refs = [_parse_instrument(value) for value in instrument or []]
    start = _parse_date(start_date, "--start-date") if start_date is not None else None
    end = _parse_date(end_date, "--end-date") if end_date is not None else None
    task_request = DataTaskRequest(
        provider_id=provider,
        dataset=dataset,
        start_date=start,
        end_date=end,
        exchange=exchange,
        instruments=tuple(
            sorted(
                f"{item.local_code}.{item.exchange.value}:{item.asset_type.value}" for item in refs
            )
        ),
        parameters=(
            {"factor_type": factor_type} if dataset == DatasetName.ADJUSTMENT_FACTORS else {}
        ),
    )
    completed = repository.completed_version(task_request.request_key)
    if completed is not None:
        typer.echo(completed.model_dump_json(indent=2))
        return
    task_id = repository.begin_task(task_request)
    repository.update_task_status(task_id, "collecting")
    segmented = SegmentedCollector(repository, publisher, settings.provider_timeout_seconds)
    try:
        if dataset == DatasetName.INSTRUMENTS:
            batch: DataBatch[Any] = run_with_hard_timeout(
                source.get_instruments, settings.provider_timeout_seconds
            )
        elif dataset == DatasetName.TRADE_CALENDAR:
            checked_start = _parse_date(start_date, "--start-date")
            checked_end = _parse_date(end_date, "--end-date")
            batch = run_with_hard_timeout(
                source.get_trade_calendar,
                settings.provider_timeout_seconds,
                exchange,
                checked_start,
                checked_end,
            )
        elif dataset == DatasetName.DAILY_BARS:
            if not refs:
                raise typer.BadParameter(
                    "Daily-bar ingestion requires dates and at least one --instrument."
                )
            checked_start = _parse_date(start_date, "--start-date")
            checked_end = _parse_date(end_date, "--end-date")
            batch = segmented.collect(
                task_request,
                task_id,
                refs,
                checked_start,
                checked_end,
                source.get_daily_bars,
            )
        elif dataset == DatasetName.ADJUSTMENT_FACTORS:
            if not refs:
                raise typer.BadParameter(
                    "Factor ingestion requires dates and at least one --instrument."
                )
            checked_start = _parse_date(start_date, "--start-date")
            checked_end = _parse_date(end_date, "--end-date")
            if factor_type not in {"qfq", "hfq"}:
                raise typer.BadParameter("--factor-type must be qfq or hfq.")
            checked_factor_type = cast(Literal["qfq", "hfq"], factor_type)
            batch = segmented.collect(
                task_request,
                task_id,
                refs,
                checked_start,
                checked_end,
                source.get_adjustment_factors,
                factor_type=checked_factor_type,
            )
        else:
            raise typer.BadParameter(f"Live ingestion is not enabled for {dataset.value}.")
    except Exception:
        repository.finish_task(task_id, "failed", None, None)
        raise
    manifest = service.ingest(batch, request=task_request, task_id=task_id)
    typer.echo(manifest.model_dump_json(indent=2))
    if manifest.status != "published":
        raise typer.Exit(code=2)


@app.command("versions")
def versions(
    include_quarantined: Annotated[bool, typer.Option("--include-quarantined")] = False,
) -> None:
    """List registered immutable dataset versions."""

    _, repository, _ = _runtime()
    payload = [
        {
            "data_version": item.data_version,
            "dataset": item.dataset.value,
            "status": item.status,
            "rows": item.row_count,
            "archive_status": item.archive_status,
            "created_at_utc": item.created_at_utc.isoformat(),
        }
        for item in repository.list_versions(include_quarantined=include_quarantined)
    ]
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


@app.command()
def verify(version_id: Annotated[str, typer.Option("--version-id")]) -> None:
    """Verify every Parquet file against its immutable manifest."""

    _, repository, publisher = _runtime()
    manifest = repository.get(version_id)
    if manifest is None:
        raise typer.BadParameter("Unknown data version.")
    errors = publisher.verify(manifest)
    typer.echo(json.dumps({"version_id": version_id, "errors": errors}, indent=2))
    if errors:
        raise typer.Exit(code=2)


@app.command()
def archive(version_id: Annotated[str, typer.Option("--version-id")]) -> None:
    """Copy a published version to the configured NAS and verify hashes."""

    _, repository, publisher = _runtime()
    manifest = repository.get(version_id)
    if manifest is None:
        raise typer.BadParameter("Unknown data version.")
    if not publisher.archive(manifest):
        typer.echo("Archive is disabled or verification failed.", err=True)
        raise typer.Exit(code=2)
    typer.echo(f"Archived and verified {version_id}.")


@snapshot_app.command("create")
def snapshot_create(
    member: Annotated[list[str], typer.Option("--member")],
    start_date: Annotated[str, typer.Option("--start-date")],
    end_date: Annotated[str, typer.Option("--end-date")],
) -> None:
    """Create a snapshot from DATASET=VERSION members."""

    versions: dict[DatasetName, str] = {}
    for value in member:
        try:
            dataset_text, version_id = value.split("=", 1)
            versions[DatasetName(dataset_text)] = version_id
        except ValueError as error:
            raise typer.BadParameter("Use --member DATASET=VERSION.") from error
    settings, repository, _ = _runtime()
    snapshot = DataSnapshotService(settings.local_data_root, repository).create(
        versions,
        start_date=_parse_date(start_date, "--start-date"),
        end_date=_parse_date(end_date, "--end-date"),
    )
    typer.echo(snapshot.model_dump_json(indent=2))


@snapshot_app.command("show")
def snapshot_show(
    snapshot_id: Annotated[str, typer.Option("--snapshot-id")],
) -> None:
    """Print one registered snapshot."""

    _, repository, _ = _runtime()
    snapshot = repository.get_snapshot(snapshot_id)
    if snapshot is None:
        raise typer.BadParameter("Unknown data snapshot.")
    typer.echo(snapshot.model_dump_json(indent=2))


@snapshot_app.command("verify")
def snapshot_verify(
    snapshot_id: Annotated[str, typer.Option("--snapshot-id")],
) -> None:
    """Verify snapshot and member manifest hashes."""

    settings, repository, _ = _runtime()
    snapshot = repository.get_snapshot(snapshot_id)
    if snapshot is None:
        raise typer.BadParameter("Unknown data snapshot.")
    errors = DataSnapshotService(settings.local_data_root, repository).verify(snapshot)
    typer.echo(json.dumps({"snapshot_id": snapshot_id, "errors": errors}, indent=2))
    if errors:
        raise typer.Exit(code=2)


@app.command("derive-adjusted")
def derive_adjusted(
    daily_version: Annotated[str, typer.Option("--daily-version")],
    factor_version: Annotated[str, typer.Option("--factor-version")],
    policy: Annotated[str, typer.Option("--policy")] = "qfq",
) -> None:
    """Create immutable Gold adjusted bars from locked Silver versions."""

    if policy not in {"qfq", "hfq"}:
        raise typer.BadParameter("--policy must be qfq or hfq.")
    _, repository, publisher = _runtime()
    daily_manifest = repository.get(daily_version)
    factor_manifest = repository.get(factor_version)
    if daily_manifest is None or daily_manifest.dataset != DatasetName.DAILY_BARS:
        raise typer.BadParameter("--daily-version is not a daily-bars version.")
    if factor_manifest is None or factor_manifest.dataset != DatasetName.ADJUSTMENT_FACTORS:
        raise typer.BadParameter("--factor-version is not an adjustment-factor version.")
    daily_table = pa.concat_tables(
        [
            pq.ParquetFile(publisher.local_root / item.relative_path).read()
            for item in daily_manifest.files
        ]
    )
    factor_table = pa.concat_tables(
        [
            pq.ParquetFile(publisher.local_root / item.relative_path).read()
            for item in factor_manifest.files
        ]
    )
    checked_policy = cast(Literal["qfq", "hfq"], policy)
    table = derive_adjusted_daily_bars(
        daily_table,
        factor_table,
        adjustment_policy=checked_policy,
        source_data_version=daily_version,
        factor_data_version=factor_version,
    )
    fingerprint = content_fingerprint(table.to_pylist())
    quality = validate_table(DatasetName.ADJUSTED_DAILY_BARS, table, fingerprint)
    manifest = publisher.publish(
        dataset=DatasetName.ADJUSTED_DAILY_BARS,
        table=table,
        quality_report=quality,
        sources=("derived",),
        source_query_window={
            "daily_version": daily_version,
            "factor_version": factor_version,
            "policy": policy,
        },
        producer_git_sha=daily_manifest.producer_git_sha,
        producer_code_hash=daily_manifest.producer_code_hash,
    )
    typer.echo(manifest.model_dump_json(indent=2))


def _augment_missing_listings(
    repository: SqlAlchemyMetadataRepository,
    daily_table: pa.Table,
    instruments_table: pa.Table,
) -> pa.Table:
    """Synthesize listing rows for bar instruments missing from the instruments member.

    ETF instruments are not published by the AKShare instruments endpoint, so
    their listing window is bounded by the observed bar window. The synthetic
    rows carry source ``derived-listing`` so the derivation stays auditable.
    """

    from quant.data.schemas import schema_for

    known = {str(row["instrument_id"]) for row in instruments_table.to_pylist()}
    covered: dict[str, list[date]] = {}
    for row in daily_table.to_pylist():
        covered.setdefault(str(row["instrument_id"]), []).append(row["trade_date"])
    missing = sorted(set(covered) - known)
    if not missing:
        return instruments_table

    now = datetime.now(UTC)
    synthetic: list[dict[str, object]] = []
    for instrument_id in missing:
        dates = covered[instrument_id]
        identity = repository.identifier_for(instrument_id)
        if identity is None:
            continue
        synthetic.append({
            "instrument_id": instrument_id,
            "exchange": str(identity["exchange"]), "local_code": str(identity["local_code"]),
            "name": str(identity["local_code"]), "asset_type": str(identity["asset_type"]),
            "listed_date": identity["listed_date"] or min(dates),
            "delisted_date": identity["delisted_date"],
            "is_st": bool(identity["is_st"]),
            "source": "derived-listing", "ingested_at_utc": now,
        })
    if not synthetic:
        return instruments_table
    combined = pa.concat_tables([
        instruments_table,
        pa.Table.from_pylist(synthetic, schema=schema_for(DatasetName.INSTRUMENTS)),
    ])
    return combined


@app.command("derive-market-state")
def derive_market_state(
    daily_version: Annotated[str, typer.Option("--daily-version")],
    instruments_version: Annotated[str, typer.Option("--instruments-version")],
    calendar_versions: Annotated[list[str], typer.Option("--calendar-version")],
    rule_version: Annotated[str, typer.Option("--rule-version")] = "cn-2024-v1",
) -> None:
    """Create Gold price limits and trading status from locked Silver versions."""

    if rule_version != RULE_CN_2024_V1:
        raise typer.BadParameter(f"Only rule version {RULE_CN_2024_V1} is implemented.")
    if not calendar_versions:
        raise typer.BadParameter("At least one --calendar-version is required.")
    _, repository, publisher = _runtime()
    daily_manifest = repository.get(daily_version)
    instruments_manifest = repository.get(instruments_version)
    if daily_manifest is None or daily_manifest.dataset != DatasetName.DAILY_BARS:
        raise typer.BadParameter("--daily-version is not a daily-bars version.")
    if instruments_manifest is None or instruments_manifest.dataset != DatasetName.INSTRUMENTS:
        raise typer.BadParameter("--instruments-version is not an instruments version.")

    calendar_manifests: list[DatasetManifest] = []
    for version in calendar_versions:
        manifest = repository.get(version)
        if manifest is None or manifest.dataset != DatasetName.TRADE_CALENDAR:
            raise typer.BadParameter(
                f"--calendar-version {version} is not a trade-calendar version."
            )
        calendar_manifests.append(manifest)

    def load(manifest: DatasetManifest) -> pa.Table:
        return pa.concat_tables([
            pq.ParquetFile(publisher.local_root / item.relative_path).read()
            for item in manifest.files
        ])

    daily_table = load(daily_manifest)
    instruments_table = load(instruments_manifest)
    calendar_tables = [load(manifest) for manifest in calendar_manifests]
    calendar_table = (
        pa.concat_tables(calendar_tables) if len(calendar_tables) > 1 else calendar_tables[0]
    )

    instruments_table = _augment_missing_listings(
        repository, daily_table, instruments_table
    )

    for dataset, table in (
        (DatasetName.PRICE_LIMITS, derive_price_limits(
            daily_table, instruments_table, rule_version=rule_version
        )),
        (DatasetName.TRADING_STATUS, derive_trading_status(
            daily_table, instruments_table, calendar_table
        )),
    ):
        fingerprint = content_fingerprint(table.to_pylist())
        quality = validate_table(dataset, table, fingerprint)
        manifest = publisher.publish(
            dataset=dataset,
            table=table,
            quality_report=quality,
            sources=("derived",),
            source_query_window={
                "daily_version": daily_version,
                "instruments_version": instruments_version,
                "calendar_versions": ",".join(calendar_versions),
                "rule_version": rule_version,
            },
            producer_git_sha=daily_manifest.producer_git_sha,
            producer_code_hash=daily_manifest.producer_code_hash,
        )
        typer.echo(json.dumps({
            "dataset": dataset.value,
            "data_version": manifest.data_version,
            "status": manifest.status,
            "rows": manifest.row_count,
        }, ensure_ascii=False))


@app.command("derive-etf-factors")
def derive_etf_factors(
    daily_version: Annotated[str, typer.Option("--daily-version")],
    instruments: Annotated[list[str], typer.Option("--instrument")],
    start_date: Annotated[str, typer.Option("--start-date")],
    end_date: Annotated[str, typer.Option("--end-date")],
    factor_type: Annotated[str, typer.Option("--factor-type")] = "qfq",
) -> None:
    """Derive adjustment factors for ETFs from Tencent adjusted closes.

    Tencent (qfinfo2) serves adjusted ETF closes that Sina does not. The factor
    is inferred from the last common close ratio of the Tencent raw and adjusted
    series, so ``research_price = real_price * factor`` holds for the window.
    """

    import socket
    import time

    if factor_type not in {"qfq", "hfq"}:
        raise typer.BadParameter("--factor-type must be qfq or hfq.")
    if not instruments:
        raise typer.BadParameter("At least one --instrument is required.")
    _, repository, publisher = _runtime()
    daily_manifest = repository.get(daily_version)
    if daily_manifest is None or daily_manifest.dataset != DatasetName.DAILY_BARS:
        raise typer.BadParameter("--daily-version is not a daily-bars version.")
    checked_start = _parse_date(start_date, "--start-date")
    checked_end = _parse_date(end_date, "--end-date")

    refs = [_parse_instrument(value) for value in instruments]
    ref_by_code: dict[str, InstrumentRef] = {}
    for ref in refs:
        if ref.asset_type != AssetType.ETF:
            raise typer.BadParameter("Only ETF instruments are supported for factor derivation.")
        prefix = {"SSE": "sh", "SZSE": "sz"}.get(ref.exchange.value)
        if prefix is None:
            raise typer.BadParameter(
                f"ETF factor derivation does not support {ref.exchange.value}."
            )
        ref_by_code[f"{prefix}{ref.local_code}"] = ref

    stable_ids: dict[str, str] = {
        symbol: repository.resolve_instrument(ref, None, None, None, False)
        for symbol, ref in ref_by_code.items()
    }

    import akshare as ak

    def tencent_rows(adjust: str) -> list[dict[str, Any]]:
        all_rows: list[dict[str, Any]] = []
        for symbol in sorted(ref_by_code):
            socket.setdefaulttimeout(get_settings().provider_timeout_seconds)
            frame = ak.stock_zh_a_hist_tx(
                symbol=symbol,
                start_date=checked_start.strftime("%Y%m%d"),
                end_date=checked_end.strftime("%Y%m%d"),
                adjust=adjust,
            )
            all_rows.extend({
                **row,
                "instrument_id": stable_ids[symbol],
                "exchange": ref_by_code[symbol].exchange.value,
                "asset_type": ref_by_code[symbol].asset_type.value,
            } for row in frame.to_dict(orient="records"))
            time.sleep(get_settings().provider_rate_limit_seconds)
        return all_rows

    raw_rows = tencent_rows("")
    adjusted_rows = tencent_rows(adjust=factor_type)
    if not raw_rows or not adjusted_rows:
        raise typer.BadParameter("Tencent returned no bars for the requested window.")

    def to_table(rows: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
        normalized = [{
            "instrument_id": row["instrument_id"], "exchange": row["exchange"],
            "asset_type": row["asset_type"],
            "trade_date": _parse_date(str(row["date"]), "--start-date"),
            "open": quantize_price(Decimal(str(row["open"]))),
            "high": quantize_price(Decimal(str(row["high"]))),
            "low": quantize_price(Decimal(str(row["low"]))),
            "close": quantize_price(Decimal(str(row["close"]))),
            "prev_close": None, "volume": int(row["volume"]),
            "turnover": quantize_price(Decimal(str(row["amount"]))),
            "source": "tencent",
            "ingested_at_utc": datetime.now(UTC),
        } for row in rows]
        return pa.Table.from_pylist(normalized, schema=schema)

    factor_table = infer_adjustment_factors(
        to_table(raw_rows, schema_for(DatasetName.DAILY_BARS)),
        to_table(adjusted_rows, schema_for(DatasetName.DAILY_BARS)),
        factor_type=cast(Literal["qfq", "hfq"], factor_type),
    )
    fingerprint = content_fingerprint(factor_table.to_pylist())
    quality = validate_table(DatasetName.ADJUSTMENT_FACTORS, factor_table, fingerprint)
    manifest = publisher.publish(
        dataset=DatasetName.ADJUSTMENT_FACTORS,
        table=factor_table,
        quality_report=quality,
        sources=("tencent-derived",),
        source_query_window={
            "daily_version": daily_version,
            "start_date": start_date,
            "end_date": end_date,
            "factor_type": factor_type,
        },
        producer_git_sha=daily_manifest.producer_git_sha,
        producer_code_hash=daily_manifest.producer_code_hash,
    )
    typer.echo(manifest.model_dump_json(indent=2))


@app.command()
def cleanup(
    apply: Annotated[bool, typer.Option("--apply", help="Delete instead of dry-run.")] = False,
) -> None:
    """List or remove expired staging directories only."""

    settings = get_settings()
    staging_root = settings.local_data_root.resolve() / "staging"
    retention = timedelta(days=settings.staging_retention_days).total_seconds()
    cutoff = datetime.now().timestamp() - retention
    candidates = (
        [path for path in staging_root.iterdir() if path.stat().st_mtime < cutoff]
        if staging_root.is_dir()
        else []
    )
    for path in candidates:
        typer.echo(str(path))
        if apply:
            import shutil

            shutil.rmtree(path)
    typer.echo(f"{'Removed' if apply else 'Would remove'} {len(candidates)} staging directories.")


def run() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    run()
