from __future__ import annotations

import time

import pytest

from quant.data.models import ProviderError, ProviderErrorCode
from quant.data.provider_timeout import run_with_hard_timeout


def _return_value(value: str) -> str:
    return value


def _sleep() -> None:
    time.sleep(5)


def _provider_failure() -> None:
    raise ProviderError(
        ProviderErrorCode.SCHEMA_CHANGED,
        "Schema changed.",
        details={"endpoint": "fixture"},
    )


def test_provider_subprocess_returns_value_and_preserves_structured_error() -> None:
    assert run_with_hard_timeout(_return_value, 5, "ok") == "ok"
    with pytest.raises(ProviderError) as captured:
        run_with_hard_timeout(_provider_failure, 5)
    assert captured.value.code == ProviderErrorCode.SCHEMA_CHANGED
    assert captured.value.details == {"endpoint": "fixture"}


def test_provider_subprocess_is_terminated_on_hard_timeout() -> None:
    with pytest.raises(ProviderError) as captured:
        run_with_hard_timeout(_sleep, 0.05)
    assert captured.value.code == ProviderErrorCode.DEPENDENCY_UNAVAILABLE
    assert captured.value.retryable
