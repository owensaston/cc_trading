from pathlib import Path

from quant.config import Settings


def test_settings_validate_and_hide_connections() -> None:
    settings = Settings(
        environment="test",
        local_data_root=Path("test-data"),
        database_url="postgresql://user:secret@example.invalid/db",
        redis_url="redis://:secret@example.invalid/0",
    )

    summary = settings.safe_summary()

    assert summary["environment"] == "test"
    assert summary["local_data_root"] == "test-data"
    assert "database_url" not in summary
    assert "redis_url" not in summary
    assert "secret" not in repr(summary)
