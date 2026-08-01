"""Password, session and controlled-strategy security primitives."""

from __future__ import annotations

import ast
import hashlib
import secrets
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator
from pwdlib import PasswordHash

PASSWORD_HASH = PasswordHash.recommended()
FORBIDDEN_CALLS = {
    "breakpoint", "compile", "delattr", "dir", "eval", "exec", "getattr", "globals",
    "help", "input", "locals", "open", "setattr", "vars", "__import__",
}
SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict, "enumerate": enumerate,
    "float": float, "int": int, "len": len, "list": list, "max": max, "min": min,
    "range": range, "reversed": reversed, "round": round, "set": set, "sorted": sorted,
    "str": str, "sum": sum, "tuple": tuple, "zip": zip,
}


class StrategyValidationError(ValueError):
    def __init__(self, issues: list[dict[str, Any]]) -> None:
        super().__init__("Controlled strategy validation failed.")
        self.issues = issues


class _ControlledVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []

    def reject(self, node: ast.AST, code: str, message: str) -> None:
        self.issues.append({"code": code, "message": message, "line": getattr(node, "lineno", 1)})

    def visit_Import(self, node: ast.Import) -> None:
        self.reject(node, "IMPORT_FORBIDDEN", "Imports are not available in controlled mode.")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.reject(node, "IMPORT_FORBIDDEN", "Imports are not available in controlled mode.")

    def visit_Global(self, node: ast.Global) -> None:
        self.reject(node, "GLOBAL_FORBIDDEN", "Global state is not available in controlled mode.")

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self.reject(node, "NONLOCAL_FORBIDDEN", "Nonlocal state is not available in controlled mode.")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr.startswith("_"):
            self.reject(node, "PRIVATE_ATTRIBUTE_FORBIDDEN", "Private attributes are not available.")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id.startswith("__") or node.id in FORBIDDEN_CALLS:
            self.reject(node, "NAME_FORBIDDEN", f"Name '{node.id}' is not available.")

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
            self.reject(node, "CALL_FORBIDDEN", f"Call '{node.func.id}' is not available.")
        self.generic_visit(node)


def validate_strategy_source(source: str) -> list[dict[str, Any]]:
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as error:
        return [{"code": "SYNTAX_ERROR", "message": error.msg, "line": error.lineno or 1}]
    visitor = _ControlledVisitor()
    visitor.visit(tree)
    entrypoints = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "on_after_close"
    ]
    if len(entrypoints) != 1:
        visitor.issues.append({
            "code": "ENTRYPOINT_REQUIRED",
            "message": "Define exactly one on_after_close(context, parameters) function.",
            "line": 1,
        })
    elif isinstance(entrypoints[0], ast.AsyncFunctionDef) or len(entrypoints[0].args.args) != 2:
        visitor.issues.append({
            "code": "ENTRYPOINT_SIGNATURE",
            "message": "on_after_close must be synchronous and accept context and parameters.",
            "line": entrypoints[0].lineno,
        })
    return sorted(visitor.issues, key=lambda item: (int(item["line"]), str(item["code"])))


def validate_parameter_contract(schema: dict[str, Any], defaults: dict[str, Any]) -> None:
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(defaults)


def hash_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Administrator password must contain at least 12 characters.")
    return PASSWORD_HASH.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    return PASSWORD_HASH.verify(password, encoded)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SessionSecrets:
    token: str
    token_hash: str
    csrf_token: str


def issue_session_secrets() -> SessionSecrets:
    token = secrets.token_urlsafe(48)
    return SessionSecrets(token, token_hash(token), secrets.token_urlsafe(32))
