"""Manual milestone-2 data operations."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal, cast

import pyarrow as pa
import pyarrow.parquet as pq
import typer
from sqlalchemy import text

from quant.config import Settings, get_settings
from quant.data.derivation import derive_adjusted_daily_bars
from quant.data.fixture_registry import register_m3_fixture
from quant.data.metadata import SqlAlchemyMetadataRepository
from quant.data.models import (
    AssetType,
    DataBatch,
    DatasetName,
    DataTaskRequest,
    Exchange,
    InstrumentRef,
    ProviderError,
)
from quant.data.normalization import content_fingerprint
from quant.data.pipeline import DataIngestionService
from quant.data.provider_timeout import run_with_hard_timeout
from quant.data.providers import AkshareProvider, TushareProvider
from quant.data.quality import validate_table
from quant.data.segmented_collection import SegmentedCollector
from quant.data.snapshots import DataSnapshotService
from quant.data.storage import DataLakePublisher

app = typer.Typer(help="Collect, validate, publish and verify market-data versions.")
snapshot_app = typer.Typer(help="Create and inspect immutable backtest data snapshots.")
app.add_typer(snapshot_app, name="snapshot")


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

    if provider != "akshare":
        raise typer.BadParameter("Only the AKShare live adapter is enabled in M2.")
    settings, repository, publisher = _runtime()
    source = AkshareProvider(
        max_retries=settings.provider_max_retries,
        rate_limit_seconds=settings.provider_rate_limit_seconds,
        factor_rate_limit_seconds=settings.factor_rate_limit_seconds,
        socket_timeout_seconds=settings.provider_timeout_seconds,
    )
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
