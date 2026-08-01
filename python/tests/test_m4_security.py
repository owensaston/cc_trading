from jsonschema import ValidationError
from pytest import raises

from quant.backtest import TargetPortfolio
from quant.control.runtime import compile_strategy
from quant.control.security import (
    hash_password,
    validate_parameter_contract,
    validate_strategy_source,
    verify_password,
)

VALID_SOURCE = """\
def on_after_close(context, parameters):
    values = context.history(parameters["instrument_id"])
    return TargetPortfolio()
"""


def test_controlled_strategy_accepts_entrypoint_and_rejects_imports() -> None:
    assert validate_strategy_source(VALID_SOURCE) == []
    issues = validate_strategy_source("import os\n" + VALID_SOURCE)
    assert any(item["code"] == "IMPORT_FORBIDDEN" for item in issues)


def test_controlled_strategy_reports_syntax_entrypoint_and_state_issues() -> None:
    assert validate_strategy_source("def broken(")[0]["code"] == "SYNTAX_ERROR"
    assert validate_strategy_source("value = 1")[0]["code"] == "ENTRYPOINT_REQUIRED"
    issues = validate_strategy_source(
        "async def on_after_close(context, parameters):\n"
        "    global value\n"
        "    return TargetPortfolio()\n"
    )
    assert {item["code"] for item in issues} >= {"ENTRYPOINT_SIGNATURE", "GLOBAL_FORBIDDEN"}


def test_controlled_strategy_rejects_dynamic_and_private_access() -> None:
    issues = validate_strategy_source(
        "def on_after_close(context, parameters):\n"
        "    eval('1')\n"
        "    return context.__class__\n"
    )
    assert {item["code"] for item in issues} >= {"NAME_FORBIDDEN", "PRIVATE_ATTRIBUTE_FORBIDDEN"}


def test_parameter_schema_validates_defaults() -> None:
    schema = {"type": "object", "properties": {"window": {"type": "integer"}},
              "required": ["window"]}
    validate_parameter_contract(schema, {"window": 20})
    with raises(ValidationError):
        validate_parameter_contract(schema, {"window": "20"})


def test_argon2_password_round_trip_and_minimum_length() -> None:
    encoded = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("incorrect password", encoded)
    with raises(ValueError):
        hash_password("short")


def test_controlled_strategy_compiles_with_safe_print() -> None:
    messages: list[str] = []
    callback = compile_strategy(
        "def on_after_close(context, parameters):\n"
        "    print('window', parameters['window'])\n"
        "    return TargetPortfolio()\n",
        {"window": 20}, messages.append,
    )
    assert isinstance(callback(object()), TargetPortfolio)  # type: ignore[arg-type]
    assert messages == ["window 20"]
