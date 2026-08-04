"""Windows-safe hard timeout boundary for unreliable provider calls."""

from __future__ import annotations

import multiprocessing
import time
from collections.abc import Callable
from queue import Empty
from typing import Any, cast

from quant.data.models import ProviderError, ProviderErrorCode


def _worker(
    queue: Any,
    target: Callable[..., Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> None:
    try:
        queue.put(("ok", target(*args, **kwargs)))
    except ProviderError as error:
        queue.put(
            (
                "provider_error",
                error.code.value,
                str(error),
                error.retryable,
                error.details,
            )
        )
    except Exception as error:
        queue.put(("unexpected", type(error).__name__, str(error)))


def run_with_hard_timeout[ResultT](
    target: Callable[..., ResultT], timeout_seconds: float, *args: Any, **kwargs: Any
) -> ResultT:
    """Run one provider call in a spawned process and terminate it on deadline.

    The parent drains the result pipe while the child runs: Windows anonymous
    pipes buffer only a few KiB, so a child blocked writing a larger result
    while the parent is waiting in join() would deadlock until the deadline.
    """

    context = multiprocessing.get_context("spawn")
    queue = context.Queue(maxsize=1)
    process = context.Process(
        target=_worker, args=(queue, target, args, kwargs), daemon=True
    )
    process.start()
    deadline = time.monotonic() + timeout_seconds
    message: Any = None
    while process.is_alive():
        try:
            message = queue.get(timeout=0.2)
            break
        except Empty:
            if time.monotonic() >= deadline:
                process.terminate()
                process.join(5)
                raise ProviderError(
                    ProviderErrorCode.DEPENDENCY_UNAVAILABLE,
                    "Provider call exceeded the configured hard timeout.",
                    retryable=True,
                    details={"timeout_seconds": str(timeout_seconds)},
                ) from None
    if process.is_alive():
        process.join(5)
    if message is None:
        try:
            message = queue.get(timeout=1)
        except Empty as error:
            raise ProviderError(
                ProviderErrorCode.DEPENDENCY_UNAVAILABLE,
                "Provider subprocess exited without a result.",
                retryable=True,
                details={"exit_code": str(process.exitcode)},
            ) from error
    if message[0] == "ok":
        return cast(ResultT, message[1])
    if message[0] == "provider_error":
        raise ProviderError(
            ProviderErrorCode(message[1]),
            message[2],
            retryable=message[3],
            details=message[4],
        )
    raise ProviderError(
        ProviderErrorCode.DEPENDENCY_UNAVAILABLE,
        "Provider subprocess failed unexpectedly.",
        retryable=False,
        details={"exception_type": message[1], "summary": message[2]},
    )
