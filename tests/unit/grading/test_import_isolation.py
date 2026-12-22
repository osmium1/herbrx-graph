"""Ensure src/herbrx/grading/ remains pure Python with no LLM, DB, or HTTP imports."""

from __future__ import annotations

import ast
from pathlib import Path

FORBIDDEN_ROOT_MODULES = frozenset({"litellm", "openai", "neo4j", "qdrant_client", "httpx"})


def test_grading_package_import_isolation() -> None:
    grading_dir = Path("src/herbrx/grading")
    py_files = sorted(grading_dir.rglob("*.py"))
    assert py_files, "No Python files found in src/herbrx/grading"

    violations: list[str] = []
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in FORBIDDEN_ROOT_MODULES:
                        violations.append(f"{path}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in FORBIDDEN_ROOT_MODULES:
                    violations.append(f"{path}: from {node.module} import ...")

    assert not violations, f"Forbidden imports in grading/: {violations}"
